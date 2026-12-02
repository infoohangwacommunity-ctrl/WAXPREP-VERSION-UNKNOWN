"""Machine-readable CI evidence: job records and required report validation.

Every blocking job writes one JSON record. Acceptance reads those records and
also validates the reports they point at, so a required artifact must exist
*and* be well formed before the commit can be accepted.

A record is validated structurally (job identifier, run identifier, timestamp,
exit code) and internally (a ``success`` cannot carry a non-zero exit code, a
failure cannot carry exit code 0). A malformed record therefore fails the
assessment instead of being read as a pass.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

from waxprep.ci.acceptance import CheckClass, ExecutionPhase, JobRecord, Status

EVIDENCE_SUFFIX = ".json"
COVERAGE_ROOT_TAG = "coverage"
COVERAGE_RATE_ATTRIBUTE = "line-rate"
COVERAGE_BRANCH_RATE_ATTRIBUTE = "branch-rate"
SBOM_FORMAT = "CycloneDX"
JOB_ID_PATTERN = re.compile(r"^[a-z][a-z0-9-]*$")
RUN_ID_PATTERN = re.compile(r"^[1-9][0-9]*(?:-[1-9][0-9]*)?$")


class EvidenceError(RuntimeError):
    """Raised when evidence or a required report is missing or invalid."""


def parse_status(raw: str) -> Status:
    """Return the normalised status for a raw job outcome."""
    try:
        return Status(raw)
    except ValueError as exc:
        raise EvidenceError(f"unrecognised job status {raw!r}") from exc


def _validate_job_id(job: str, origin: str) -> str:
    if not job:
        raise EvidenceError("job id must not be empty")
    if not JOB_ID_PATTERN.match(job):
        raise EvidenceError(
            f"{origin} has an unusable job id {job!r}; expected lowercase letters, "
            "digits and hyphens"
        )
    return job


def _validate_run_id(value: str, origin: str) -> str:
    if not RUN_ID_PATTERN.match(value):
        raise EvidenceError(
            f"{origin} has an unusable workflow_run_id {value!r}; "
            "expected '<run id>' or '<run id>-<attempt>'"
        )
    return value


def _parse_timestamp(value: str, origin: str) -> str:
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as exc:
        raise EvidenceError(
            f"{origin} has a recorded_at value {value!r} that is not an ISO 8601 timestamp"
        ) from exc
    if moment.tzinfo is None:
        raise EvidenceError(f"{origin} has a recorded_at value {value!r} without a timezone")
    return value


def _validate_consistency(status: Status, exit_code: int | None, origin: str) -> None:
    """Reject a record whose status and exit code contradict each other."""
    if exit_code is None:
        return
    if status is Status.SUCCESS and exit_code != 0:
        raise EvidenceError(f"{origin} records status 'success' with exit code {exit_code}")
    if status is not Status.SUCCESS and exit_code == 0:
        raise EvidenceError(f"{origin} records status '{status.value}' with exit code 0")


def build_record(
    *,
    job: str,
    check_class: str,
    status: str,
    commit: str,
    workflow_run_id: str,
    exit_code: int | None = None,
    phase: str = ExecutionPhase.CHECK.value,
    recorded_at: datetime | None = None,
) -> JobRecord:
    """Build a validated record without touching the filesystem."""
    _validate_job_id(job, "record")
    if not commit:
        raise EvidenceError("commit must not be empty")
    try:
        parsed_class = CheckClass(check_class)
    except ValueError as exc:
        raise EvidenceError(f"unrecognised check class {check_class!r}") from exc
    try:
        parsed_phase = ExecutionPhase(phase)
    except ValueError as exc:
        raise EvidenceError(f"unrecognised execution phase {phase!r}") from exc

    origin = f"record for job {job!r}"
    parsed_status = parse_status(status)
    _validate_run_id(workflow_run_id, origin)
    _validate_consistency(parsed_status, exit_code, origin)

    moment = recorded_at if recorded_at is not None else datetime.now(UTC)
    return JobRecord(
        job=job,
        check_class=parsed_class,
        status=parsed_status,
        commit=commit,
        workflow_run_id=workflow_run_id,
        recorded_at=moment.isoformat(timespec="seconds"),
        exit_code=exit_code,
        phase=parsed_phase,
    )


def record_to_dict(record: JobRecord) -> dict[str, Any]:
    """Serialise a record into its on-disk representation."""
    return {
        "job": record.job,
        "check_class": record.check_class.value,
        "status": record.status.value,
        "commit": record.commit,
        "workflow_run_id": record.workflow_run_id,
        "recorded_at": record.recorded_at,
        "exit_code": record.exit_code,
        "phase": record.phase.value,
    }


def write_record(directory: Path, record: JobRecord) -> Path:
    """Write one record into ``directory`` and return its path."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{record.job}{EVIDENCE_SUFFIX}"
    path.write_text(json.dumps(record_to_dict(record), indent=2) + "\n", encoding="utf-8")
    return path


def _require_string(payload: Mapping[str, Any], key: str, path: Path) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise EvidenceError(f"evidence {path} has no usable '{key}' string")
    return value


def _parse_phase(payload: Mapping[str, Any], path: Path) -> ExecutionPhase:
    raw = payload.get("phase", ExecutionPhase.CHECK.value)
    if not isinstance(raw, str):
        raise EvidenceError(f"evidence {path} has a non-string phase")
    try:
        return ExecutionPhase(raw)
    except ValueError as exc:
        raise EvidenceError(f"evidence {path} has unknown phase {raw!r}") from exc


def _parse_exit_code(payload: Mapping[str, Any], path: Path) -> int | None:
    raw_exit_code = payload.get("exit_code")
    if raw_exit_code is None:
        return None
    if isinstance(raw_exit_code, bool) or not isinstance(raw_exit_code, int):
        raise EvidenceError(f"evidence {path} has a non-integer exit_code")
    return raw_exit_code


def read_record(path: Path) -> JobRecord:
    """Read and strictly validate one evidence record."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise EvidenceError(f"cannot read evidence {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise EvidenceError(f"evidence {path} is not valid JSON: {exc}") from exc

    if not isinstance(payload, dict):
        raise EvidenceError(f"evidence {path} must be a JSON object")

    status = parse_status(_require_string(payload, "status", path))
    raw_class = _require_string(payload, "check_class", path)
    try:
        check_class = CheckClass(raw_class)
    except ValueError as exc:
        raise EvidenceError(f"evidence {path} has unknown check_class {raw_class!r}") from exc

    exit_code = _parse_exit_code(payload, path)
    origin = f"evidence {path}"
    job = _validate_job_id(_require_string(payload, "job", path), origin)
    commit = _require_string(payload, "commit", path)
    workflow_run_id = _validate_run_id(_require_string(payload, "workflow_run_id", path), origin)
    recorded_at = _parse_timestamp(_require_string(payload, "recorded_at", path), origin)
    phase = _parse_phase(payload, path)
    _validate_consistency(status, exit_code, origin)

    if path.stem != job:
        raise EvidenceError(
            f"evidence {path} records job {job!r}, which does not match its file name"
        )

    return JobRecord(
        job=job,
        check_class=check_class,
        status=status,
        commit=commit,
        workflow_run_id=workflow_run_id,
        recorded_at=recorded_at,
        exit_code=exit_code,
        phase=phase,
    )


def load_evidence(directory: Path) -> tuple[JobRecord, ...]:
    """Load every record in ``directory`` (an absent directory yields nothing)."""
    if not directory.exists():
        return ()
    return tuple(read_record(path) for path in sorted(directory.glob(f"*{EVIDENCE_SUFFIX}")))


def _require_rate(root: ElementTree.Element, attribute: str, path: Path) -> float:
    """Return one numeric rate attribute; reject absent, non-numeric or out-of-range values."""
    raw_rate = root.get(attribute)
    if raw_rate is None:
        raise EvidenceError(f"coverage report {path} has no {attribute} attribute")
    try:
        rate = float(raw_rate)
    except ValueError as exc:
        raise EvidenceError(
            f"coverage report {path} has non-numeric {attribute} {raw_rate!r}"
        ) from exc
    if not 0.0 <= rate <= 1.0:
        raise EvidenceError(
            f"coverage report {path} records {attribute}={rate!r}, outside [0.0, 1.0]"
        )
    return rate


#: Tolerated absolute difference between a stated rate and the rate derived from
#: ``covered``/``valid`` counters (coverage.py rounds its own ratios).
_RATE_TOLERANCE = 1e-4


def _require_consistent_rate(
    root: ElementTree.Element,
    rate_attribute: str,
    covered_attribute: str,
    valid_attribute: str,
    path: Path,
) -> None:
    """Reject a report whose stated rate is contradicted by its own counters.

    A report can otherwise claim ``line-rate="1.0"`` while covering 3 of 1000
    lines. When the counters are present the rate must agree with them; when
    they are absent the rate is all the evidence there is and is accepted as
    before (a report with no counters is not fabricated, merely minimal).
    """
    raw_valid = root.get(valid_attribute)
    raw_covered = root.get(covered_attribute)
    if raw_valid is None or raw_covered is None:
        return
    try:
        valid = int(raw_valid)
        covered = int(raw_covered)
    except ValueError as exc:
        raise EvidenceError(
            f"coverage report {path} has non-integer {valid_attribute}/{covered_attribute}"
        ) from exc
    if valid < 0 or covered < 0:
        raise EvidenceError(
            f"coverage report {path} has negative {valid_attribute}/{covered_attribute}"
        )
    if covered > valid:
        raise EvidenceError(
            f"coverage report {path} records {covered_attribute}={covered} above "
            f"{valid_attribute}={valid}"
        )
    stated = _require_rate(root, rate_attribute, path)
    derived = covered / valid if valid else (1.0 if stated == 1.0 else 0.0)
    if abs(stated - derived) > _RATE_TOLERANCE:
        raise EvidenceError(
            f"coverage report {path} records {rate_attribute}={stated!r} but "
            f"{covered_attribute}/{valid_attribute}={covered}/{valid} yields "
            f"{derived!r}; the rate contradicts its own counters"
        )


def _validated_minimum(minimum: float, name: str) -> float:
    """Reject a policy threshold that is not a finite rate in [0.0, 1.0].

    A ``nan`` threshold would silently pass every report (``rate < nan`` is
    always False), and a threshold above 1.0 is unsatisfiable. Both are treated
    as evidence errors rather than trusted.
    """
    if not (math.isfinite(minimum) and 0.0 <= minimum <= 1.0):
        raise EvidenceError(f"policy {name}={minimum!r} must be a finite rate in [0.0, 1.0]")
    return minimum


def validate_coverage_xml(
    path: Path,
    minimum: float = 1.0,
    *,
    minimum_branch: float | None = 1.0,
) -> None:
    """Require a real coverage report whose measured rates meet policy.

    Statement (``line-rate``) is always validated. Branch (``branch-rate``) is
    validated independently when ``minimum_branch`` is not ``None``: the
    report must carry the attribute and meet the minimum, so a report with no
    branch measurement cannot pass a branch-aware policy. Pass
    ``minimum_branch=None`` only when branch measurement is deliberately out of
    scope.
    """
    minimum = _validated_minimum(minimum, "minimum")
    if minimum_branch is not None:
        minimum_branch = _validated_minimum(minimum_branch, "minimum_branch")

    try:
        root = ElementTree.parse(path).getroot()
    except OSError as exc:
        raise EvidenceError(f"required coverage report {path} is missing: {exc}") from exc
    except ElementTree.ParseError as exc:
        raise EvidenceError(f"coverage report {path} is not valid XML: {exc}") from exc

    if root.tag != COVERAGE_ROOT_TAG:
        raise EvidenceError(
            f"coverage report {path} has root element '{root.tag}', expected '{COVERAGE_ROOT_TAG}'"
        )

    rate = _require_rate(root, COVERAGE_RATE_ATTRIBUTE, path)
    _require_consistent_rate(root, COVERAGE_RATE_ATTRIBUTE, "lines-covered", "lines-valid", path)
    if rate < minimum:
        raise EvidenceError(
            f"coverage report {path} records {COVERAGE_RATE_ATTRIBUTE}={rate!r}, "
            f"below the required {minimum:.4f}"
        )

    if minimum_branch is None:
        return

    branch_rate = _require_rate(root, COVERAGE_BRANCH_RATE_ATTRIBUTE, path)
    _require_consistent_rate(
        root, COVERAGE_BRANCH_RATE_ATTRIBUTE, "branches-covered", "branches-valid", path
    )
    measured = root.get("branches-valid")
    if measured is not None and int(measured) == 0:
        raise EvidenceError(
            f"coverage report {path} records branches-valid=0: no branches were "
            "measured, so branch coverage is unproven rather than complete"
        )
    if branch_rate < minimum_branch:
        raise EvidenceError(
            f"coverage report {path} records {COVERAGE_BRANCH_RATE_ATTRIBUTE}={branch_rate!r}, "
            f"below the required {minimum_branch:.4f}"
        )


def validate_sbom_json(path: Path) -> None:
    """Require a CycloneDX SBOM whose components each identify a package."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise EvidenceError(f"required SBOM {path} is missing: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise EvidenceError(f"SBOM {path} is not valid JSON: {exc}") from exc

    if not isinstance(payload, dict):
        raise EvidenceError(f"SBOM {path} must be a JSON object")
    if payload.get("bomFormat") != SBOM_FORMAT:
        raise EvidenceError(f"SBOM {path} does not declare bomFormat '{SBOM_FORMAT}'")

    components = payload.get("components")
    if not isinstance(components, list) or not components:
        raise EvidenceError(f"SBOM {path} contains no components")

    unidentified = [
        component
        for component in components
        if not isinstance(component, dict) or not isinstance(component.get("purl"), str)
    ]
    if unidentified:
        raise EvidenceError(
            f"SBOM {path} has {len(unidentified)} component(s) without a purl identifier"
        )

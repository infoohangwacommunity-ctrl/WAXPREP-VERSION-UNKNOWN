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

import hashlib
import json
import math
import re
import subprocess
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any
from xml.etree import ElementTree

from waxprep.ci.acceptance import CheckClass, ExecutionPhase, JobRecord, Status
from waxprep.ci.exploration_policy import (
    BUDGETS,
    ENGINE_DISTRIBUTIONS,
    ENGINE_TYPES,
    ENGINE_VERSIONS,
    EXPLORATION_POLICY_VERSION,
    EXPLORATION_SCHEMA_VERSION,
    SUPPORTED_PAIRS,
    TARGET_CONTRACTS,
    TARGET_MODULES,
)
from waxprep.ci.exploration_policy import (
    expected_pairs as policy_expected_pairs,
)
from waxprep.ci.impact import ImpactAnalysisError, build_impact_report
from waxprep.ci.inventory import InventoryError, commit_tree_identity

EVIDENCE_SUFFIX = ".json"
COVERAGE_ROOT_TAG = "coverage"
COVERAGE_RATE_ATTRIBUTE = "line-rate"
COVERAGE_BRANCH_RATE_ATTRIBUTE = "branch-rate"
SBOM_FORMAT = "CycloneDX"
JOB_ID_PATTERN = re.compile(r"^[a-z][a-z0-9-]*$")
RUN_ID_PATTERN = re.compile(r"^[1-9][0-9]*(?:-[1-9][0-9]*)?$")


class EvidenceError(RuntimeError):
    """Raised when evidence or a required report is missing or invalid."""


def _unexamined_affected_modules(
    impact: Mapping[str, Any] | None, summaries: list[dict[str, Any]]
) -> list[str]:
    """List affected modules not covered by any target that actually ran."""
    if not isinstance(impact, Mapping):
        return []
    affected = impact.get("affected_python_modules", [])
    if not isinstance(affected, list):
        return []
    examined: set[str] = set()
    for summary in summaries:
        target = summary.get("target")
        if isinstance(target, str):
            examined.update(TARGET_MODULES.get(target, ()))
    return sorted(set(affected) - examined)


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
    minimum: float,
) -> None:
    """Require positive measurement counts and reconcile them with the stated rate."""
    raw_valid = root.get(valid_attribute)
    raw_covered = root.get(covered_attribute)
    if raw_valid is None or raw_covered is None:
        raise EvidenceError(
            f"coverage report {path} requires both {valid_attribute} and {covered_attribute}"
        )
    # Bound integer size before conversion and reject alternate Python integer syntax.
    if not all(re.fullmatch(r"-?[0-9]{1,18}", value) for value in (raw_valid, raw_covered)):
        raise EvidenceError(
            f"coverage report {path} has non-integer {valid_attribute}/{covered_attribute}"
        )
    valid = int(raw_valid)
    covered = int(raw_covered)
    if valid < 0 or covered < 0:
        raise EvidenceError(
            f"coverage report {path} has negative {valid_attribute}/{covered_attribute}"
        )
    if valid == 0:
        measurement = "branches" if valid_attribute == "branches-valid" else "lines"
        raise EvidenceError(
            f"coverage report {path} records {valid_attribute}=0: no {measurement} were measured"
        )
    if covered > valid:
        raise EvidenceError(
            f"coverage report {path} records {covered_attribute}={covered} above "
            f"{valid_attribute}={valid}"
        )
    stated = _require_rate(root, rate_attribute, path)
    derived = covered / valid
    if abs(stated - derived) > _RATE_TOLERANCE:
        raise EvidenceError(
            f"coverage report {path} records {rate_attribute}={stated!r} but "
            f"{covered_attribute}/{valid_attribute}={covered}/{valid} yields "
            f"{derived!r}; the rate contradicts its own counters"
        )
    # coverage.py rounds XML rates; a rounded 1 must not disguise missed items.
    if minimum == 1.0 and stated == 1.0 and covered != valid:
        raise EvidenceError(
            f"coverage report {path} records {rate_attribute}=1.0 but "
            f"{covered_attribute}/{valid_attribute}={covered}/{valid}; "
            "the rate contradicts its own counters"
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

    # Coverage.py emits class/line nodes for source files; root totals alone are
    # not evidence that any source file was measured. This is a structural
    # check, not a binding of the report to the current checkout or run.
    if not any(
        cls.get("filename", "").strip()
        and any(
            re.fullmatch(r"[1-9][0-9]{0,17}", line.get("number", ""))
            and re.fullmatch(r"[0-9]{1,18}", line.get("hits", ""))
            for line in cls.findall("./lines/line")
        )
        for cls in root.findall("./packages/package/classes/class")
    ):
        raise EvidenceError(f"coverage report {path} contains no measured source-file lines")

    rate = _require_rate(root, COVERAGE_RATE_ATTRIBUTE, path)
    _require_consistent_rate(
        root, COVERAGE_RATE_ATTRIBUTE, "lines-covered", "lines-valid", path, minimum
    )
    # A positive covered count needs at least one source line with a hit.
    if int(root.get("lines-covered", "0")) > 0 and not any(
        cls.get("filename", "").strip()
        and any(
            re.fullmatch(r"[1-9][0-9]{0,17}", line.get("number", ""))
            and re.fullmatch(r"[0-9]{1,18}", line.get("hits", ""))
            and int(line.get("hits", "0")) > 0
            for line in cls.findall("./lines/line")
        )
        for cls in root.findall("./packages/package/classes/class")
    ):
        raise EvidenceError(f"coverage report {path} claims covered lines but has no source hits")
    if rate < minimum:
        raise EvidenceError(
            f"coverage report {path} records {COVERAGE_RATE_ATTRIBUTE}={rate!r}, "
            f"below the required {minimum:.4f}"
        )

    if minimum_branch is None:
        return

    branch_rate = _require_rate(root, COVERAGE_BRANCH_RATE_ATTRIBUTE, path)
    _require_consistent_rate(
        root,
        COVERAGE_BRANCH_RATE_ATTRIBUTE,
        "branches-covered",
        "branches-valid",
        path,
        minimum_branch,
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


EXPLORATION_MAX_ENVELOPE_BYTES = 16 * 1024 * 1024
EXPLORATION_MAX_FILE_BYTES = 16 * 1024 * 1024
EXPLORATION_MAX_TOTAL_BYTES = 128 * 1024 * 1024
EXPLORATION_MAX_FILES = 8192
EXPLORATION_SUPPORTED_PAIRS = SUPPORTED_PAIRS
EXPLORATION_VERSIONS = ENGINE_VERSIONS
EXPLORATION_BUDGETS = BUDGETS
_SHA256_PATTERN = re.compile(r"^[0-9a-f]{64}$")
_GIT_TREE_SHA_PATTERN = re.compile(r"^[0-9a-f]{40}$")


def _exploration_sha(value: object, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{40}", value):
        raise EvidenceError(f"exploration evidence has an invalid {label} commit SHA")
    return value


def _exploration_timestamp(value: object, label: str) -> datetime:
    if not isinstance(value, str):
        raise EvidenceError(f"exploration evidence has an invalid {label} timestamp")
    try:
        moment = datetime.fromisoformat(value)
    except ValueError as exc:
        raise EvidenceError(f"exploration evidence has an invalid {label} timestamp") from exc
    if moment.tzinfo is None:
        raise EvidenceError(f"exploration evidence {label} timestamp has no timezone")
    return moment


def _exploration_int(value: object, label: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < minimum:
        raise EvidenceError(f"exploration evidence has an invalid {label}")
    return value


def _exploration_digest(path: Path, *, max_bytes: int) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    try:
        with path.open("rb") as handle:
            while chunk := handle.read(64 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise EvidenceError(
                        f"exploration artifact {path.name!r} exceeds its size limit"
                    )
                digest.update(chunk)
    except OSError as exc:
        raise EvidenceError(f"cannot read exploration artifact {path}: {exc}") from exc
    return size, digest.hexdigest()


def _safe_artifact_path(root: Path, raw_path: object) -> Path:
    if not isinstance(raw_path, str) or not raw_path or "\\" in raw_path:
        raise EvidenceError("exploration artifact reference is not a safe relative path")
    relative_posix = PurePosixPath(raw_path)
    if relative_posix.is_absolute() or any(part in {"", ".", ".."} for part in raw_path.split("/")):
        raise EvidenceError(f"exploration artifact reference escapes its root: {raw_path!r}")
    relative = Path(*relative_posix.parts)
    candidate = root / relative
    cursor = root
    for part in relative.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise EvidenceError(f"exploration artifact path contains a symlink: {raw_path!r}")
    try:
        candidate.resolve(strict=True).relative_to(root.resolve(strict=True))
    except (OSError, ValueError) as exc:
        raise EvidenceError(f"exploration artifact path is outside its root: {raw_path!r}") from exc
    if not candidate.is_file():
        raise EvidenceError(f"exploration artifact is not a regular file: {raw_path!r}")
    return candidate


def _load_exploration_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise EvidenceError(f"cannot read exploration evidence {path}: {exc}") from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvidenceError(f"exploration evidence {path} is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise EvidenceError(f"exploration evidence {path} must be a JSON object")
    return value


def _expected_exploration_pairs(lane: str, impact: object) -> set[tuple[str, str]]:
    if lane == "repository-wide":
        if impact is not None:
            raise EvidenceError(
                "repository-wide evidence must not carry a changed-code impact report"
            )
        return set(EXPLORATION_SUPPORTED_PAIRS)
    if lane != "changed-code" or not isinstance(impact, dict):
        raise EvidenceError("changed-code evidence requires a changed-code impact report")
    if impact.get("analysis_complete") is not True:
        raise EvidenceError("changed-code impact analysis is incomplete")
    if impact.get("changed_line_coverage_is_sufficient") is not False:
        raise EvidenceError(
            "changed-code report falsely treats changed-line coverage as sufficient"
        )
    if impact.get("unclassified_paths") != []:
        raise EvidenceError("changed-code report contains unclassified paths")
    modules: set[str] = set()
    for field_name in ("changed_python_modules", "affected_python_modules"):
        values = impact.get(field_name)
        if not isinstance(values, list) or any(not isinstance(item, str) for item in values):
            raise EvidenceError(f"changed-code impact has invalid {field_name}")
        modules.update(values)
    return policy_expected_pairs(lane, modules)


def _validate_native_exploration_result(
    run: Mapping[str, Any], *, expected_commit: str, lane: str, repository_root: Path | None = None
) -> dict[str, Any]:
    engine = run.get("engine")
    target = run.get("target")
    if (engine, target) not in EXPLORATION_SUPPORTED_PAIRS:
        raise EvidenceError("exploration result names an unregistered engine/target pair")
    engine_name = str(engine)
    expected_version = EXPLORATION_VERSIONS[engine_name]
    budget = EXPLORATION_BUDGETS[lane][engine_name]
    if _exploration_int(run.get("budget_seconds"), "run budget", minimum=1) != budget:
        raise EvidenceError(
            f"exploration {engine_name}/{target} has a budget different from policy"
        )
    orchestration = run.get("orchestration")
    if (
        not isinstance(orchestration, dict)
        or type(orchestration.get("schema_version")) is not int
        or orchestration.get("schema_version") != 1
    ):
        raise EvidenceError("exploration result is missing its version-1 orchestration report")
    if orchestration.get("source_commit") != expected_commit:
        raise EvidenceError("exploration orchestration report is bound to another source commit")
    orchestration_status = orchestration.get("status")
    if not isinstance(orchestration_status, str) or orchestration_status not in {
        "completed",
        "findings",
        "failed",
        "timed_out",
    }:
        raise EvidenceError("exploration orchestration has an unrecognized or unsupported status")
    plan = orchestration.get("plan")
    if not isinstance(plan, list) or len(plan) != 1:
        raise EvidenceError("each exploration report must contain exactly one explicit plan row")
    plan_item = plan[0]
    if (
        not isinstance(plan_item, dict)
        or plan_item.get("engine") != engine_name
        or plan_item.get("target") != target
        or plan_item.get("supported") is not True
    ):
        raise EvidenceError("exploration plan does not match its registered target")
    results = orchestration.get("results")
    if not isinstance(results, list) or len(results) != 1 or not isinstance(results[0], dict):
        raise EvidenceError("each exploration report must contain exactly one result")
    result = results[0]
    if result.get("status") != orchestration_status:
        raise EvidenceError("exploration orchestration and target result statuses conflict")
    if (
        type(result.get("schema_version")) is not int
        or result.get("schema_version") != 1
        or result.get("status") not in {"completed", "findings", "failed", "timed_out"}
    ):
        raise EvidenceError(f"exploration {engine_name}/{target} did not complete successfully")
    result_engine = result.get("engine")
    if (
        not isinstance(result_engine, dict)
        or result_engine.get("name") != engine_name
        or result_engine.get("version") != expected_version
    ):
        raise EvidenceError(
            "exploration common envelope has an unregistered engine identity/version"
        )
    if result.get("target") != target or result.get("source_commit") != expected_commit:
        raise EvidenceError("exploration common envelope is bound to another target or commit")
    result_status = result["status"]
    if result_status == "completed":
        if result.get("process_exit_code") != 0 or result.get("error") is not None:
            raise EvidenceError("exploration result contradicts its successful status")
    else:
        # The result status was constrained to the supported set above.
        if not isinstance(result.get("error"), str) or not result["error"].strip():
            raise EvidenceError("non-success exploration result omits its reason")
    result_started = _exploration_timestamp(result.get("started_at"), "engine start")
    result_finished = _exploration_timestamp(result.get("finished_at"), "engine finish")
    if result_finished < result_started:
        raise EvidenceError("exploration engine result finishes before it starts")
    duration = result.get("duration_seconds")
    if (
        isinstance(duration, bool)
        or not isinstance(duration, (int, float))
        or not math.isfinite(duration)
        or duration < 0
    ):
        raise EvidenceError("exploration result has an invalid duration")
    wall_duration = (result_finished - result_started).total_seconds()
    if not math.isclose(duration, wall_duration, rel_tol=0.05, abs_tol=1.0):
        raise EvidenceError("exploration duration contradicts its recorded timestamps")
    summary = result.get("summary")
    evidence = result.get("engine_evidence")
    native = evidence.get("report") if isinstance(evidence, dict) else None
    if not isinstance(summary, dict):
        raise EvidenceError("exploration result is missing its common summary")
    if result_status not in {"completed", "findings"}:
        # The result/orchestration equality is already enforced above; retain
        # the failed/timed-out row as evidence without native success fields.
        return {
            "engine": engine_name,
            "target": target,
            "budget_seconds": budget,
            "status": result_status,
            "summary": summary,
        }
    if not isinstance(native, dict):
        raise EvidenceError(
            "completed or findings exploration result is missing native engine evidence"
        )
    if engine_name == "mutmut":
        tool = native.get("tool")
        outcomes = native.get("outcomes")
        mutants = native.get("mutants")
        if not isinstance(tool, dict) or tool.get("version") != expected_version:
            raise EvidenceError("mutmut report does not identify the pinned engine version")
        if (
            native.get("campaign_status") != "complete"
            or native.get("campaign_timed_out") is not False
        ):
            raise EvidenceError("mutmut report is not a completed campaign")
        mutation_target = TARGET_CONTRACTS[str(target)].options.get("mutation_target")
        if (
            not isinstance(mutation_target, str)
            or not mutation_target
            or not isinstance(native.get("source"), dict)
            or native["source"].get("commit") != expected_commit
            or native["source"].get("target") != mutation_target
        ):
            raise EvidenceError("mutmut native report is bound to another commit or source target")
        source = native["source"]
        if (
            source.get("tests") != TARGET_CONTRACTS[str(target)].options.get("tests")
            or not isinstance(source.get("tests"), list)
            or not source["tests"]
            or source.get("checkout_clean_before_run") is not True
        ):
            raise EvidenceError("mutmut report does not bind the focused tests or clean checkout")
        digest = source.get("target_sha256")
        if not isinstance(digest, str) or not _SHA256_PATTERN.fullmatch(digest):
            raise EvidenceError("mutmut report has an invalid source digest")
        if type(native.get("process_exit_code")) is not int or native["process_exit_code"] != 0:
            raise EvidenceError("mutmut native process did not exit successfully")
        if repository_root is not None:
            try:
                source_bytes = subprocess.run(
                    [
                        "git",
                        "-C",
                        str(repository_root),
                        "show",
                        f"{expected_commit}:{mutation_target}",
                    ],
                    check=True,
                    capture_output=True,
                    timeout=30,
                ).stdout
            except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                raise EvidenceError(f"cannot verify mutmut source digest: {exc}") from exc
            if hashlib.sha256(source_bytes).hexdigest() != digest:
                raise EvidenceError("mutmut source digest does not match assessed commit")
        if not isinstance(outcomes, dict) or not isinstance(mutants, list):
            raise EvidenceError("mutmut report has malformed outcome evidence")
        categories = ("killed", "survived", "timeout", "invalid", "undetermined")
        counts: dict[str, int] = {}
        for category in categories:
            counts[category] = _exploration_int(outcomes.get(category), f"mutmut {category} count")
        if sum(counts.values()) != len(mutants) or not sum(counts.values()):
            raise EvidenceError("mutmut report has a zero or inconsistent mutant denominator")
        actual_counts = dict.fromkeys(categories, 0)
        mutant_ids: set[str] = set()
        for mutant in mutants:
            if (
                not isinstance(mutant, dict)
                or not isinstance(mutant.get("id"), str)
                or not mutant["id"]
            ):
                raise EvidenceError("mutmut report contains an invalid mutant identity")
            if mutant["id"] in mutant_ids:
                raise EvidenceError("mutmut report contains a duplicate mutant identity")
            mutant_ids.add(mutant["id"])
            outcome = mutant.get("outcome")
            exit_code = mutant.get("exit_code")
            if outcome not in categories or (
                exit_code is not None
                and (isinstance(exit_code, bool) or not isinstance(exit_code, int))
            ):
                raise EvidenceError("mutmut report contains an invalid mutant outcome")
            if exit_code == 1:
                expected_outcome = "killed"
            elif exit_code == 0:
                expected_outcome = "survived"
            elif exit_code in {-24, 24, 36, 152, 255}:
                expected_outcome = "timeout"
            elif exit_code == 3:
                expected_outcome = "invalid"
            else:
                expected_outcome = "undetermined"
            if outcome != expected_outcome:
                raise EvidenceError("mutmut mutant outcome contradicts its raw exit code")
            actual_counts[outcome] += 1
        if actual_counts != counts:
            raise EvidenceError("mutmut counts contradict individual mutant outcomes")
        if counts["timeout"] or counts["invalid"] or counts["undetermined"]:
            raise EvidenceError("mutmut report has non-interpretable mutant outcomes")
        expected_status = "findings" if counts["survived"] else "completed"
        if result_status != expected_status:
            raise EvidenceError("mutmut campaign status contradicts its survivor count")
        limits = native.get("limits")
        if not isinstance(limits, dict) or limits.get("timeout_seconds") != budget:
            raise EvidenceError("mutmut report did not execute the configured mutation budget")
        if summary != counts:
            raise EvidenceError("mutmut summary contradicts native outcome counts")
    else:
        source = native.get("source")
        engine_info = native.get("engine")
        limits = native.get("limits")
        progress = native.get("coverage_progress")
        findings = native.get("findings")
        if (
            not isinstance(source, dict)
            or source.get("commit") != expected_commit
            or source.get("target") != target
        ):
            raise EvidenceError("Atheris report is bound to another target or commit")
        if (
            not isinstance(engine_info, dict)
            or engine_info.get("version") != expected_version
            or engine_info.get("name") != "Atheris/libFuzzer"
        ):
            raise EvidenceError("Atheris report does not identify the pinned engine version")
        campaign_status = native.get("campaign_status")
        if not isinstance(limits, dict) or limits.get("campaign_seconds") != budget:
            raise EvidenceError("Atheris report did not execute the configured fuzz budget")
        if not isinstance(progress, dict) or not isinstance(findings, list):
            raise EvidenceError("Atheris report is missing progress or finding evidence")
        runs = _exploration_int(
            progress.get("total_runs_reported"), "Atheris execution count", minimum=1
        )
        expected_summary = {
            "runs": runs,
            "max_edge_coverage_events": _exploration_int(
                progress.get("max_edge_coverage_events"), "Atheris edge count"
            ),
            "max_feature_count": _exploration_int(
                progress.get("max_feature_count"), "Atheris feature count"
            ),
            "finding_count": len(findings),
        }
        if summary != expected_summary:
            raise EvidenceError("Atheris summary contradicts native progress evidence")
        if findings:
            if campaign_status != "findings" or result_status != "findings":
                raise EvidenceError(
                    "Atheris findings are not consistently reported as blocking findings"
                )
            for finding in findings:
                if not isinstance(finding, dict) or not isinstance(finding.get("name"), str):
                    raise EvidenceError("Atheris report contains a malformed finding record")
                kind = finding.get("kind")
                if not isinstance(kind, str) or kind not in {"crash", "timeout", "leak"}:
                    raise EvidenceError("Atheris finding has an unknown artifact kind")
                _exploration_int(finding.get("size_bytes"), "Atheris finding size", minimum=1)
                digest = finding.get("sha256")
                if not isinstance(digest, str) or not _SHA256_PATTERN.fullmatch(digest):
                    raise EvidenceError("Atheris finding has an invalid artifact hash")
        elif (
            campaign_status != "completed_no_findings"
            or native.get("timed_out") is not False
            or result_status != "completed"
        ):
            raise EvidenceError(
                "Atheris report is incomplete, timed out, or has contradictory status"
            )
    return {
        "engine": engine_name,
        "target": target,
        "budget_seconds": budget,
        "status": result_status,
        "summary": summary,
    }


def validate_exploration_envelope(
    path: Path,
    *,
    expected_commit: str,
    expected_workflow_run_id: str,
    expected_lane: str,
    expected_base_commit: str | None = None,
    repository_root: Path | None = None,
) -> dict[str, Any]:
    """Validate exact-run exploration evidence and every referenced artifact by content.

    Artifact hashes establish byte identity, not truth. Engine status, budget,
    commit, target, version and denominators are independently checked below.
    """
    if expected_lane not in EXPLORATION_BUDGETS:
        raise EvidenceError(f"unknown required exploration lane {expected_lane!r}")
    if not re.fullmatch(r"[0-9a-f]{40}", expected_commit):
        raise EvidenceError("acceptance requires a full lowercase commit SHA")
    _validate_run_id(expected_workflow_run_id, "acceptance")
    if path.is_symlink():
        raise EvidenceError("exploration evidence envelope must not be a symlink")
    try:
        envelope_bytes = path.read_bytes()
    except OSError as exc:
        raise EvidenceError(f"required exploration report {path} is missing: {exc}") from exc
    if len(envelope_bytes) > EXPLORATION_MAX_ENVELOPE_BYTES:
        raise EvidenceError("exploration evidence envelope exceeds 16 MiB")
    try:
        envelope = json.loads(envelope_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvidenceError(f"exploration evidence {path} is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(envelope, dict):
        raise EvidenceError("exploration evidence envelope must be a JSON object")
    if (
        envelope.get("schema_version") != EXPLORATION_SCHEMA_VERSION
        or type(envelope.get("schema_version")) is not int
    ):
        raise EvidenceError("exploration evidence has an unsupported schema version")
    if (
        envelope.get("policy_version") != EXPLORATION_POLICY_VERSION
        or type(envelope.get("policy_version")) is not int
    ):
        raise EvidenceError("exploration evidence has an unsupported policy version")
    if envelope.get("lane") != expected_lane:
        raise EvidenceError("exploration evidence belongs to another lane")
    if envelope.get("commit") != expected_commit:
        raise EvidenceError("exploration evidence belongs to another commit")
    if envelope.get("workflow_run_id") != expected_workflow_run_id:
        raise EvidenceError("exploration evidence belongs to another workflow run or attempt")
    base_commit = _exploration_sha(envelope.get("base_commit"), "base")
    normalized_expected_base = expected_base_commit or expected_commit
    if set(normalized_expected_base) == {"0"} or normalized_expected_base == expected_commit:
        if repository_root is not None:
            try:
                parent = subprocess.run(
                    [
                        "git",
                        "-C",
                        str(repository_root.resolve(strict=True)),
                        "rev-parse",
                        f"{expected_commit}^1",
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=30,
                ).stdout.strip()
            except OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired:
                parent = expected_commit
            normalized_expected_base = (
                parent if re.fullmatch(r"[0-9a-f]{40}", parent) else expected_commit
            )
        else:
            normalized_expected_base = expected_commit
    _exploration_sha(normalized_expected_base, "expected base")
    if base_commit != normalized_expected_base:
        raise EvidenceError("exploration evidence compares a different base commit")
    if not isinstance(envelope.get("event_name"), str) or envelope["event_name"] not in {
        "push",
        "pull_request",
        "workflow_dispatch",
    }:
        raise EvidenceError("exploration evidence has an unsupported event identity")
    started = _exploration_timestamp(envelope.get("started_at"), "start")
    finished = _exploration_timestamp(envelope.get("finished_at"), "finish")
    if finished < started:
        raise EvidenceError("exploration evidence finishes before it starts")
    duration = envelope.get("duration_seconds")
    if (
        isinstance(duration, bool)
        or not isinstance(duration, (int, float))
        or not math.isfinite(duration)
        or duration < 0
    ):
        raise EvidenceError("exploration evidence has an invalid elapsed duration")
    inventory = envelope.get("inventory")
    if (
        not isinstance(inventory, dict)
        or _exploration_int(
            inventory.get("tracked_files"), "inventory tracked-file count", minimum=1
        )
        < 1
    ):
        raise EvidenceError("exploration evidence has an empty source inventory")
    if not isinstance(inventory.get("tree_sha"), str) or not _GIT_TREE_SHA_PATTERN.fullmatch(
        inventory["tree_sha"]
    ):
        raise EvidenceError("exploration evidence has an invalid source inventory tree SHA")
    if not isinstance(
        envelope.get("target_inventory_sha256"), str
    ) or not _SHA256_PATTERN.fullmatch(envelope["target_inventory_sha256"]):
        raise EvidenceError("exploration evidence has an invalid target inventory digest")
    if repository_root is not None:
        try:
            resolved_root = repository_root.resolve(strict=True)
            actual_commit = subprocess.run(
                ["git", "-C", str(resolved_root), "rev-parse", "--verify", "HEAD^{commit}"],
                check=True,
                capture_output=True,
                text=True,
                timeout=30,
            ).stdout.strip()
            actual_count, actual_tree = commit_tree_identity(resolved_root, expected_commit)
        except (
            OSError,
            subprocess.CalledProcessError,
            subprocess.TimeoutExpired,
            InventoryError,
        ) as exc:
            raise EvidenceError(f"cannot verify exploration source inventory: {exc}") from exc
        if actual_commit != expected_commit:
            raise EvidenceError("exploration source inventory checkout has a different commit")
        if actual_tree != inventory["tree_sha"] or actual_count != inventory["tracked_files"]:
            raise EvidenceError(
                "exploration source inventory does not match the assessed commit tree "
                f"(expected tree {inventory['tree_sha']} with {inventory['tracked_files']} files; "
                f"checked-out tree is {actual_tree} with {actual_count} files)"
            )
    if repository_root is not None and expected_lane == "changed-code":
        try:
            actual_impact = build_impact_report(
                resolved_root, normalized_expected_base, expected_commit
            ).to_dict()
        except (
            OSError,
            ValueError,
            subprocess.SubprocessError,
            InventoryError,
            ImpactAnalysisError,
        ) as exc:
            raise EvidenceError(
                f"cannot independently recompute changed-code impact: {exc}"
            ) from exc
        if envelope.get("impact") != actual_impact:
            raise EvidenceError(
                "changed-code impact differs from independently recomputed commit diff"
            )
    catalog = envelope.get("target_inventory")
    if (
        not isinstance(catalog, dict)
        or not isinstance(catalog.get("engines"), list)
        or not isinstance(catalog.get("targets"), list)
    ):
        raise EvidenceError("exploration evidence is missing the registered target inventory")
    catalog_bytes = json.dumps(catalog, sort_keys=True, separators=(",", ":")).encode()
    if hashlib.sha256(catalog_bytes).hexdigest() != envelope["target_inventory_sha256"]:
        raise EvidenceError("exploration target inventory digest does not match its contents")
    engine_catalog = {
        (item.get("name"), item.get("version"), item.get("type"))
        for item in catalog["engines"]
        if isinstance(item, dict)
    }
    if engine_catalog != {
        (name, version, ENGINE_TYPES[name]) for name, version in ENGINE_VERSIONS.items()
    }:
        raise EvidenceError(
            "exploration target inventory does not match registered engine identities"
        )
    target_catalog = {
        item.get("name"): item for item in catalog["targets"] if isinstance(item, dict)
    }
    if len(target_catalog) != len(TARGET_CONTRACTS) or set(target_catalog) != set(TARGET_CONTRACTS):
        raise EvidenceError(
            "exploration target inventory does not match the reviewed target catalog"
        )
    for name, contract in TARGET_CONTRACTS.items():
        target_record = target_catalog[name]
        if (
            not isinstance(target_record.get("description"), str)
            or not target_record["description"].strip()
            or target_record.get("capability_tags") != [contract.capability_tag]
            or target_record.get("description") != contract.description
            or target_record.get("options") != dict(contract.options)
        ):
            raise EvidenceError(f"exploration target {name!r} differs from its reviewed contract")
    runtime = envelope.get("runtime")
    if (
        not isinstance(runtime, dict)
        or not isinstance(runtime.get("python"), str)
        or not runtime["python"].startswith("3.14.")
    ):
        raise EvidenceError("exploration evidence has an unsupported runtime identity")
    distributions = runtime.get("distributions")
    if not isinstance(distributions, dict):
        raise EvidenceError("exploration evidence has no engine distribution inventory")
    for selected_engine in EXPLORATION_VERSIONS:
        distribution = ENGINE_DISTRIBUTIONS[selected_engine]
        if distributions.get(distribution) != EXPLORATION_VERSIONS[selected_engine]:
            raise EvidenceError(f"exploration runtime does not contain pinned {distribution}")
    impact = envelope.get("impact")
    if expected_lane == "changed-code":
        if (
            not isinstance(impact, dict)
            or impact.get("head_commit") != expected_commit
            or impact.get("base_commit") != envelope["base_commit"]
        ):
            raise EvidenceError("changed-code impact report is bound to another source range")
    elif impact is not None:
        raise EvidenceError("repository-wide campaign must not claim a changed-code impact range")
    expected_pairs = _expected_exploration_pairs(expected_lane, impact)
    decisions = envelope.get("target_decisions")
    if not isinstance(decisions, list) or len(decisions) != len(EXPLORATION_SUPPORTED_PAIRS):
        raise EvidenceError("exploration target inventory is missing registered pair decisions")
    selected_pairs: set[tuple[str, str]] = set()
    decision_pairs: set[tuple[str, str]] = set()
    for decision in decisions:
        if not isinstance(decision, dict):
            raise EvidenceError("exploration target decision is malformed")
        pair = (decision.get("engine"), decision.get("target"))
        if pair not in EXPLORATION_SUPPORTED_PAIRS or pair in decision_pairs:
            raise EvidenceError(
                "exploration target inventory contains an unknown or duplicate pair"
            )
        decision_pairs.add(pair)
        if (
            type(decision.get("selected")) is not bool
            or not isinstance(decision.get("reason"), str)
            or not decision["reason"].strip()
        ):
            raise EvidenceError("exploration selection decision is missing its explicit rationale")
        expected_budget = EXPLORATION_BUDGETS[expected_lane][str(pair[0])]
        if (
            _exploration_int(decision.get("budget_seconds"), "planned target budget", minimum=1)
            != expected_budget
        ):
            raise EvidenceError("exploration selection decision uses a budget outside policy")
        if decision["selected"]:
            selected_pairs.add(pair)
    if decision_pairs != set(EXPLORATION_SUPPORTED_PAIRS) or selected_pairs != expected_pairs:
        raise EvidenceError("exploration target selection does not match the declared lane policy")
    runs = envelope.get("runs")
    if not isinstance(runs, list) or len(runs) != len(expected_pairs):
        raise EvidenceError("exploration evidence omits a required selected engine/target run")
    summaries: list[dict[str, Any]] = []
    seen_runs: set[tuple[str, str]] = set()
    for run in runs:
        if not isinstance(run, dict):
            raise EvidenceError("exploration engine run is malformed")
        summary = _validate_native_exploration_result(
            run,
            expected_commit=expected_commit,
            lane=expected_lane,
            repository_root=repository_root,
        )
        pair = (summary["engine"], summary["target"])
        if pair in seen_runs or pair not in expected_pairs:
            raise EvidenceError(
                "exploration report has a duplicate or unselected engine/target result"
            )
        seen_runs.add(pair)
        summaries.append(summary)
    artifact_entries = envelope.get("artifacts")
    if (
        not isinstance(artifact_entries, list)
        or not artifact_entries
        or len(artifact_entries) > EXPLORATION_MAX_FILES
    ):
        raise EvidenceError(
            "exploration artifact manifest is empty or exceeds the file-count limit"
        )
    root = path.parent.resolve(strict=True)
    envelope_file = path.resolve(strict=True)
    manifest: dict[str, tuple[int, str]] = {}
    total = 0
    for item in artifact_entries:
        if not isinstance(item, dict):
            raise EvidenceError("exploration artifact manifest entry is malformed")
        reference = item.get("path")
        if not isinstance(reference, str) or reference in manifest:
            raise EvidenceError(
                "exploration artifact manifest contains a duplicate or invalid path"
            )
        artifact_path = _safe_artifact_path(root, reference)
        size, digest = _exploration_digest(artifact_path, max_bytes=EXPLORATION_MAX_FILE_BYTES)
        declared_size = _exploration_int(item.get("size_bytes"), "artifact byte size")
        declared_hash = item.get("sha256")
        if (
            size != declared_size
            or not isinstance(declared_hash, str)
            or not _SHA256_PATTERN.fullmatch(declared_hash)
            or digest != declared_hash
        ):
            raise EvidenceError(f"exploration artifact digest/size mismatch for {reference!r}")
        total += size
        if total > EXPLORATION_MAX_TOTAL_BYTES:
            raise EvidenceError("exploration artifacts exceed the 128 MiB total size limit")
        manifest[reference] = (size, digest)
    for run in runs:
        result = run["orchestration"]["results"][0]
        evidence = result.get("engine_evidence")
        native = evidence.get("report") if isinstance(evidence, dict) else None
        if not isinstance(native, dict) or run.get("engine") != "atheris-libfuzzer":
            continue
        native_run_id = native.get("run_id")
        if not isinstance(native_run_id, str) or not native_run_id:
            raise EvidenceError("Atheris report has no stable artifact run identifier")
        for corpus_item in native.get("corpus", []):
            if not isinstance(corpus_item, dict):
                raise EvidenceError("Atheris corpus manifest is malformed")
            corpus_name = corpus_item.get("name")
            corpus_digest = corpus_item.get("sha256")
            corpus_size = corpus_item.get("size_bytes")
            suffix = f"/{native_run_id}/corpus/{corpus_name}"
            matches = [record for record in manifest if record.endswith(suffix)]
            if len(matches) != 1 or manifest[matches[0]] != (corpus_size, corpus_digest):
                raise EvidenceError(
                    "Atheris corpus artifact is absent or mismatches its native manifest"
                )
        # _validate_native_exploration_result has already validated each native finding's shape.
        for finding in native.get("findings", []):
            finding_name = finding.get("name")
            suffix = f"/{native_run_id}/artifacts/{finding_name}"
            matches = [record for record in manifest if record.endswith(suffix)]
            if len(matches) != 1 or manifest[matches[0]][1] != finding.get("sha256"):
                raise EvidenceError(
                    "Atheris finding artifact is absent or mismatches its native hash"
                )
            minimized = finding.get("minimized_case")
            if minimized is not None:
                if not isinstance(minimized, dict):
                    raise EvidenceError("Atheris minimized case manifest is malformed")
                mini_suffix = f"/{native_run_id}/artifacts/{minimized.get('name')}"
                mini_matches = [record for record in manifest if record.endswith(mini_suffix)]
                if len(mini_matches) != 1 or manifest[mini_matches[0]] != (
                    minimized.get("size_bytes"),
                    minimized.get("sha256"),
                ):
                    raise EvidenceError("Atheris minimized replay artifact is absent or mismatched")
    actual_files: set[str] = set()
    for candidate in root.rglob("*"):
        if candidate.is_symlink():
            raise EvidenceError("exploration artifact bundle contains a symlink")
        # `path` may be relative (the workflow passes reports/...); compare
        # against its resolved counterpart so the envelope itself is excluded.
        if candidate.is_file() and candidate != envelope_file:
            actual_files.add(candidate.relative_to(root).as_posix())
    if actual_files != set(manifest):
        raise EvidenceError("exploration artifact bundle has missing or unmanifested files")
    for run in runs:
        orchestration_path = run.get("orchestration_artifact")
        native_path = run.get("native_artifact")
        if not isinstance(orchestration_path, str):
            raise EvidenceError("exploration run is missing its orchestration artifact reference")
        if orchestration_path not in manifest:
            raise EvidenceError(
                "exploration run references an orchestration artifact absent from the manifest"
            )
        orchestration_doc = _load_exploration_json(_safe_artifact_path(root, orchestration_path))
        result = run["orchestration"]["results"][0]
        evidence = result.get("engine_evidence")
        native_embedded = evidence.get("report") if isinstance(evidence, dict) else None
        if orchestration_doc != run["orchestration"]:
            raise EvidenceError("orchestration report bytes differ from the embedded evidence")
        if native_path is None:
            if isinstance(native_embedded, dict):
                raise EvidenceError(
                    "native report is embedded but its artifact reference is missing"
                )
            if result.get("status") in {"completed", "findings"}:
                raise EvidenceError("completed or findings exploration omitted its native artifact")
        else:
            if (
                not isinstance(native_path, str)
                or native_path not in manifest
                or not isinstance(native_embedded, dict)
            ):
                raise EvidenceError(
                    "exploration run references a missing or unmanifested native artifact"
                )
            native_doc = _load_exploration_json(_safe_artifact_path(root, native_path))
            if native_doc != native_embedded:
                raise EvidenceError("native report bytes differ from the embedded engine report")
    return {
        "schema_version": envelope["schema_version"],
        "policy_version": envelope["policy_version"],
        "lane": expected_lane,
        "commit": expected_commit,
        "workflow_run_id": expected_workflow_run_id,
        "base_commit": envelope["base_commit"],
        "inventory": inventory,
        "selected_targets": [
            {
                "engine": summary["engine"],
                "target": summary["target"],
                "budget_seconds": summary["budget_seconds"],
                "status": summary["status"],
                "summary": summary["summary"],
            }
            for summary in summaries
        ],
        "unexamined_modules": _unexamined_affected_modules(impact, summaries),
        "limitations": envelope.get("limitations", []),
        "artifact_count": len(manifest),
        "artifact_bytes": total,
    }

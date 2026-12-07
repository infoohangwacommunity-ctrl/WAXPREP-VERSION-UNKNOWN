"""Evidence serialisation and required-report validation tests for Stage 10."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from waxprep.ci.acceptance import CheckClass, ExecutionPhase, Status
from waxprep.ci.evidence import (
    EvidenceError,
    build_record,
    load_evidence,
    parse_status,
    read_record,
    record_to_dict,
    validate_coverage_xml,
    validate_sbom_json,
    write_record,
)

pytestmark = pytest.mark.regression

COMMIT = "a" * 40


def coverage_xml(
    path: Path,
    *,
    rate: str | None = "1.0",
    branch_rate: str | None = "1.0",
    root: str = "coverage",
    lines_valid: int | None = None,
    lines_covered: int | None = None,
    branches_valid: int | None = None,
    branches_covered: int | None = None,
) -> Path:
    """Write a coverage.py-shaped report.

    Real ``coverage.xml`` always carries the covered/valid counts alongside the
    rates. By default the counts are consistent with the requested rates so the
    fixture mirrors a genuine report; pass explicit counts to build a report
    whose stated rate contradicts its own counters.
    """

    def count(rate_value: str | None, valid: int, explicit: int | None) -> int:
        if explicit is not None:
            return explicit
        try:
            return round(float(rate_value or "1") * valid)
        except ValueError, OverflowError:
            return valid

    attributes = ""
    if rate is not None:
        attributes += f' line-rate="{rate}"'
    if branch_rate is not None:
        attributes += f' branch-rate="{branch_rate}"'
    valid_lines = 10000 if lines_valid is None else lines_valid
    valid_branches = 10000 if branches_valid is None else branches_valid
    attributes += (
        f' lines-valid="{valid_lines}" lines-covered="{count(rate, valid_lines, lines_covered)}"'
    )
    attributes += f' branches-valid="{valid_branches}" branches-covered="{count(branch_rate, valid_branches, branches_covered)}"'
    path.write_text(
        f'<?xml version="1.0" ?><{root}{attributes}>'
        '<packages><package><classes><class filename="example.py">'
        '<lines><line number="1" hits="1"/></lines>'
        f"</class></classes></package></packages></{root}>",
        encoding="utf-8",
    )
    return path


def sbom_json(path: Path, payload: object) -> Path:
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def valid_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "job": "quality-gate",
        "check_class": "blocking",
        "status": "success",
        "commit": COMMIT,
        "workflow_run_id": "1-1",
        "recorded_at": "2026-11-25T00:00:00+00:00",
    }
    payload.update(overrides)
    return payload


def write_payload(path: Path, payload: dict[str, Any]) -> Path:
    return sbom_json(path, payload)


def test_parse_status_normalises_known_outcomes() -> None:
    assert parse_status("success") is Status.SUCCESS
    assert parse_status("skipped") is Status.SKIPPED


def test_parse_status_rejects_unknown_outcomes() -> None:
    with pytest.raises(EvidenceError, match="unrecognised job status"):
        parse_status("neutral")


def test_build_record_uses_current_time_and_keeps_exit_code() -> None:
    record = build_record(
        job="quality-gate",
        check_class="blocking",
        status="success",
        commit=COMMIT,
        workflow_run_id="99-1",
        exit_code=0,
    )

    assert record.check_class is CheckClass.BLOCKING
    assert record.status is Status.SUCCESS
    assert record.exit_code == 0
    assert record.phase is ExecutionPhase.CHECK
    assert record.recorded_at


def test_build_record_accepts_an_explicit_timestamp() -> None:
    moment = datetime(2026, 11, 25, 12, 0, tzinfo=UTC)

    record = build_record(
        job="pyright",
        check_class="advisory",
        status="failure",
        commit=COMMIT,
        workflow_run_id="99-2",
        phase="setup",
        recorded_at=moment,
    )

    assert record.recorded_at == "2026-11-25T12:00:00+00:00"
    assert record.exit_code is None
    assert record.phase is ExecutionPhase.SETUP


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"job": ""}, "job id must not be empty"),
        ({"job": "Quality Gate"}, "unusable job id"),
        ({"job": "../escape"}, "unusable job id"),
        ({"commit": ""}, "commit must not be empty"),
        ({"check_class": "optional"}, "unrecognised check class"),
        ({"status": "neutral"}, "unrecognised job status"),
        ({"phase": "deploy"}, "unrecognised execution phase"),
        ({"workflow_run_id": "run-1"}, "unusable workflow_run_id"),
        ({"workflow_run_id": "0-1"}, "unusable workflow_run_id"),
        ({"workflow_run_id": ""}, "unusable workflow_run_id"),
        ({"exit_code": 2}, "status 'success' with exit code 2"),
        ({"status": "failure", "exit_code": 0}, "status 'failure' with exit code 0"),
    ],
)
def test_build_record_rejects_invalid_input(kwargs: dict[str, Any], message: str) -> None:
    arguments: dict[str, Any] = {
        "job": "quality-gate",
        "check_class": "blocking",
        "status": "success",
        "commit": COMMIT,
        "workflow_run_id": "1-1",
    }
    arguments.update(kwargs)

    with pytest.raises(EvidenceError, match=message):
        build_record(**arguments)


def test_write_and_read_record_round_trip(tmp_path: Path) -> None:
    record = build_record(
        job="coverage-gate",
        check_class="blocking",
        status="failure",
        commit=COMMIT,
        workflow_run_id="7-1",
        exit_code=1,
    )

    path = write_record(tmp_path / "evidence", record)
    restored = read_record(path)

    assert restored == record
    assert record_to_dict(record)["status"] == "failure"
    assert record_to_dict(record)["exit_code"] == 1
    assert record_to_dict(record)["phase"] == "check"


def test_load_evidence_returns_records_in_name_order(tmp_path: Path) -> None:
    for job in ("vulture", "coverage-gate"):
        write_record(
            tmp_path,
            build_record(
                job=job,
                check_class="advisory" if job == "vulture" else "blocking",
                status="success",
                commit=COMMIT,
                workflow_run_id="1-1",
            ),
        )

    loaded = load_evidence(tmp_path)

    assert [record.job for record in loaded] == ["coverage-gate", "vulture"]


def test_load_evidence_of_absent_directory_is_empty(tmp_path: Path) -> None:
    assert load_evidence(tmp_path / "missing") == ()


def test_read_record_rejects_missing_file(tmp_path: Path) -> None:
    with pytest.raises(EvidenceError, match="cannot read evidence"):
        read_record(tmp_path / "absent.json")


def test_read_record_rejects_invalid_json(tmp_path: Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")

    with pytest.raises(EvidenceError, match="not valid JSON"):
        read_record(path)


def test_read_record_rejects_non_object_payload(tmp_path: Path) -> None:
    path = sbom_json(tmp_path / "list.json", [])

    with pytest.raises(EvidenceError, match="must be a JSON object"):
        read_record(path)


def test_read_record_rejects_missing_field(tmp_path: Path) -> None:
    path = sbom_json(tmp_path / "partial.json", {"job": "quality-gate"})

    with pytest.raises(EvidenceError, match="no usable 'status' string"):
        read_record(path)


def test_read_record_rejects_unknown_check_class(tmp_path: Path) -> None:
    path = write_payload(tmp_path / "class.json", valid_payload(check_class="optional"))

    with pytest.raises(EvidenceError, match="unknown check_class"):
        read_record(path)


@pytest.mark.parametrize("value", [True, "0", 1.5])
def test_read_record_rejects_non_integer_exit_code(tmp_path: Path, value: object) -> None:
    path = write_payload(tmp_path / "exit.json", valid_payload(exit_code=value))

    with pytest.raises(EvidenceError, match="non-integer exit_code"):
        read_record(path)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"job": "Bad Job"}, "unusable job id"),
        ({"workflow_run_id": "workflow-7"}, "unusable workflow_run_id"),
        ({"recorded_at": "yesterday"}, "not an ISO 8601 timestamp"),
        ({"recorded_at": "2026-11-25T00:00:00"}, "without a timezone"),
        ({"recorded_at": "2026-11-25"}, "without a timezone"),
        ({"exit_code": 4}, "status 'success' with exit code 4"),
        ({"status": "failure", "exit_code": 0}, "status 'failure' with exit code 0"),
        ({"phase": "deploy"}, "unknown phase"),
        ({"phase": 7}, "non-string phase"),
    ],
)
def test_read_record_rejects_inconsistent_payloads(
    tmp_path: Path, overrides: dict[str, Any], message: str
) -> None:
    payload = valid_payload(**overrides)
    file_name = "quality-gate.json" if payload.get("job") == "quality-gate" else "record.json"
    if not isinstance(payload.get("job"), str) or payload["job"] != "quality-gate":
        file_name = "record.json"
    path = write_payload(tmp_path / file_name, payload)

    with pytest.raises(EvidenceError, match=message):
        read_record(path)


def test_read_record_rejects_a_job_that_does_not_match_its_file_name(tmp_path: Path) -> None:
    path = write_payload(tmp_path / "smoke-test.json", valid_payload(job="quality-gate"))

    with pytest.raises(EvidenceError, match="does not match its file name"):
        read_record(path)


def test_read_record_accepts_a_setup_phase_advisory_record(tmp_path: Path) -> None:
    path = write_payload(
        tmp_path / "pyright.json",
        valid_payload(
            job="pyright",
            check_class="advisory",
            status="failure",
            exit_code=1,
            phase="setup",
        ),
    )

    record = read_record(path)

    assert record.phase is ExecutionPhase.SETUP
    assert record.status is Status.FAILURE


def test_valid_coverage_report_passes(tmp_path: Path) -> None:
    validate_coverage_xml(coverage_xml(tmp_path / "coverage.xml"))


def test_missing_coverage_report_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(EvidenceError, match="is missing"):
        validate_coverage_xml(tmp_path / "absent.xml")


def test_malformed_coverage_report_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "coverage.xml"
    path.write_text("<coverage", encoding="utf-8")

    with pytest.raises(EvidenceError, match="not valid XML"):
        validate_coverage_xml(path)


def test_coverage_report_with_wrong_root_is_rejected(tmp_path: Path) -> None:
    path = coverage_xml(tmp_path / "coverage.xml", root="report")

    with pytest.raises(EvidenceError, match="expected 'coverage'"):
        validate_coverage_xml(path)


def test_coverage_report_without_rate_is_rejected(tmp_path: Path) -> None:
    path = coverage_xml(tmp_path / "coverage.xml", rate=None)

    with pytest.raises(EvidenceError, match="no line-rate attribute"):
        validate_coverage_xml(path)


def test_coverage_report_with_unparseable_rate_is_rejected(tmp_path: Path) -> None:
    path = coverage_xml(tmp_path / "coverage.xml", rate="high")

    with pytest.raises(EvidenceError, match="non-numeric line-rate"):
        validate_coverage_xml(path)


def test_coverage_below_threshold_is_rejected(tmp_path: Path) -> None:
    path = coverage_xml(tmp_path / "coverage.xml", rate="0.9949")

    with pytest.raises(EvidenceError, match="below the required"):
        validate_coverage_xml(path)


# ── Branch coverage evidence (Task §6.5, §6.8 adversarial proof) ──────────────


def test_branch_coverage_report_passes_at_both_rates(tmp_path: Path) -> None:
    validate_coverage_xml(coverage_xml(tmp_path / "coverage.xml"))


def test_missing_branch_rate_is_rejected_when_branch_policy_is_active(tmp_path: Path) -> None:
    path = coverage_xml(tmp_path / "coverage.xml", branch_rate=None)

    with pytest.raises(EvidenceError, match="no branch-rate attribute"):
        validate_coverage_xml(path)


def test_branch_coverage_below_threshold_is_rejected(tmp_path: Path) -> None:
    path = coverage_xml(tmp_path / "coverage.xml", branch_rate="0.9743")

    with pytest.raises(EvidenceError, match="branch-rate=0.9743"):
        validate_coverage_xml(path)


def test_branch_coverage_can_be_disabled_explicitly(tmp_path: Path) -> None:
    # A report without branch data passes only when branch policy is switched off.
    validate_coverage_xml(
        coverage_xml(tmp_path / "coverage.xml", branch_rate=None), minimum_branch=None
    )


def test_non_numeric_branch_rate_is_rejected(tmp_path: Path) -> None:
    path = coverage_xml(tmp_path / "coverage.xml", branch_rate="full")

    with pytest.raises(EvidenceError, match="non-numeric branch-rate"):
        validate_coverage_xml(path)


def test_negative_line_rate_is_rejected(tmp_path: Path) -> None:
    path = coverage_xml(tmp_path / "coverage.xml", rate="-0.1")

    with pytest.raises(EvidenceError, match="outside"):
        validate_coverage_xml(path)


def test_line_rate_above_one_is_rejected(tmp_path: Path) -> None:
    path = coverage_xml(tmp_path / "coverage.xml", rate="1.5")

    with pytest.raises(EvidenceError, match="outside"):
        validate_coverage_xml(path)


def test_nan_line_rate_is_rejected(tmp_path: Path) -> None:
    path = coverage_xml(tmp_path / "coverage.xml", rate="nan")

    with pytest.raises(EvidenceError, match="outside"):
        validate_coverage_xml(path)


def test_branch_rate_above_one_is_rejected(tmp_path: Path) -> None:
    path = coverage_xml(tmp_path / "coverage.xml", branch_rate="inf")

    with pytest.raises(EvidenceError, match="outside"):
        validate_coverage_xml(path)


# ── Counter consistency: a rate that contradicts its own counts is not evidence ──


def test_line_rate_contradicted_by_counts_is_rejected(tmp_path: Path) -> None:
    # Claims 100% lines while covering 3 of 1000 — the exact forgery shape.
    path = coverage_xml(
        tmp_path / "coverage.xml",
        rate="1.0",
        lines_valid=1000,
        lines_covered=3,
        branches_valid=500,
        branches_covered=500,
    )

    with pytest.raises(EvidenceError, match="line-rate=1.0 .* contradicts its own counters"):
        validate_coverage_xml(path)


def test_branch_rate_contradicted_by_counts_is_rejected(tmp_path: Path) -> None:
    path = coverage_xml(
        tmp_path / "coverage.xml",
        branch_rate="1.0",
        lines_valid=100,
        lines_covered=100,
        branches_valid=500,
        branches_covered=7,
    )

    with pytest.raises(EvidenceError, match="branch-rate=1.0 .* contradicts its own counters"):
        validate_coverage_xml(path)


def test_consistent_counts_are_accepted(tmp_path: Path) -> None:
    validate_coverage_xml(
        coverage_xml(
            tmp_path / "coverage.xml",
            lines_valid=1000,
            lines_covered=1000,
            branches_valid=400,
            branches_covered=400,
        )
    )


def test_coverage_report_without_branch_measurement_is_rejected(tmp_path: Path) -> None:
    # Zero branches measured is not 100% branch coverage — it is no evidence.
    path = coverage_xml(
        tmp_path / "coverage.xml",
        lines_valid=100,
        lines_covered=100,
        branches_valid=0,
        branches_covered=0,
    )

    with pytest.raises(EvidenceError, match="no branches were measured"):
        validate_coverage_xml(path)


def test_zero_branch_measurement_passes_only_when_branch_policy_is_off(tmp_path: Path) -> None:
    validate_coverage_xml(
        coverage_xml(
            tmp_path / "coverage.xml",
            lines_valid=100,
            lines_covered=100,
            branches_valid=0,
            branches_covered=0,
        ),
        minimum_branch=None,
    )


def test_nan_policy_minimum_is_rejected(tmp_path: Path) -> None:
    # A nan threshold would make ``rate < nan`` always False and pass anything.
    path = coverage_xml(tmp_path / "coverage.xml")

    with pytest.raises(EvidenceError, match="finite rate"):
        validate_coverage_xml(path, minimum=float("nan"))


def test_out_of_range_branch_minimum_is_rejected(tmp_path: Path) -> None:
    path = coverage_xml(tmp_path / "coverage.xml")

    with pytest.raises(EvidenceError, match="finite rate"):
        validate_coverage_xml(path, minimum_branch=2.0)


def test_infinite_policy_minimum_is_rejected(tmp_path: Path) -> None:
    path = coverage_xml(tmp_path / "coverage.xml")

    with pytest.raises(EvidenceError, match="finite rate"):
        validate_coverage_xml(path, minimum=float("inf"))


def valid_sbom() -> dict[str, object]:
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "components": [{"name": "fastapi", "purl": "pkg:pypi/fastapi@1.0.0"}],
    }


def test_valid_sbom_passes(tmp_path: Path) -> None:
    validate_sbom_json(sbom_json(tmp_path / "sbom.json", valid_sbom()))


def test_missing_sbom_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(EvidenceError, match="is missing"):
        validate_sbom_json(tmp_path / "absent.json")


def test_sbom_with_invalid_json_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "sbom.json"
    path.write_text("{", encoding="utf-8")

    with pytest.raises(EvidenceError, match="not valid JSON"):
        validate_sbom_json(path)


def test_sbom_non_object_payload_is_rejected(tmp_path: Path) -> None:
    path = sbom_json(tmp_path / "sbom.json", ["components"])

    with pytest.raises(EvidenceError, match="must be a JSON object"):
        validate_sbom_json(path)


def test_sbom_with_wrong_format_is_rejected(tmp_path: Path) -> None:
    payload = valid_sbom()
    payload["bomFormat"] = "SPDX"
    path = sbom_json(tmp_path / "sbom.json", payload)

    with pytest.raises(EvidenceError, match="bomFormat"):
        validate_sbom_json(path)


def test_sbom_without_components_is_rejected(tmp_path: Path) -> None:
    payload = valid_sbom()
    payload["components"] = []
    path = sbom_json(tmp_path / "sbom.json", payload)

    with pytest.raises(EvidenceError, match="contains no components"):
        validate_sbom_json(path)


def test_sbom_with_non_list_components_is_rejected(tmp_path: Path) -> None:
    payload = valid_sbom()
    payload["components"] = "fastapi"
    path = sbom_json(tmp_path / "sbom.json", payload)

    with pytest.raises(EvidenceError, match="contains no components"):
        validate_sbom_json(path)


@pytest.mark.parametrize("component", [{"name": "fastapi"}, "fastapi"])
def test_sbom_component_without_purl_is_rejected(tmp_path: Path, component: object) -> None:
    payload = valid_sbom()
    payload["components"] = [component]
    path = sbom_json(tmp_path / "sbom.json", payload)

    with pytest.raises(EvidenceError, match="without a purl identifier"):
        validate_sbom_json(path)


# ── Counter consistency: malformed counters are rejected, not trusted ───────


def test_non_integer_counters_are_rejected(tmp_path: Path) -> None:
    path = coverage_xml(
        tmp_path / "coverage.xml",
        rate="1.0",
        branch_rate="1.0",
        lines_valid=100,
        lines_covered=100,
        branches_valid="lots",  # type: ignore[arg-type]
        branches_covered=100,
    )

    with pytest.raises(EvidenceError, match="non-integer"):
        validate_coverage_xml(path)


def test_negative_counters_are_rejected(tmp_path: Path) -> None:
    path = coverage_xml(
        tmp_path / "coverage.xml",
        rate="1.0",
        branch_rate="1.0",
        lines_valid=100,
        lines_covered=-1,
        branches_valid=100,
        branches_covered=100,
    )

    with pytest.raises(EvidenceError, match="negative"):
        validate_coverage_xml(path)


def test_covered_count_above_valid_count_is_rejected(tmp_path: Path) -> None:
    path = coverage_xml(
        tmp_path / "coverage.xml",
        rate="1.0",
        branch_rate="1.0",
        lines_valid=10,
        lines_covered=11,
        branches_valid=10,
        branches_covered=10,
    )

    with pytest.raises(EvidenceError, match="above lines-valid"):
        validate_coverage_xml(path)


def test_non_integer_branch_valid_is_rejected_by_the_zero_branch_check(tmp_path: Path) -> None:
    # ``branches-valid`` is read twice (consistency and the zero-measurement
    # check); a non-numeric value must raise EvidenceError from either path,
    # never a bare ValueError escaping the validator.
    path = coverage_xml(
        tmp_path / "coverage.xml",
        rate="1.0",
        branch_rate="1.0",
        lines_valid=100,
        lines_covered=100,
        branches_valid="many",  # type: ignore[arg-type]
        branches_covered=100,
    )

    with pytest.raises(EvidenceError):
        validate_coverage_xml(path)


@pytest.mark.parametrize(
    "attribute",
    ["lines-valid", "lines-covered", "branches-valid", "branches-covered"],
)
def test_missing_individual_counters_are_rejected(tmp_path: Path, attribute: str) -> None:
    from xml.etree import ElementTree

    path = coverage_xml(tmp_path / "coverage.xml")
    tree = ElementTree.parse(path)
    del tree.getroot().attrib[attribute]
    tree.write(path)
    with pytest.raises(EvidenceError, match="requires both"):
        validate_coverage_xml(path)


def test_minimal_root_without_counters_or_files_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "coverage.xml"
    path.write_text('<coverage line-rate="1" branch-rate="1"/>', encoding="utf-8")
    with pytest.raises(EvidenceError):
        validate_coverage_xml(path)


@pytest.mark.parametrize("attribute", ["lines-valid", "branches-valid"])
def test_zero_denominator_is_rejected(tmp_path: Path, attribute: str) -> None:
    from xml.etree import ElementTree

    path = coverage_xml(tmp_path / "coverage.xml")
    tree = ElementTree.parse(path)
    root = tree.getroot()
    root.set(attribute, "0")
    root.set(attribute.replace("valid", "covered"), "0")
    tree.write(path)
    with pytest.raises(EvidenceError, match="no .* were measured"):
        validate_coverage_xml(path)


@pytest.mark.parametrize("value", ["nope", "1.0", "+1", "1_000", "9" * 5000])
def test_malformed_counter_is_evidence_error(tmp_path: Path, value: str) -> None:
    from xml.etree import ElementTree

    path = coverage_xml(tmp_path / "coverage.xml")
    tree = ElementTree.parse(path)
    tree.getroot().set("branches-valid", value)
    tree.write(path)
    with pytest.raises(EvidenceError, match="non-integer"):
        validate_coverage_xml(path)


def test_malformed_partial_branch_counters_never_raise_raw_value_error(tmp_path: Path) -> None:
    from xml.etree import ElementTree

    path = coverage_xml(tmp_path / "coverage.xml")
    tree = ElementTree.parse(path)
    tree.getroot().set("branches-valid", "nope")
    del tree.getroot().attrib["branches-covered"]
    tree.write(path)
    with pytest.raises(EvidenceError):
        validate_coverage_xml(path)


@pytest.mark.parametrize(
    "body",
    [
        "",
        "<packages/>",
        '<packages><package><classes><class filename="a.py"><lines/></class></classes></package></packages>',
        '<packages><package><classes><class filename=""><lines><line number="1" hits="1"/></lines></class></classes></package></packages>',
        '<packages><package><classes><class filename="a.py"><lines><line number="x" hits="1"/></lines></class></classes></package></packages>',
        '<packages><package><classes><class filename="a.py"><lines><line number="1" hits="x"/></lines></class></classes></package></packages>',
    ],
)
def test_report_needs_source_file_line_evidence(tmp_path: Path, body: str) -> None:
    path = tmp_path / "coverage.xml"
    path.write_text(
        '<coverage line-rate="1" branch-rate="1" lines-valid="1" lines-covered="1" '
        f'branches-valid="1" branches-covered="1">{body}</coverage>',
        encoding="utf-8",
    )
    with pytest.raises(EvidenceError, match="no measured source-file lines"):
        validate_coverage_xml(path)


def test_rounded_perfect_rate_does_not_pass_exact_100_percent(tmp_path: Path) -> None:
    path = coverage_xml(tmp_path / "coverage.xml", lines_valid=100000, lines_covered=99999)
    with pytest.raises(EvidenceError, match="contradicts its own counters"):
        validate_coverage_xml(path)
    # This is a genuine rounded rate under a deliberately less strict policy.
    validate_coverage_xml(path, minimum=0.99)


def test_rounded_perfect_branch_rate_does_not_pass_exact_100_percent(tmp_path: Path) -> None:
    path = coverage_xml(tmp_path / "coverage.xml", branches_valid=100000, branches_covered=99999)
    with pytest.raises(EvidenceError, match="contradicts its own counters"):
        validate_coverage_xml(path)
    validate_coverage_xml(path, minimum_branch=0.99)


def test_real_coverage_py_xml_is_accepted(tmp_path: Path) -> None:
    import subprocess
    import sys

    source = tmp_path / "sample.py"
    source.write_text(
        "def f(value):\n    if value:\n        return 1\n    return 2\nf(True)\nf(False)\n",
        encoding="utf-8",
    )
    subprocess.run(
        [sys.executable, "-m", "coverage", "run", "--branch", str(source)],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(
        [sys.executable, "-m", "coverage", "xml", "-o", "coverage.xml"],
        cwd=tmp_path,
        check=True,
    )
    validate_coverage_xml(tmp_path / "coverage.xml")


def test_real_coverage_source_with_empty_and_omitted_files(tmp_path: Path) -> None:
    import subprocess
    import sys
    from xml.etree import ElementTree

    package = tmp_path / "sample_package"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "worker.py").write_text(
        "def choose(value):\n    if value:\n        return 1\n    return 2\n", encoding="utf-8"
    )
    (package / "excluded.py").write_text("never_run = True\n", encoding="utf-8")
    (tmp_path / "main.py").write_text(
        "from sample_package.worker import choose\nchoose(True)\nchoose(False)\n", encoding="utf-8"
    )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "coverage",
            "run",
            "--branch",
            "--source=sample_package",
            "--omit=*/excluded.py",
            "main.py",
        ],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(
        [sys.executable, "-m", "coverage", "xml", "-o", "coverage.xml"],
        cwd=tmp_path,
        check=True,
    )
    report = tmp_path / "coverage.xml"
    root = ElementTree.parse(report).getroot()
    classes = root.findall("./packages/package/classes/class")
    assert any(c.get("filename", "").endswith("worker.py") for c in classes)
    assert any(
        c.get("filename", "").endswith("__init__.py") and not c.findall("./lines/line")
        for c in classes
    )
    assert not any(c.get("filename", "").endswith("excluded.py") for c in classes)
    validate_coverage_xml(report)


@pytest.mark.parametrize("measure_branches", [False, True])
def test_real_coverage_with_no_branch_opportunities(tmp_path: Path, measure_branches: bool) -> None:
    import subprocess
    import sys
    from xml.etree import ElementTree

    (tmp_path / "straight_line.py").write_text("value = 1\n", encoding="utf-8")
    command = [sys.executable, "-m", "coverage", "run"]
    if measure_branches:
        command.append("--branch")
    subprocess.run([*command, "straight_line.py"], cwd=tmp_path, check=True)
    subprocess.run(
        [sys.executable, "-m", "coverage", "xml", "-o", "coverage.xml"],
        cwd=tmp_path,
        check=True,
    )
    report = tmp_path / "coverage.xml"
    root = ElementTree.parse(report).getroot()
    assert root.get("branches-valid") == "0"
    assert root.get("branches-covered") == "0"
    with pytest.raises(EvidenceError, match="no branches were measured"):
        validate_coverage_xml(report)
    # Explicit branch-policy opt-out is distinct from zero branch measurement.
    validate_coverage_xml(report, minimum_branch=None)


def test_report_with_positive_covered_counter_needs_a_source_hit(tmp_path: Path) -> None:
    path = coverage_xml(tmp_path / "coverage.xml")
    path.write_text(
        path.read_text(encoding="utf-8").replace('hits="1"', 'hits="0"'), encoding="utf-8"
    )
    with pytest.raises(EvidenceError, match="no source hits"):
        validate_coverage_xml(path)


def test_all_uncovered_report_allowed_under_zero_minimum_policy(tmp_path: Path) -> None:
    path = coverage_xml(tmp_path / "coverage.xml", rate="0")
    path.write_text(
        path.read_text(encoding="utf-8").replace('hits="1"', 'hits="0"'), encoding="utf-8"
    )
    validate_coverage_xml(path, minimum=0)

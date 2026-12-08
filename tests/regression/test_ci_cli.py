"""CLI and report-rendering tests for Stage 10."""

from __future__ import annotations

import json
import runpy
import sys
from pathlib import Path

import pytest

from waxprep.ci.acceptance import (
    ADVISORY_JOBS,
    REQUIRED_JOBS,
    AcceptanceDecision,
    CheckClass,
    ExecutionPhase,
    Status,
    evaluate_acceptance,
)
from waxprep.ci.cli import _render_exploration_summary, main
from waxprep.ci.evidence import build_record, write_record
from waxprep.ci.report import decision_to_dict, render_markdown

pytestmark = pytest.mark.regression

COMMIT = "a" * 40
PROJECT_ROOT = Path(__file__).resolve().parents[2]
REPOSITORY_WORKFLOW = PROJECT_ROOT / ".github" / "workflows" / "quality-gate.yml"


def write_evidence(directory: Path, commit: str = COMMIT) -> None:
    for job in REQUIRED_JOBS:
        write_record(
            directory,
            build_record(
                job=job,
                check_class=CheckClass.BLOCKING.value,
                status=Status.SUCCESS.value,
                commit=commit,
                workflow_run_id="1-1",
                exit_code=0,
            ),
        )
    for job in ADVISORY_JOBS:
        write_record(
            directory,
            build_record(
                job=job,
                check_class=CheckClass.ADVISORY.value,
                status=Status.SUCCESS.value,
                commit=commit,
                workflow_run_id="1-1",
            ),
        )


def write_reports(
    directory: Path, rate: str = "1.0", branch_rate: str | None = "1.0"
) -> tuple[Path, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    coverage = directory / "coverage.xml"
    branch_attribute = "" if branch_rate is None else f' branch-rate="{branch_rate}"'
    line_count = round(float(rate) * 10000)
    branch_count = round(float(branch_rate or "1") * 10000)
    coverage.write_text(
        f'<?xml version="1.0" ?><coverage line-rate="{rate}"{branch_attribute} '
        f'lines-valid="10000" lines-covered="{line_count}" '
        f'branches-valid="10000" branches-covered="{branch_count}">'
        '<packages><package><classes><class filename="example.py">'
        '<lines><line number="1" hits="1"/></lines>'
        "</class></classes></package></packages></coverage>",
        "utf-8",
    )
    sbom = directory / "sbom.json"
    sbom.write_text(
        json.dumps({
            "bomFormat": "CycloneDX",
            "components": [{"name": "fastapi", "purl": "pkg:pypi/fastapi@1.0.0"}],
        }),
        encoding="utf-8",
    )
    return coverage, sbom


def accept_arguments(tmp_path: Path, evidence: Path, coverage: Path, sbom: Path) -> list[str]:
    return [
        "accept",
        "--evidence-dir",
        str(evidence),
        "--commit",
        COMMIT,
        "--run-id",
        "1-1",
        "--base-commit",
        COMMIT,
        "--exploration-changed",
        str(tmp_path / "exploration-changed" / "envelope.json"),
        "--exploration-repository",
        str(tmp_path / "exploration-repository" / "envelope.json"),
        "--coverage",
        str(coverage),
        "--sbom",
        str(sbom),
        "--report",
        str(tmp_path / "acceptance.json"),
    ]


def write_repository_workflow(root: Path) -> None:
    directory = root / ".github" / "workflows"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "quality-gate.yml").write_text(
        REPOSITORY_WORKFLOW.read_text(encoding="utf-8"), encoding="utf-8"
    )


def test_record_writes_evidence_and_reports_success(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status = main([
        "record",
        "--job",
        "quality-gate",
        "--class",
        "blocking",
        "--status",
        "success",
        "--commit",
        COMMIT,
        "--run-id",
        "1-1",
        "--output",
        str(tmp_path / "evidence"),
    ])

    assert status == 0
    assert (tmp_path / "evidence" / "quality-gate.json").exists()
    assert "Recorded quality-gate evidence" in capsys.readouterr().out


def test_record_stores_the_execution_phase(tmp_path: Path) -> None:
    assert (
        main([
            "record",
            "--job",
            "pyright",
            "--class",
            "advisory",
            "--status",
            "failure",
            "--phase",
            "setup",
            "--commit",
            COMMIT,
            "--run-id",
            "1-1",
            "--output",
            str(tmp_path / "evidence"),
        ])
        == 0
    )

    payload = json.loads((tmp_path / "evidence" / "pyright.json").read_text(encoding="utf-8"))

    assert payload["phase"] == ExecutionPhase.SETUP.value


def test_record_rejects_unusable_status(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    status = main([
        "record",
        "--job",
        "quality-gate",
        "--class",
        "blocking",
        "--status",
        "neutral",
        "--commit",
        COMMIT,
        "--run-id",
        "1-1",
        "--output",
        str(tmp_path),
    ])

    assert status == 1
    assert "CI evidence error" in capsys.readouterr().err


def test_record_rejects_an_unusable_run_id(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status = main([
        "record",
        "--job",
        "quality-gate",
        "--class",
        "blocking",
        "--status",
        "success",
        "--commit",
        COMMIT,
        "--run-id",
        "local",
        "--output",
        str(tmp_path),
    ])

    assert status == 1
    assert "CI evidence error" in capsys.readouterr().err


def test_accept_accepts_when_evidence_and_reports_are_valid(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evidence = tmp_path / "evidence"
    write_evidence(evidence)
    coverage, sbom = write_reports(tmp_path / "reports")
    report = tmp_path / "acceptance.json"
    summary = tmp_path / "summary.md"
    monkeypatch.setattr(
        "waxprep.ci.cli.validate_exploration_envelope",
        lambda path, **kwargs: {
            "lane": kwargs["expected_lane"],
            "selected_targets": [
                {
                    "engine": "mutmut",
                    "target": "core-pure",
                    "status": "completed",
                    "budget_seconds": 180,
                    "summary": {
                        "killed": 1,
                        "survived": 0,
                        "timeout": 0,
                        "invalid": 0,
                        "undetermined": 0,
                    },
                }
            ],
            "unexamined_modules": [],
            "limitations": [],
        },
    )

    status = main([
        *accept_arguments(tmp_path, evidence, coverage, sbom),
        "--summary",
        str(summary),
    ])

    assert status == 0
    written = json.loads(report.read_text(encoding="utf-8"))
    assert written["accepted"] is True
    assert written["workflow_run_id"] == "1-1"
    assert written["base_commit"] == COMMIT
    assert written["advisory"] == [
        {"job": "pyright", "state": "passed"},
        {"job": "vulture", "state": "passed"},
    ]
    assert "CI Acceptance Report" in summary.read_text(encoding="utf-8")
    assert "ACCEPTED" in capsys.readouterr().out


def test_accept_blocks_on_exploration_findings(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    evidence = tmp_path / "evidence"
    write_evidence(evidence)
    coverage, sbom = write_reports(tmp_path / "reports")
    monkeypatch.setattr(
        "waxprep.ci.cli.validate_exploration_envelope",
        lambda path, **kwargs: {
            "lane": kwargs["expected_lane"],
            "selected_targets": [{"engine": "mutmut", "target": "core-pure", "status": "findings"}],
            "unexamined_modules": [],
            "limitations": [],
        },
    )

    status = main(accept_arguments(tmp_path, evidence, coverage, sbom))

    assert status == 1
    assert "finished as findings (blocking)" in capsys.readouterr().out


def test_render_exploration_summary_covers_native_metrics_and_limitations() -> None:
    summary = _render_exploration_summary([
        {
            "lane": "changed-code",
            "selected_targets": [
                {
                    "engine": "mutmut",
                    "target": "core-pure",
                    "status": "completed",
                    "budget_seconds": 180,
                    "summary": {
                        "killed": 28,
                        "survived": 0,
                        "timeout": 0,
                        "invalid": 0,
                        "undetermined": 0,
                    },
                }
            ],
            "unexamined_modules": ["waxprep.unmapped"],
            "limitations": ["bounded campaign"],
        },
        {
            "lane": "repository-wide",
            "selected_targets": [
                {
                    "engine": "atheris-libfuzzer",
                    "target": "cron-parser",
                    "status": "completed",
                    "budget_seconds": 30,
                    "summary": {
                        "runs": 5,
                        "max_edge_coverage_events": 3,
                        "max_feature_count": 4,
                        "finding_count": 0,
                    },
                },
                "not-a-mapping",
                {
                    "engine": "mutmut",
                    "target": "without-summary",
                    "status": "failed",
                    "budget_seconds": 180,
                    "summary": None,
                },
            ],
            "unexamined_modules": [],
            "limitations": None,
        },
        {"lane": "empty", "selected_targets": [], "limitations": []},
    ])

    assert "killed=28" in summary
    assert "runs=5, edge-events=3, features=4, findings=0" in summary
    assert "Unexamined affected modules (changed-code):** waxprep.unmapped" in summary
    assert "bounded campaign" in summary
    assert "(no validated target)" in summary
    assert "failed | 180 | completed" in summary


def test_accept_rejects_missing_required_reports(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    evidence = tmp_path / "evidence"
    write_evidence(evidence)
    report = tmp_path / "acceptance.json"

    status = main([
        "accept",
        "--evidence-dir",
        str(evidence),
        "--commit",
        COMMIT,
        "--run-id",
        "1-1",
        "--base-commit",
        COMMIT,
        "--exploration-changed",
        str(tmp_path / "missing-changed.json"),
        "--exploration-repository",
        str(tmp_path / "missing-repository.json"),
        "--coverage",
        str(tmp_path / "absent.xml"),
        "--sbom",
        str(tmp_path / "absent.json"),
        "--report",
        str(report),
    ])

    assert status == 1
    written = json.loads(report.read_text(encoding="utf-8"))
    assert written["accepted"] is False
    assert len(written["failures"]) == 4
    assert "REJECTED" in capsys.readouterr().err


def test_accept_rejects_missing_evidence(tmp_path: Path) -> None:
    coverage, sbom = write_reports(tmp_path / "reports")

    status = main(accept_arguments(tmp_path, tmp_path / "absent-evidence", coverage, sbom))

    assert status == 1


def test_accept_rejects_an_empty_download_directory(tmp_path: Path) -> None:
    """A failed artifact download leaves an empty (or absent) evidence directory."""
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    coverage, sbom = write_reports(tmp_path / "reports")

    status = main(accept_arguments(tmp_path, evidence, coverage, sbom))

    written = json.loads((tmp_path / "acceptance.json").read_text(encoding="utf-8"))

    assert status == 1
    assert len(written["failures"]) == len(REQUIRED_JOBS) + 2


def test_accept_rejects_coverage_below_the_policy_threshold(tmp_path: Path) -> None:
    evidence = tmp_path / "evidence"
    write_evidence(evidence)
    coverage, sbom = write_reports(tmp_path / "reports", rate="0.99")

    status = main(accept_arguments(tmp_path, evidence, coverage, sbom))

    written = json.loads((tmp_path / "acceptance.json").read_text(encoding="utf-8"))

    assert status == 1
    assert any("below the required" in failure for failure in written["failures"])


def test_accept_rejects_branch_coverage_below_the_policy_threshold(tmp_path: Path) -> None:
    evidence = tmp_path / "evidence"
    write_evidence(evidence)
    coverage, sbom = write_reports(tmp_path / "reports", branch_rate="0.97")

    status = main(accept_arguments(tmp_path, evidence, coverage, sbom))

    written = json.loads((tmp_path / "acceptance.json").read_text(encoding="utf-8"))

    assert status == 1
    assert any("branch-rate" in failure for failure in written["failures"])


def test_accept_rejects_a_report_without_branch_measurement(tmp_path: Path) -> None:
    evidence = tmp_path / "evidence"
    write_evidence(evidence)
    coverage, sbom = write_reports(tmp_path / "reports", branch_rate=None)

    status = main(accept_arguments(tmp_path, evidence, coverage, sbom))

    written = json.loads((tmp_path / "acceptance.json").read_text(encoding="utf-8"))

    assert status == 1
    assert any("no branch-rate attribute" in failure for failure in written["failures"])


def test_accept_records_malformed_partial_branch_counters_as_rejection(tmp_path: Path) -> None:
    evidence = tmp_path / "evidence"
    write_evidence(evidence)
    coverage, sbom = write_reports(tmp_path / "reports")
    content = coverage.read_text(encoding="utf-8")
    content = content.replace('branches-valid="10000"', 'branches-valid="nope"')
    content = content.replace(' branches-covered="10000"', "")
    coverage.write_text(content, encoding="utf-8")

    status = main(accept_arguments(tmp_path, evidence, coverage, sbom))
    written = json.loads((tmp_path / "acceptance.json").read_text(encoding="utf-8"))
    assert status == 1
    assert written["accepted"] is False
    assert any(
        "requires both branches-valid and branches-covered" in f for f in written["failures"]
    )


def test_accept_rejects_a_failing_required_job(tmp_path: Path) -> None:
    evidence = tmp_path / "evidence"
    write_evidence(evidence)
    write_record(
        evidence,
        build_record(
            job="smoke-test",
            check_class=CheckClass.BLOCKING.value,
            status=Status.FAILURE.value,
            commit=COMMIT,
            workflow_run_id="1-1",
            exit_code=1,
        ),
    )
    coverage, sbom = write_reports(tmp_path / "reports")

    status = main(accept_arguments(tmp_path, evidence, coverage, sbom))

    written = json.loads((tmp_path / "acceptance.json").read_text(encoding="utf-8"))

    assert status == 1
    assert "required job 'smoke-test' finished as failure" in written["failures"]


def test_accept_rejects_unreadable_evidence(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    evidence = tmp_path / "evidence"
    evidence.mkdir()
    (evidence / "broken.json").write_text("{", encoding="utf-8")
    coverage, sbom = write_reports(tmp_path / "reports")

    status = main(accept_arguments(tmp_path, evidence, coverage, sbom))

    assert status == 1
    assert "CI evidence error" in capsys.readouterr().err


def test_accept_rejects_a_job_record_filed_under_the_wrong_name(tmp_path: Path) -> None:
    evidence = tmp_path / "evidence"
    write_evidence(evidence)
    payload = json.loads((evidence / "smoke-test.json").read_text(encoding="utf-8"))
    payload["job"] = "quality-gate"
    (evidence / "smoke-test.json").write_text(json.dumps(payload), encoding="utf-8")
    coverage, sbom = write_reports(tmp_path / "reports")

    status = main(accept_arguments(tmp_path, evidence, coverage, sbom))

    assert status == 1


def test_audit_passes_for_the_repository_workflow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_repository_workflow(tmp_path)

    assert main(["audit", "--root", str(tmp_path)]) == 0
    assert "Workflow audit PASSED" in capsys.readouterr().out


def test_module_main_block_exits_with_the_audit_status(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_repository_workflow(tmp_path)
    monkeypatch.setattr(sys, "argv", ["cli", "audit", "--root", str(tmp_path)])

    with pytest.warns(RuntimeWarning), pytest.raises(SystemExit) as exit_info:
        runpy.run_module("waxprep.ci.cli", run_name="__main__")

    assert exit_info.value.code == 0


def test_audit_reports_findings_and_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "quality-gate.yml").write_text("name: CI\n", encoding="utf-8")

    status = main(["audit", "--root", str(tmp_path)])

    assert status == 1
    output = capsys.readouterr()
    assert "workflow-invalid" in output.out
    assert "Workflow audit FAILED" in output.err


def test_render_markdown_handles_an_empty_decision() -> None:
    decision = AcceptanceDecision(
        accepted=True,
        commit=COMMIT,
        failures=(),
        warnings=(),
        observed=(),
    )

    markdown = render_markdown(decision)

    assert "ACCEPTED" in markdown
    assert "(no evidence recorded)" in markdown
    assert "(none recorded)" in markdown
    assert decision_to_dict(decision)["observed"] == []
    assert decision_to_dict(decision)["advisory"] == []
    assert "(not supplied)" in markdown


def test_render_markdown_lists_failures_and_warnings() -> None:
    decision = evaluate_acceptance([], COMMIT)

    markdown = render_markdown(decision)
    payload = decision_to_dict(decision)

    assert "REJECTED" in markdown
    assert "produced no evidence" in markdown
    assert payload["accepted"] is False
    assert payload["failures"]
    assert payload["advisory"] == [
        {"job": "pyright", "state": "missing"},
        {"job": "vulture", "state": "missing"},
    ]


def test_render_markdown_separates_advisory_execution_states() -> None:
    records = [
        build_record(
            job=job,
            check_class=CheckClass.ADVISORY.value,
            status=Status.FAILURE.value,
            commit=COMMIT,
            workflow_run_id="1-1",
            exit_code=1,
            phase=ExecutionPhase.SETUP.value,
        )
        for job in ADVISORY_JOBS
    ]

    markdown = render_markdown(evaluate_acceptance(records, COMMIT))

    assert "### Advisory checks (non-blocking)" in markdown
    assert "| pyright | infrastructure-failure |" in markdown
    assert "| vulture | infrastructure-failure |" in markdown

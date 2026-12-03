"""Adversarial tests for per-run, commit-bound exploration evidence."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from scripts.exploration_ci import SUPPORTED_PAIRS, select_pairs
from waxprep.ci.evidence import EvidenceError, validate_exploration_envelope

pytestmark = pytest.mark.regression
COMMIT = "a" * 40
BASE = "b" * 40
RUN_ID = "123456-2"


def _catalog() -> dict[str, Any]:
    return {
        "engines": [
            {"name": "mutmut", "type": "mutation-testing", "version": "3.10.0"},
            {"name": "atheris-libfuzzer", "type": "coverage-guided-fuzzing", "version": "3.1.0"},
        ],
        "targets": [
            {
                "name": "core-pure",
                "description": "Focused mutation target.",
                "capability_tags": ["mutation-testing"],
                "options": {
                    "mutation_target": "src/waxprep/core/pure.py",
                    "tests": ["tests/unit/test_core_pure.py"],
                },
            },
            {
                "name": "cron-parser",
                "description": "Bounded cron parser fuzz target.",
                "capability_tags": ["coverage-guided-fuzzing"],
                "options": {"atheris_target": "cron-parser"},
            },
            {
                "name": "contract-validation",
                "description": "Bounded contract validation fuzz target.",
                "capability_tags": ["coverage-guided-fuzzing"],
                "options": {"atheris_target": "contract-validation"},
            },
        ],
    }


def _native(
    engine: str,
    target: str,
    *,
    budget_seconds: int,
    finding: bool = False,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if engine == "mutmut":
        outcomes = {
            "killed": 1,
            "survived": 1 if finding else 0,
            "timeout": 0,
            "invalid": 0,
            "undetermined": 0,
        }
        mutants = [{"id": "mutant-killed", "exit_code": 1, "outcome": "killed"}]
        if finding:
            mutants.append({"id": "mutant-survived", "exit_code": 0, "outcome": "survived"})
        payload = {
            "schema_version": 1,
            "run_id": "waxprep-mutmut-test-run",
            "source": {"commit": COMMIT, "target": "src/waxprep/core/pure.py"},
            "tool": {"name": "mutmut", "version": "3.10.0"},
            "limits": {"timeout_seconds": 180, "max_children": 2},
            "outcomes": outcomes,
            "mutants": mutants,
            "campaign_status": "complete",
            "campaign_timed_out": False,
        }
        return payload, outcomes
    run_id = "waxprep-atheris-test-run"
    findings: list[dict[str, Any]] = []
    if finding:
        artifact = b"reproducible crash input"
        findings.append({
            "name": "crash-test",
            "kind": "crash",
            "size_bytes": len(artifact),
            "sha256": hashlib.sha256(artifact).hexdigest(),
            "artifact_bytes": artifact,
        })
    payload = {
        "schema_version": 1,
        "run_id": run_id,
        "source": {"commit": COMMIT, "target": target},
        "engine": {"name": "Atheris/libFuzzer", "version": "3.1.0"},
        "limits": {"campaign_seconds": budget_seconds},
        "campaign_status": "findings" if finding else "completed_no_findings",
        "timed_out": False,
        "coverage_progress": {
            "total_runs_reported": 1234,
            "max_edge_coverage_events": 42,
            "max_feature_count": 99,
        },
        "findings": [{k: v for k, v in row.items() if k != "artifact_bytes"} for row in findings],
        "corpus": [],
    }
    summary = {
        "runs": 1234,
        "max_edge_coverage_events": 42,
        "max_feature_count": 99,
        "finding_count": len(findings),
    }
    if findings:
        payload["_test_artifact"] = findings[0]["artifact_bytes"].decode()
    return payload, summary


def _build_envelope(
    root: Path,
    *,
    lane: str = "repository-wide",
    finding_pair: tuple[str, str] | None = None,
) -> Path:
    root.mkdir(parents=True)
    impact = None
    if lane == "changed-code":
        impact = {
            "base_commit": BASE,
            "head_commit": COMMIT,
            "analysis_complete": True,
            "changed_line_coverage_is_sufficient": False,
            "unclassified_paths": [],
            "changed_python_modules": ["waxprep.scheduling.recurrence"],
            "affected_python_modules": ["waxprep.scheduling.recurrence"],
        }
    expected = (
        set(SUPPORTED_PAIRS)
        if lane == "repository-wide"
        else {("mutmut", "core-pure"), ("atheris-libfuzzer", "cron-parser")}
    )
    budgets = {"mutmut": 180, "atheris-libfuzzer": 30 if lane == "repository-wide" else 15}
    decisions = [
        {
            "engine": engine,
            "target": target,
            "selected": (engine, target) in expected,
            "reason": "selected by reviewed test lane"
            if (engine, target) in expected
            else "not selected by reviewed lane policy",
            "budget_seconds": budgets[engine],
        }
        for engine, target in SUPPORTED_PAIRS
    ]
    runs: list[dict[str, Any]] = []
    artifacts: list[dict[str, Any]] = []
    for index, (engine, target) in enumerate(sorted(expected)):
        finding = finding_pair == (engine, target)
        native, summary = _native(
            engine,
            target,
            budget_seconds=budgets[engine],
            finding=finding,
        )
        status = "findings" if finding else "completed"
        now = datetime.now(UTC).isoformat()
        native_value = {k: v for k, v in native.items() if k != "_test_artifact"}
        engine_version = "3.10.0" if engine == "mutmut" else "3.1.0"
        process_code = 1 if (finding and engine == "atheris-libfuzzer") else 0
        engine_error = "reproducible finding requires review" if finding else None
        common_result = {
            "schema_version": 1,
            "run_id": f"exploration-test-{index:03d}",
            "engine": {
                "name": engine,
                "engine_type": "mutation-testing"
                if engine == "mutmut"
                else "coverage-guided-fuzzing",
                "version": engine_version,
            },
            "target": target,
            "source_commit": COMMIT,
            "status": status,
            "started_at": now,
            "finished_at": now,
            "duration_seconds": 0.0,
            "budget_seconds": budgets[engine],
            "process_exit_code": process_code,
            "summary": summary,
            "report_path": "native.json",
            "error": engine_error,
            "engine_evidence": {"report": native_value, "runner_output": ""},
        }
        orchestration = {
            "schema_version": 1,
            "run_id": f"waxprep-exploration-{COMMIT[:12]}-{index:012d}",
            "source_commit": COMMIT,
            "started_at": now,
            "finished_at": now,
            "status": status,
            "targets": [target],
            "engines": [engine],
            "plan": [{"engine": engine, "target": target, "supported": True, "reasons": []}],
            "results": [common_result],
        }
        run_dir = root / "runs" / f"{index:02d}-{engine}-{target}"
        run_dir.mkdir(parents=True)
        orchestration_path = run_dir / "orchestration.json"
        orchestration_path.write_text(json.dumps(orchestration, sort_keys=True), encoding="utf-8")
        native_path = run_dir / "native.json"
        native_path.write_text(json.dumps(native_value, sort_keys=True), encoding="utf-8")
        for artifact_path in (orchestration_path, native_path):
            data = artifact_path.read_bytes()
            artifacts.append({
                "path": artifact_path.relative_to(root).as_posix(),
                "size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            })
        if engine == "atheris-libfuzzer" and finding:
            native_run_id = str(native_value["run_id"])
            finding_path = run_dir / native_run_id / "artifacts" / "crash-test"
            finding_path.parent.mkdir(parents=True)
            finding_path.write_text(native["_test_artifact"], encoding="utf-8")
            data = finding_path.read_bytes()
            artifacts.append({
                "path": finding_path.relative_to(root).as_posix(),
                "size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            })
        runs.append({
            "engine": engine,
            "target": target,
            "budget_seconds": budgets[engine],
            "seed": int(COMMIT[:8], 16),
            "reason": "selected by reviewed test lane",
            "orchestration": orchestration,
            "orchestration_artifact": orchestration_path.relative_to(root).as_posix(),
            "native_artifact": native_path.relative_to(root).as_posix(),
        })
    catalog = _catalog()
    envelope = {
        "schema_version": 1,
        "policy_version": 1,
        "lane": lane,
        "event_name": "pull_request",
        "workflow_run_id": RUN_ID,
        "commit": COMMIT,
        "base_commit": BASE if lane == "changed-code" else BASE,
        "started_at": datetime.now(UTC).isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "duration_seconds": 0.0,
        "inventory": {"tracked_files": 319, "sha256": "c" * 64},
        "target_inventory": catalog,
        "target_inventory_sha256": hashlib.sha256(
            json.dumps(catalog, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        "runtime": {
            "python": "3.14.3",
            "operating_system": "linux",
            "machine": "x86_64",
            "distributions": {"atheris": "3.1.0", "mutmut": "3.10.0"},
        },
        "impact": impact,
        "target_decisions": decisions,
        "runs": runs,
        "artifacts": sorted(artifacts, key=lambda item: item["path"]),
        "limitations": ["bounded test campaign; not exhaustive"],
    }
    envelope_path = root / "envelope.json"
    envelope_path.write_text(json.dumps(envelope, sort_keys=True), encoding="utf-8")
    return envelope_path


def _validate(path: Path, *, lane: str = "repository-wide") -> dict[str, Any]:
    return validate_exploration_envelope(
        path,
        expected_commit=COMMIT,
        expected_workflow_run_id=RUN_ID,
        expected_lane=lane,
        expected_base_commit=BASE,
    )


def test_lane_selector_explicitly_accounts_for_each_registered_pair() -> None:
    changed = SimpleNamespace(
        changed_python_modules=("waxprep.scheduling.recurrence",),
        affected_python_modules=("waxprep.scheduling.recurrence",),
    )
    decisions = select_pairs("changed-code", changed)  # type: ignore[arg-type]
    assert len(decisions) == len(SUPPORTED_PAIRS)
    assert {(item["engine"], item["target"]) for item in decisions if item["selected"]} == {
        ("mutmut", "core-pure"),
        ("atheris-libfuzzer", "cron-parser"),
    }
    assert all(item["reason"] for item in decisions)
    assert len(select_pairs("repository-wide", None)) == len(SUPPORTED_PAIRS)


@pytest.mark.parametrize("lane", ["changed-code", "repository-wide"])
def test_complete_exploration_bundle_passes_independent_validation(
    tmp_path: Path, lane: str
) -> None:
    envelope = _build_envelope(tmp_path / lane, lane=lane)
    result = _validate(envelope, lane=lane)
    assert result["lane"] == lane
    assert len(result["selected_targets"]) == (2 if lane == "changed-code" else 3)
    assert result["artifact_count"] >= 4


def test_mutation_survivor_is_valid_evidence_but_is_reported_as_finding(tmp_path: Path) -> None:
    envelope = _build_envelope(
        tmp_path / "finding", lane="repository-wide", finding_pair=("mutmut", "core-pure")
    )
    result = _validate(envelope)
    survivor = next(item for item in result["selected_targets"] if item["engine"] == "mutmut")
    assert survivor["status"] == "findings"
    assert survivor["summary"]["survived"] == 1


def test_fuzz_crash_is_preserved_and_verified_as_a_finding(tmp_path: Path) -> None:
    envelope = _build_envelope(
        tmp_path / "fuzz-finding",
        lane="repository-wide",
        finding_pair=("atheris-libfuzzer", "cron-parser"),
    )
    result = _validate(envelope)
    fuzz = next(
        item
        for item in result["selected_targets"]
        if item["engine"] == "atheris-libfuzzer" and item["target"] == "cron-parser"
    )
    assert fuzz["status"] == "findings"
    assert result["artifact_count"] == 7


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (lambda payload: payload.update(commit="d" * 40), "another commit"),
        (lambda payload: payload.update(workflow_run_id="123456-1"), "another workflow run"),
        (lambda payload: payload.update(policy_version=99), "policy version"),
        (lambda payload: payload.update(target_decisions=[]), "pair decisions"),
        (
            lambda payload: payload.update(inventory={"tracked_files": 0, "sha256": "c" * 64}),
            "inventory",
        ),
    ],
)
def test_rejects_stale_or_malformed_envelope(tmp_path: Path, mutation: Any, message: str) -> None:
    envelope_path = _build_envelope(tmp_path / "bad")
    payload = json.loads(envelope_path.read_text(encoding="utf-8"))
    mutation(payload)
    envelope_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(EvidenceError, match=message):
        _validate(envelope_path)


def test_rejects_artifact_path_traversal_before_reading(tmp_path: Path) -> None:
    envelope_path = _build_envelope(tmp_path / "traversal")
    payload = json.loads(envelope_path.read_text(encoding="utf-8"))
    payload["artifacts"][0]["path"] = "../escape.json"
    envelope_path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(EvidenceError, match="escapes its root"):
        _validate(envelope_path)


def test_rejects_tampered_native_report_even_when_manifest_is_updated(tmp_path: Path) -> None:
    envelope_path = _build_envelope(tmp_path / "tamper")
    envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
    native_ref = envelope["runs"][0]["native_artifact"]
    native_path = envelope_path.parent / native_ref
    native = json.loads(native_path.read_text(encoding="utf-8"))
    native["source"]["commit"] = "d" * 40
    encoded = json.dumps(native, sort_keys=True).encode()
    native_path.write_bytes(encoded)
    run = envelope["runs"][0]
    orchestration_ref = run["orchestration_artifact"]
    orchestration_path = envelope_path.parent / orchestration_ref
    orchestration = json.loads(orchestration_path.read_text(encoding="utf-8"))
    orchestration["results"][0]["engine_evidence"]["report"] = native
    orchestration_encoded = json.dumps(orchestration, sort_keys=True).encode()
    orchestration_path.write_bytes(orchestration_encoded)
    for entry in envelope["artifacts"]:
        if entry["path"] == native_ref:
            entry["sha256"] = hashlib.sha256(encoded).hexdigest()
            entry["size_bytes"] = len(encoded)
        if entry["path"] == orchestration_ref:
            entry["sha256"] = hashlib.sha256(orchestration_encoded).hexdigest()
            entry["size_bytes"] = len(orchestration_encoded)
    run["orchestration"] = orchestration
    envelope_path.write_text(json.dumps(envelope), encoding="utf-8")
    with pytest.raises(EvidenceError, match="bound to another target or commit"):
        _validate(envelope_path)


def test_rejects_a_symlink_artifact(tmp_path: Path) -> None:
    envelope_path = _build_envelope(tmp_path / "symlink")
    envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
    entry = envelope["artifacts"][0]
    actual = envelope_path.parent / entry["path"]
    replacement = actual.with_suffix(".real")
    actual.rename(replacement)
    actual.symlink_to(replacement.name)
    with pytest.raises(EvidenceError, match="symlink"):
        _validate(envelope_path)


def test_rejects_report_for_unselected_or_duplicate_engine_target(tmp_path: Path) -> None:
    envelope_path = _build_envelope(tmp_path / "duplicate")
    envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
    envelope["runs"].append(envelope["runs"][0])
    envelope_path.write_text(json.dumps(envelope), encoding="utf-8")
    with pytest.raises(EvidenceError, match="omits a required selected|duplicate"):
        _validate(envelope_path)

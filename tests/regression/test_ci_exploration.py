"""Adversarial tests for per-run, commit-bound exploration evidence."""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from scripts.exploration_ci import SUPPORTED_PAIRS, _copy_campaign_files, select_pairs
from waxprep.ci.evidence import EvidenceError, validate_exploration_envelope
from waxprep.ci.exploration_policy import (
    BUDGETS,
    ENGINE_DISTRIBUTIONS,
    ENGINE_TYPES,
    ENGINE_VERSIONS,
    TARGET_CONTRACTS,
    expected_pairs,
)
from waxprep.ci.exploration_policy import (
    SUPPORTED_PAIRS as POLICY_PAIRS,
)
from waxprep.ci.inventory import commit_tree_identity, current_commit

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
                "description": "Focused mutation pilot for the pure core utilities module.",
                "capability_tags": ["mutation-testing"],
                "options": {
                    "mutation_target": "src/waxprep/core/pure.py",
                    "tests": ["tests/unit/test_core_pure.py"],
                },
            },
            {
                "name": "cron-parser",
                "description": "Bounded Atheris exploration of the cron expression parser.",
                "capability_tags": ["coverage-guided-fuzzing"],
                "options": {"atheris_target": "cron-parser"},
            },
            {
                "name": "contract-validation",
                "description": "Bounded Atheris exploration of OperationResult JSON validation.",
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
    run_id = f"waxprep-atheris-test-{target}"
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
    corpus_bytes = b"seed corpus entry"
    corpus = [
        {
            "name": "seed-test",
            "size_bytes": len(corpus_bytes),
            "sha256": hashlib.sha256(corpus_bytes).hexdigest(),
        }
    ]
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
        "corpus": corpus,
    }
    summary = {
        "runs": 1234,
        "max_edge_coverage_events": 42,
        "max_feature_count": 99,
        "finding_count": len(findings),
    }
    payload["_test_corpus_artifact"] = corpus_bytes.decode()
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
        native_value = {
            k: v for k, v in native.items() if k not in {"_test_artifact", "_test_corpus_artifact"}
        }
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
        if engine == "atheris-libfuzzer":
            native_run_id = str(native_value["run_id"])
            corpus_path = run_dir / native_run_id / "corpus" / "seed-test"
            corpus_path.parent.mkdir(parents=True)
            corpus_path.write_text(native["_test_corpus_artifact"], encoding="utf-8")
            data = corpus_path.read_bytes()
            artifacts.append({
                "path": corpus_path.relative_to(root).as_posix(),
                "size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            })
            if finding:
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
        "schema_version": 2,
        "policy_version": 1,
        "lane": lane,
        "event_name": "pull_request",
        "workflow_run_id": RUN_ID,
        "commit": COMMIT,
        "base_commit": BASE if lane == "changed-code" else BASE,
        "started_at": datetime.now(UTC).isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "duration_seconds": 0.0,
        "inventory": {"tracked_files": 319, "tree_sha": "c" * 40},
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


def _validate(
    path: Path,
    *,
    lane: str = "repository-wide",
    repository_root: Path | None = None,
) -> dict[str, Any]:
    return validate_exploration_envelope(
        path,
        expected_commit=COMMIT,
        expected_workflow_run_id=RUN_ID,
        expected_lane=lane,
        expected_base_commit=BASE,
        repository_root=repository_root,
    )


def test_versioned_policy_is_the_single_source_for_the_runner_catalog() -> None:
    from pathlib import Path

    from scripts.exploration_ci import make_builtin_registry

    registry = make_builtin_registry(Path.cwd())
    assert {
        (engine.spec.name, engine.spec.version, engine.spec.engine_type)
        for engine in registry.engines
    } == {(name, ENGINE_VERSIONS[name], ENGINE_TYPES[name]) for name in ENGINE_VERSIONS}
    assert {
        target.name: {
            "description": target.description,
            "capability_tag": next(iter(target.capability_tags)),
            "options": dict(target.options),
        }
        for target in registry.targets
    } == {
        name: {
            "description": contract.description,
            "capability_tag": contract.capability_tag,
            "options": dict(contract.options),
        }
        for name, contract in TARGET_CONTRACTS.items()
    }
    assert set(POLICY_PAIRS) == set(SUPPORTED_PAIRS)
    assert BUDGETS["changed-code"]["atheris-libfuzzer"] == 15
    assert ENGINE_DISTRIBUTIONS == {"mutmut": "mutmut", "atheris-libfuzzer": "atheris"}


def test_shared_policy_selects_expected_pairs_for_each_lane() -> None:
    assert expected_pairs("repository-wide") == set(SUPPORTED_PAIRS)
    assert expected_pairs("changed-code") == {("mutmut", "core-pure")}
    assert expected_pairs(
        "changed-code", {"waxprep.scheduling.recurrence", "waxprep.contracts.validation"}
    ) == {
        ("mutmut", "core-pure"),
        ("atheris-libfuzzer", "cron-parser"),
        ("atheris-libfuzzer", "contract-validation"),
    }
    with pytest.raises(ValueError, match="unknown exploration lane"):
        expected_pairs("future-lane")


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


def _git(root: Path, *arguments: str) -> None:
    subprocess.run(
        ["git", "-C", str(root), *arguments],
        check=True,
        capture_output=True,
    )


def _make_source_repo(root: Path) -> Path:
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "ci@example.invalid")
    _git(root, "config", "user.name", "CI test")
    (root / "source.txt").write_text("committed content\\n", encoding="utf-8")
    _git(root, "add", "source.txt")
    _git(root, "commit", "-q", "-m", "source")
    return root


def test_source_inventory_validates_same_commit_in_independent_checkout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source_repo(tmp_path / "source")
    commit = current_commit(source)
    monkeypatch.setitem(globals(), "COMMIT", commit)
    bundle = _build_envelope(tmp_path / "bundle")
    inventory = json.loads(bundle.read_text(encoding="utf-8"))["inventory"]
    count, tree_sha = commit_tree_identity(source, commit)
    inventory.update(tracked_files=count, tree_sha=tree_sha)
    envelope = json.loads(bundle.read_text(encoding="utf-8"))
    envelope["inventory"] = inventory
    bundle.write_text(json.dumps(envelope), encoding="utf-8")

    clone = tmp_path / "clone"
    subprocess.run(
        ["git", "clone", "--quiet", "--no-hardlinks", str(source), str(clone)],
        check=True,
        capture_output=True,
    )

    assert _validate(bundle, repository_root=clone)["inventory"] == inventory


def test_source_inventory_rejects_tree_mismatch_for_the_same_commit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source_repo(tmp_path / "source")
    commit = current_commit(source)
    monkeypatch.setitem(globals(), "COMMIT", commit)
    bundle = _build_envelope(tmp_path / "bundle")
    envelope = json.loads(bundle.read_text(encoding="utf-8"))
    count, tree_sha = commit_tree_identity(source, commit)
    envelope["inventory"] = {"tracked_files": count, "tree_sha": tree_sha}
    bundle.write_text(json.dumps(envelope), encoding="utf-8")

    (source / "extra.txt").write_text("an uncommitted addition\\n", encoding="utf-8")
    _git(source, "add", "extra.txt")
    _git(source, "commit", "-q", "-m", "add tracked file")
    with pytest.raises(EvidenceError, match="different commit"):
        _validate(bundle, repository_root=source)


def test_source_inventory_rejects_wrong_tree_sha_even_with_correct_head(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source_repo(tmp_path / "source")
    commit = current_commit(source)
    monkeypatch.setitem(globals(), "COMMIT", commit)
    bundle = _build_envelope(tmp_path / "bundle")
    envelope = json.loads(bundle.read_text(encoding="utf-8"))
    count, tree_sha = commit_tree_identity(source, commit)
    envelope["inventory"] = {"tracked_files": count, "tree_sha": tree_sha}
    bundle.write_text(json.dumps(envelope), encoding="utf-8")

    envelope["inventory"]["tree_sha"] = "0" * 40
    bundle.write_text(json.dumps(envelope), encoding="utf-8")
    with pytest.raises(EvidenceError, match="does not match the assessed commit tree"):
        _validate(bundle, repository_root=source)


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
    assert result["artifact_count"] == 9


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (lambda payload: payload.update(commit="d" * 40), "another commit"),
        (lambda payload: payload.update(workflow_run_id="123456-1"), "another workflow run"),
        (lambda payload: payload.update(policy_version=99), "policy version"),
        (lambda payload: payload.update(target_decisions=[]), "pair decisions"),
        (
            lambda payload: payload.update(inventory={"tracked_files": 0, "tree_sha": "c" * 40}),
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


def test_recursive_campaign_copy_preserves_corpus_once_with_integrity_metadata(
    tmp_path: Path,
) -> None:
    source = tmp_path / "campaign"
    corpus = source / "native-run" / "corpus" / "input-0001"
    corpus.parent.mkdir(parents=True)
    corpus.write_bytes(b"seed-corpus-entry")
    destination = tmp_path / "bundle" / "run"
    destination.mkdir(parents=True)

    records = _copy_campaign_files(source, destination, artifact_root=tmp_path / "bundle")

    matching = [item for item in records if item["path"].endswith("/corpus/input-0001")]
    assert len(matching) == 1
    assert matching[0]["size_bytes"] == len(b"seed-corpus-entry")
    assert matching[0]["sha256"] == hashlib.sha256(b"seed-corpus-entry").hexdigest()
    assert (destination / "native-run/corpus/input-0001").read_bytes() == b"seed-corpus-entry"


def _tamper_result(
    envelope: dict[str, Any],
    *,
    engine: str,
    target: str,
    change: str,
) -> None:
    run = next(
        item for item in envelope["runs"] if item["engine"] == engine and item["target"] == target
    )
    orchestration = run["orchestration"]
    result = orchestration["results"][0]
    native = result["engine_evidence"]["report"]
    if change == "plan-engine":
        orchestration["plan"][0]["engine"] = "unknown-engine"
    elif change == "plan-unsupported":
        orchestration["plan"][0]["supported"] = False
    elif change == "status-mismatch":
        orchestration["status"] = "failed"
    elif change == "result-schema":
        result["schema_version"] = 2
    elif change == "result-engine":
        result["engine"]["version"] = "0.0.0"
    elif change == "result-commit":
        result["source_commit"] = "d" * 40
    elif change == "success-exit":
        result["process_exit_code"] = 1
    elif change == "missing-summary":
        result.pop("summary")
    elif change == "missing-native":
        result.pop("engine_evidence")
    elif change == "mutmut-version":
        native["tool"]["version"] = "0.0.0"
    elif change == "mutmut-incomplete":
        native["campaign_status"] = "interrupted"
    elif change == "mutmut-source":
        native["source"]["commit"] = "d" * 40
    elif change == "mutmut-denominator":
        native["outcomes"]["killed"] += 1
    elif change == "mutmut-outcome":
        native["mutants"][0]["outcome"] = "survived"
    elif change == "mutmut-survivor-status":
        native["outcomes"]["survived"] = 1
        native["mutants"].append({"id": "mutant-survived", "exit_code": 0, "outcome": "survived"})
    elif change == "mutmut-budget":
        native["limits"]["timeout_seconds"] = 30
    elif change == "atheris-version":
        native["engine"]["version"] = "0.0.0"
    elif change == "atheris-budget":
        native["limits"]["campaign_seconds"] = 1
    elif change == "atheris-runs":
        native["coverage_progress"]["total_runs_reported"] = 0
    elif change == "atheris-summary":
        result["summary"]["runs"] += 1
    elif change == "atheris-finding-kind":
        finding = {"name": "bad-input", "kind": "unknown", "size_bytes": 1, "sha256": "a" * 64}
        native["findings"] = [finding]
        native["campaign_status"] = "findings"
        result["status"] = orchestration["status"] = "findings"
        result["error"] = "reproducible finding requires review"
        result["process_exit_code"] = 1
        result["summary"]["finding_count"] = 1
    elif change == "atheris-finding-hash":
        native["findings"] = [
            {"name": "bad-input", "kind": "crash", "size_bytes": 1, "sha256": "not-a-hash"}
        ]
        native["campaign_status"] = "findings"
        result["status"] = orchestration["status"] = "findings"
        result["error"] = "reproducible finding requires review"
        result["process_exit_code"] = 1
        result["summary"]["finding_count"] = 1
    else:
        raise AssertionError(f"unhandled tamper case: {change}")


def test_native_engine_evidence_rejects_inconsistent_reports(
    tmp_path: Path,
) -> None:
    cases = [
        ("mutmut", "core-pure", "plan-engine", "plan does not match"),
        ("mutmut", "core-pure", "plan-unsupported", "plan does not match"),
        ("mutmut", "core-pure", "status-mismatch", "statuses conflict"),
        ("mutmut", "core-pure", "result-schema", "did not complete successfully"),
        ("mutmut", "core-pure", "result-engine", "identity/version"),
        ("mutmut", "core-pure", "result-commit", "another target or commit"),
        ("mutmut", "core-pure", "success-exit", "contradicts its successful status"),
        ("mutmut", "core-pure", "missing-summary", "common summary"),
        ("mutmut", "core-pure", "missing-native", "missing native engine evidence"),
        ("mutmut", "core-pure", "mutmut-version", "pinned engine version"),
        ("mutmut", "core-pure", "mutmut-incomplete", "not a completed campaign"),
        ("mutmut", "core-pure", "mutmut-source", "another commit or source target"),
        ("mutmut", "core-pure", "mutmut-denominator", "inconsistent mutant denominator"),
        ("mutmut", "core-pure", "mutmut-outcome", "contradicts its raw exit code"),
        ("mutmut", "core-pure", "mutmut-survivor-status", "contradicts its survivor count"),
        ("mutmut", "core-pure", "mutmut-budget", "configured mutation budget"),
        ("atheris-libfuzzer", "cron-parser", "atheris-version", "pinned engine version"),
        ("atheris-libfuzzer", "cron-parser", "atheris-budget", "configured fuzz budget"),
        ("atheris-libfuzzer", "cron-parser", "atheris-runs", "invalid Atheris execution count"),
        (
            "atheris-libfuzzer",
            "cron-parser",
            "atheris-summary",
            "summary contradicts native progress",
        ),
        ("atheris-libfuzzer", "cron-parser", "atheris-finding-kind", "unknown artifact kind"),
        ("atheris-libfuzzer", "cron-parser", "atheris-finding-hash", "invalid artifact hash"),
    ]
    for engine, target, change, expected_message in cases:
        envelope_path = _build_envelope(tmp_path / change / f"{engine}-{target}")
        envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
        _tamper_result(envelope, engine=engine, target=target, change=change)
        envelope_path.write_text(json.dumps(envelope), encoding="utf-8")
        with pytest.raises(EvidenceError, match=expected_message):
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

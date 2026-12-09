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

import waxprep.ci.evidence as evidence_module
from scripts.exploration_ci import SUPPORTED_PAIRS, _copy_campaign_files, select_pairs
from waxprep.ci.evidence import (
    EvidenceError,
    _unexamined_affected_modules,
    validate_exploration_envelope,
)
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
from waxprep.ci.inventory import InventoryError, commit_tree_identity, current_commit

pytestmark = pytest.mark.regression
COMMIT = "a" * 40
BASE = "b" * 40
RUN_ID = "123456-2"


def _catalog() -> dict[str, Any]:
    return {
        "engines": [
            {"name": name, "type": ENGINE_TYPES[name], "version": ENGINE_VERSIONS[name]}
            for name in ENGINE_TYPES
        ],
        "targets": [
            {
                "name": name,
                "description": contract.description,
                "capability_tags": [contract.capability_tag],
                "options": contract.options,
            }
            for name, contract in TARGET_CONTRACTS.items()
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
            "source": {
                "commit": COMMIT,
                "target": TARGET_CONTRACTS[target].options["mutation_target"],
                "tests": TARGET_CONTRACTS[target].options["tests"],
                "target_sha256": hashlib.sha256(b"fixture mutation source\n").hexdigest(),
                "checkout_clean_before_run": True,
            },
            "process_exit_code": 0,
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


def _refresh_artifact_manifest(
    envelope_path: Path,
    envelope: dict[str, Any],
    artifact_path: Path,
) -> None:
    relative = artifact_path.relative_to(envelope_path.parent).as_posix()
    data = artifact_path.read_bytes()
    entry = next(item for item in envelope["artifacts"] if item["path"] == relative)
    entry["size_bytes"] = len(data)
    entry["sha256"] = hashlib.sha256(data).hexdigest()
    envelope_path.write_text(json.dumps(envelope), encoding="utf-8")


def _sync_run_artifact_bytes(
    envelope_path: Path,
    envelope: dict[str, Any],
    run: dict[str, Any],
) -> None:
    orchestration_path = envelope_path.parent / run["orchestration_artifact"]
    orchestration_path.write_text(
        json.dumps(run["orchestration"], sort_keys=True), encoding="utf-8"
    )
    _refresh_artifact_manifest(envelope_path, envelope, orchestration_path)
    native_path = run.get("native_artifact")
    if native_path is not None:
        native = run["orchestration"]["results"][0]["engine_evidence"]["report"]
        artifact = envelope_path.parent / native_path
        artifact.write_text(json.dumps(native, sort_keys=True), encoding="utf-8")
        _refresh_artifact_manifest(envelope_path, envelope, artifact)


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


@pytest.mark.parametrize("value", [None, "short", "A" * 40])
def test_exploration_sha_rejects_invalid_identities(value: object) -> None:
    with pytest.raises(EvidenceError, match="invalid source commit SHA"):
        evidence_module._exploration_sha(value, "source")


@pytest.mark.parametrize(
    ("value", "message"),
    [
        (None, "invalid started timestamp"),
        ("not-a-date", "invalid started timestamp"),
        ("2026-12-03T09:00:00", "no timezone"),
    ],
)
def test_exploration_timestamp_rejects_invalid_values(value: object, message: str) -> None:
    with pytest.raises(EvidenceError, match=message):
        evidence_module._exploration_timestamp(value, "started")


@pytest.mark.parametrize("value", [True, False, "3", 1.5, -1])
def test_exploration_integer_rejects_invalid_values(value: object) -> None:
    with pytest.raises(EvidenceError, match="invalid counter"):
        evidence_module._exploration_int(value, "counter", minimum=0)


def test_exploration_digest_enforces_size_and_reports_missing_files(tmp_path: Path) -> None:
    large = tmp_path / "large.bin"
    large.write_bytes(b"123")
    with pytest.raises(EvidenceError, match="exceeds its size limit"):
        evidence_module._exploration_digest(large, max_bytes=2)
    with pytest.raises(EvidenceError, match="cannot read exploration artifact"):
        evidence_module._exploration_digest(tmp_path / "missing.bin", max_bytes=5)


@pytest.mark.parametrize(
    "reference",
    [None, "", "bad\\path", "/absolute", "../outside"],
)
def test_safe_artifact_path_rejects_unsafe_references(tmp_path: Path, reference: object) -> None:
    with pytest.raises(EvidenceError, match="safe relative path|escapes its root"):
        evidence_module._safe_artifact_path(tmp_path, reference)


def test_safe_artifact_path_rejects_resolved_escape(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    artifact = tmp_path / "file.txt"
    artifact.write_text("inside", encoding="utf-8")
    original_resolve = Path.resolve

    def escape(self: Path, *, strict: bool = False) -> Path:
        if self == artifact:
            raise ValueError("simulated escape")
        return original_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", escape)
    with pytest.raises(EvidenceError, match="outside its root"):
        evidence_module._safe_artifact_path(tmp_path, "file.txt")


def test_safe_artifact_path_rejects_non_files_and_symlink_escape(tmp_path: Path) -> None:
    directory = tmp_path / "directory"
    directory.mkdir()
    with pytest.raises(EvidenceError, match="not a regular file"):
        evidence_module._safe_artifact_path(tmp_path, "directory")
    outside = tmp_path.parent / f"{tmp_path.name}-outside.txt"
    outside.write_text("outside", encoding="utf-8")
    link = tmp_path / "link.txt"
    link.symlink_to(outside)
    with pytest.raises(EvidenceError, match="symlink"):
        evidence_module._safe_artifact_path(tmp_path, "link.txt")


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"not-json", "not valid UTF-8 JSON"),
        (bytes([255]), "not valid UTF-8 JSON"),
        (b"[]", "must be a JSON object"),
    ],
)
def test_load_exploration_json_rejects_invalid_payloads(
    tmp_path: Path, data: bytes, message: str
) -> None:
    path = tmp_path / "report.json"
    path.write_bytes(data)
    with pytest.raises(EvidenceError, match=message):
        evidence_module._load_exploration_json(path)


def test_load_exploration_json_reports_missing_file(tmp_path: Path) -> None:
    with pytest.raises(EvidenceError, match="cannot read exploration evidence"):
        evidence_module._load_exploration_json(tmp_path / "missing.json")


@pytest.mark.parametrize(
    ("lane", "impact", "message"),
    [
        ("repository-wide", {"analysis_complete": True}, "must not carry"),
        ("other", {}, "requires a changed-code"),
        ("changed-code", None, "requires a changed-code"),
        ("changed-code", {"analysis_complete": False}, "incomplete"),
        (
            "changed-code",
            {"analysis_complete": True, "changed_line_coverage_is_sufficient": True},
            "falsely treats",
        ),
        (
            "changed-code",
            {
                "analysis_complete": True,
                "changed_line_coverage_is_sufficient": False,
                "unclassified_paths": ["x"],
            },
            "unclassified paths",
        ),
        (
            "changed-code",
            {
                "analysis_complete": True,
                "changed_line_coverage_is_sufficient": False,
                "unclassified_paths": [],
                "changed_python_modules": "bad",
            },
            "invalid changed_python_modules",
        ),
    ],
)
def test_expected_pair_policy_rejects_invalid_impact(
    lane: str, impact: object, message: str
) -> None:
    with pytest.raises(EvidenceError, match=message):
        evidence_module._expected_exploration_pairs(lane, impact)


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
    assert expected_pairs("changed-code", {"waxprep.teacher.engine"}) == {
        ("mutmut", "core-pure"),
        ("mutmut", "teacher-engine"),
    }
    assert expected_pairs("changed-code", {"waxprep.teacher.turn"}) == {
        ("mutmut", "core-pure"),
        ("mutmut", "teacher-turn"),
    }
    assert expected_pairs("changed-code", {"waxprep.teacher.engine", "waxprep.teacher.turn"}) == {
        ("mutmut", "core-pure"),
        ("mutmut", "teacher-engine"),
        ("mutmut", "teacher-turn"),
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
    teacher_change = SimpleNamespace(
        changed_python_modules=("waxprep.teacher.engine",),
        affected_python_modules=(),
    )
    teacher_decisions = select_pairs("changed-code", teacher_change)  # type: ignore[arg-type]
    assert {(item["engine"], item["target"]) for item in teacher_decisions if item["selected"]} == {
        ("mutmut", "core-pure"),
        ("mutmut", "teacher-engine"),
    }
    assert any(
        item["target"] == "teacher-turn" and not item["selected"] for item in teacher_decisions
    )
    assert all(item["reason"] for item in decisions)
    assert len(select_pairs("repository-wide", None)) == len(SUPPORTED_PAIRS)


@pytest.mark.parametrize("lane", ["changed-code", "repository-wide"])
def test_complete_exploration_bundle_passes_independent_validation(
    tmp_path: Path, lane: str
) -> None:
    envelope = _build_envelope(tmp_path / lane, lane=lane)
    result = _validate(envelope, lane=lane)
    assert result["lane"] == lane
    assert len(result["selected_targets"]) == (
        2 if lane == "changed-code" else len(SUPPORTED_PAIRS)
    )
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
    for engine, target in SUPPORTED_PAIRS:
        if engine != "mutmut":
            continue
        mutation_source = root / TARGET_CONTRACTS[target].options["mutation_target"]
        mutation_source.parent.mkdir(parents=True, exist_ok=True)
        mutation_source.write_bytes(b"fixture mutation source\n")
    _git(root, "add", "source.txt", "src")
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


def test_source_inventory_rejects_inventory_read_failure(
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
    monkeypatch.setattr(
        evidence_module,
        "commit_tree_identity",
        lambda *_: (_ for _ in ()).throw(InventoryError("tree read failed")),
    )

    with pytest.raises(EvidenceError, match="cannot verify exploration source inventory"):
        _validate(bundle, repository_root=source)


def test_acceptance_derives_root_commit_base_when_parent_is_absent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _make_source_repo(tmp_path / "root-commit")
    commit = current_commit(source)
    monkeypatch.setitem(globals(), "COMMIT", commit)
    envelope_path = _build_envelope(tmp_path / "root-bundle")
    envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
    count, tree = commit_tree_identity(source, commit)
    envelope["base_commit"] = commit
    envelope["inventory"] = {"tracked_files": count, "tree_sha": tree}
    envelope_path.write_text(json.dumps(envelope), encoding="utf-8")

    result = validate_exploration_envelope(
        envelope_path,
        expected_commit=commit,
        expected_workflow_run_id=RUN_ID,
        expected_lane="repository-wide",
        expected_base_commit=commit,
        repository_root=source,
    )

    assert result["base_commit"] == commit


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
    assert result["artifact_count"] == 13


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
    if change == "orchestration-schema":
        orchestration["schema_version"] = 2
    elif change == "orchestration-commit":
        orchestration["source_commit"] = "d" * 40
    elif change == "orchestration-status":
        orchestration["status"] = "partial"
    elif change == "plan-rows":
        orchestration["plan"] = []
    elif change == "result-rows":
        orchestration["results"] = []
    elif change == "plan-engine":
        orchestration["plan"][0]["engine"] = "unknown-engine"
    elif change == "plan-unsupported":
        orchestration["plan"][0]["supported"] = False
    elif change == "status-mismatch":
        orchestration["status"] = "failed"
    elif change == "result-schema":
        result["schema_version"] = 2
    elif change == "result-status":
        result["status"] = orchestration["status"] = "partial"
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
    elif change == "error-missing":
        result["status"] = orchestration["status"] = "failed"
        result.pop("error")
    elif change == "start-time":
        result["started_at"] = "not-a-timestamp"
    elif change == "finish-order":
        result["finished_at"] = "2020-01-01T00:00:00+00:00"
    elif change == "duration-type":
        result["duration_seconds"] = True
    elif change == "duration-mismatch":
        result["duration_seconds"] = 100.0
    elif change == "mutmut-version":
        native["tool"]["version"] = "0.0.0"
    elif change == "mutmut-tool-shape":
        native["tool"] = None
    elif change == "mutmut-source-shape":
        native["source"] = None
    elif change == "mutmut-outcomes-shape":
        native["outcomes"] = []
    elif change == "mutmut-zero-denominator":
        native["mutants"] = []
        native["outcomes"] = {key: 0 for key in native["outcomes"]}
        result["summary"] = dict(native["outcomes"])
    elif change == "mutmut-missing-count":
        native["outcomes"].pop("killed")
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
    elif change == "mutmut-identity":
        native["mutants"][0]["id"] = ""
    elif change == "mutmut-exit-type":
        native["mutants"][0]["exit_code"] = True
    elif change == "mutmut-summary":
        result["summary"]["killed"] += 1
    elif change == "mutmut-invalid-status":
        native["campaign_timed_out"] = True
    elif change == "atheris-version":
        native["engine"]["version"] = "0.0.0"
    elif change == "atheris-source-shape":
        native["source"] = None
    elif change == "atheris-engine-shape":
        native["engine"] = None
    elif change == "atheris-limits-shape":
        native["limits"] = None
    elif change == "atheris-progress-shape":
        native["coverage_progress"] = None
    elif change == "atheris-finding-list-shape":
        native["findings"] = None
    elif change == "atheris-source":
        native["source"]["target"] = "another-target"
    elif change == "atheris-name":
        native["engine"]["name"] = "another-engine"
    elif change == "atheris-evidence":
        native.pop("findings")
    elif change == "atheris-findings-status":
        native["findings"] = [
            {"name": "bad-input", "kind": "crash", "size_bytes": 1, "sha256": "a" * 64}
        ]
        native["campaign_status"] = "findings"
        result["summary"]["finding_count"] = 1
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
    elif change == "atheris-malformed-finding":
        native["findings"] = [None]
        native["campaign_status"] = "findings"
        result["status"] = orchestration["status"] = "findings"
        result["error"] = "reproducible finding requires review"
        result["process_exit_code"] = 1
        result["summary"]["finding_count"] = 1
    elif change == "atheris-timeout":
        native["campaign_status"] = "timed_out"
        native["timed_out"] = True
    else:
        raise AssertionError(f"unhandled tamper case: {change}")


def test_native_engine_evidence_rejects_inconsistent_reports(
    tmp_path: Path,
) -> None:
    cases = [
        ("mutmut", "core-pure", "orchestration-schema", "version-1 orchestration report"),
        ("mutmut", "core-pure", "orchestration-commit", "another source commit"),
        ("mutmut", "core-pure", "orchestration-status", "unrecognized or unsupported status"),
        ("mutmut", "core-pure", "plan-rows", "exactly one explicit plan row"),
        ("mutmut", "core-pure", "result-rows", "exactly one result"),
        ("mutmut", "core-pure", "plan-engine", "plan does not match"),
        ("mutmut", "core-pure", "plan-unsupported", "plan does not match"),
        ("mutmut", "core-pure", "status-mismatch", "statuses conflict"),
        ("mutmut", "core-pure", "result-schema", "did not complete successfully"),
        ("mutmut", "core-pure", "result-status", "unrecognized or unsupported status"),
        ("mutmut", "core-pure", "result-engine", "identity/version"),
        ("mutmut", "core-pure", "result-commit", "another target or commit"),
        ("mutmut", "core-pure", "success-exit", "contradicts its successful status"),
        ("mutmut", "core-pure", "missing-summary", "common summary"),
        ("mutmut", "core-pure", "missing-native", "missing native engine evidence"),
        ("mutmut", "core-pure", "error-missing", "omits its reason"),
        ("mutmut", "core-pure", "start-time", "invalid engine start timestamp"),
        ("mutmut", "core-pure", "finish-order", "finishes before it starts"),
        ("mutmut", "core-pure", "duration-type", "invalid duration"),
        ("mutmut", "core-pure", "duration-mismatch", "contradicts its recorded timestamps"),
        ("mutmut", "core-pure", "mutmut-version", "pinned engine version"),
        ("mutmut", "core-pure", "mutmut-tool-shape", "pinned engine version"),
        ("mutmut", "core-pure", "mutmut-source-shape", "another commit or source target"),
        ("mutmut", "core-pure", "mutmut-outcomes-shape", "malformed outcome evidence"),
        (
            "mutmut",
            "core-pure",
            "mutmut-zero-denominator",
            "zero or inconsistent mutant denominator",
        ),
        ("mutmut", "core-pure", "mutmut-missing-count", "invalid mutmut killed count"),
        ("mutmut", "core-pure", "mutmut-incomplete", "not a completed campaign"),
        ("mutmut", "core-pure", "mutmut-source", "another commit or source target"),
        ("mutmut", "core-pure", "mutmut-denominator", "inconsistent mutant denominator"),
        ("mutmut", "core-pure", "mutmut-outcome", "contradicts its raw exit code"),
        ("mutmut", "core-pure", "mutmut-survivor-status", "contradicts its survivor count"),
        ("mutmut", "core-pure", "mutmut-budget", "configured mutation budget"),
        ("mutmut", "core-pure", "mutmut-identity", "invalid mutant identity"),
        ("mutmut", "core-pure", "mutmut-exit-type", "invalid mutant outcome"),
        ("mutmut", "core-pure", "mutmut-summary", "summary contradicts native outcome counts"),
        ("mutmut", "core-pure", "mutmut-invalid-status", "not a completed campaign"),
        ("atheris-libfuzzer", "cron-parser", "atheris-version", "pinned engine version"),
        ("atheris-libfuzzer", "cron-parser", "atheris-source-shape", "another target or commit"),
        ("atheris-libfuzzer", "cron-parser", "atheris-engine-shape", "pinned engine version"),
        ("atheris-libfuzzer", "cron-parser", "atheris-limits-shape", "configured fuzz budget"),
        (
            "atheris-libfuzzer",
            "cron-parser",
            "atheris-progress-shape",
            "missing progress or finding evidence",
        ),
        (
            "atheris-libfuzzer",
            "cron-parser",
            "atheris-finding-list-shape",
            "missing progress or finding evidence",
        ),
        ("atheris-libfuzzer", "cron-parser", "atheris-source", "another target or commit"),
        ("atheris-libfuzzer", "cron-parser", "atheris-name", "pinned engine version"),
        (
            "atheris-libfuzzer",
            "cron-parser",
            "atheris-evidence",
            "missing progress or finding evidence",
        ),
        (
            "atheris-libfuzzer",
            "cron-parser",
            "atheris-findings-status",
            "not consistently reported",
        ),
        (
            "atheris-libfuzzer",
            "cron-parser",
            "atheris-malformed-finding",
            "malformed finding record",
        ),
        ("atheris-libfuzzer", "cron-parser", "atheris-timeout", "incomplete, timed out"),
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


def test_mutmut_exit_codes_keep_distinct_timeout_invalid_and_undetermined_outcomes(
    tmp_path: Path,
) -> None:
    for index, (exit_code, outcome) in enumerate([
        (-24, "timeout"),
        (3, "invalid"),
        (99, "undetermined"),
        (None, "undetermined"),
    ]):
        path = _build_envelope(tmp_path / f"mutant-exit-{index}")
        envelope = json.loads(path.read_text(encoding="utf-8"))
        run = next(item for item in envelope["runs"] if item["engine"] == "mutmut")
        result = run["orchestration"]["results"][0]
        native = result["engine_evidence"]["report"]
        native["mutants"].append({
            "id": f"edge-{index}",
            "exit_code": exit_code,
            "outcome": outcome,
        })
        native["outcomes"][outcome] += 1
        result["summary"] = dict(native["outcomes"])

        with pytest.raises(EvidenceError, match="non-interpretable mutant outcomes"):
            evidence_module._validate_native_exploration_result(
                run, expected_commit=COMMIT, lane="repository-wide"
            )


@pytest.mark.parametrize("status", ["failed", "timed_out"])
def test_native_exploration_preserves_failed_and_timed_out_results(
    tmp_path: Path, status: str
) -> None:
    envelope_path = _build_envelope(tmp_path / status)
    envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
    run = next(item for item in envelope["runs"] if item["engine"] == "mutmut")
    result = run["orchestration"]["results"][0]
    result["status"] = run["orchestration"]["status"] = status
    result["error"] = "bounded runner did not complete"
    result["process_exit_code"] = 2

    validated = evidence_module._validate_native_exploration_result(
        run, expected_commit=COMMIT, lane="repository-wide"
    )

    assert validated["status"] == status
    assert validated["summary"] == result["summary"]


def test_native_exploration_rejects_failure_without_reason_and_bad_timing(
    tmp_path: Path,
) -> None:
    path = _build_envelope(tmp_path / "missing-reason")
    envelope = json.loads(path.read_text(encoding="utf-8"))
    run = next(item for item in envelope["runs"] if item["engine"] == "mutmut")
    result = run["orchestration"]["results"][0]
    result["status"] = run["orchestration"]["status"] = "failed"
    result["error"] = "  "
    with pytest.raises(EvidenceError, match="omits its reason"):
        evidence_module._validate_native_exploration_result(
            run, expected_commit=COMMIT, lane="repository-wide"
        )

    result["status"] = run["orchestration"]["status"] = "completed"
    result["error"] = None
    result["finished_at"] = "2026-12-02T00:00:00+00:00"
    with pytest.raises(EvidenceError, match="finishes before it starts"):
        evidence_module._validate_native_exploration_result(
            run, expected_commit=COMMIT, lane="repository-wide"
        )
    result["finished_at"] = result["started_at"]
    result["duration_seconds"] = True
    with pytest.raises(EvidenceError, match="invalid duration"):
        evidence_module._validate_native_exploration_result(
            run, expected_commit=COMMIT, lane="repository-wide"
        )
    result["duration_seconds"] = 2.0
    with pytest.raises(EvidenceError, match="contradicts its recorded timestamps"):
        evidence_module._validate_native_exploration_result(
            run, expected_commit=COMMIT, lane="repository-wide"
        )


def test_exploration_envelope_rejects_policy_and_matrix_mismatches(tmp_path: Path) -> None:
    def digest_catalog(envelope: dict[str, Any]) -> None:
        envelope["target_inventory_sha256"] = hashlib.sha256(
            json.dumps(envelope["target_inventory"], sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    cases = [
        (lambda payload: payload.update(policy_version=99), "policy version"),
        (lambda payload: payload.update(commit="d" * 40), "another commit"),
        (lambda payload: payload.update(workflow_run_id="123456-1"), "another workflow run"),
        (
            lambda payload: payload.update(inventory={"tracked_files": 0, "tree_sha": "c" * 40}),
            "invalid inventory tracked-file count",
        ),
        (lambda payload: payload.update(impact={}), "repository-wide campaign must not claim"),
        (
            lambda payload: payload.update(target_inventory={"engines": "bad", "targets": []}),
            "missing the registered target inventory",
        ),
        (
            lambda payload: payload.update(target_decisions=[None]),
            "missing registered pair decisions",
        ),
        (
            lambda payload: payload["target_decisions"][0].update(budget_seconds=1),
            "budget outside policy",
        ),
        (lambda payload: payload.update(runs=[]), "omits a required selected"),
        (lambda payload: payload["runs"].append(payload["runs"][0]), "omits a required selected"),
        (lambda payload: payload.update(artifacts=[None]), "entry is malformed"),
    ]
    for index, (mutate, message) in enumerate(cases):
        envelope_path = _build_envelope(tmp_path / f"matrix-{index}")
        payload = json.loads(envelope_path.read_text(encoding="utf-8"))
        mutate(payload)
        envelope_path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(EvidenceError, match=message):
            _validate(envelope_path)

    catalog_cases = [
        (
            lambda catalog: catalog["engines"].append({
                "name": "other",
                "type": "x",
                "version": "1",
            }),
            "registered engine identities",
        ),
        (lambda catalog: catalog["targets"].pop(), "reviewed target catalog"),
        (
            lambda catalog: catalog["targets"][0].update(options={"unexpected": True}),
            "reviewed contract",
        ),
    ]
    for index, (mutate, message) in enumerate(catalog_cases):
        envelope_path = _build_envelope(tmp_path / f"catalog-{index}")
        payload = json.loads(envelope_path.read_text(encoding="utf-8"))
        mutate(payload["target_inventory"])
        digest_catalog(payload)
        envelope_path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(EvidenceError, match=message):
            _validate(envelope_path)


def test_exploration_envelope_rejects_invalid_header_fields(tmp_path: Path) -> None:
    cases = [
        (lambda value: value.update(schema_version=99), "schema version"),
        (lambda value: value.update(lane="changed-code"), "another lane"),
        (lambda value: value.update(base_commit="bad"), "invalid base commit"),
        (lambda value: value.update(base_commit="c" * 40), "different base commit"),
        (lambda value: value.update(event_name="release"), "event identity"),
        (lambda value: value.update(started_at="not-a-time"), "invalid start timestamp"),
        (lambda value: value.update(finished_at="2026-12-03T01:00:00"), "no timezone"),
        (lambda value: value.update(duration_seconds=-1), "invalid elapsed duration"),
        (
            lambda value: value.update(inventory={"tracked_files": 1, "tree_sha": "bad"}),
            "invalid source inventory tree SHA",
        ),
        (
            lambda value: value.update(target_inventory_sha256="bad"),
            "invalid target inventory digest",
        ),
        (
            lambda value: value.update(target_inventory={}),
            "missing the registered target inventory",
        ),
        (lambda value: value.update(target_inventory_sha256="0" * 64), "digest does not match"),
        (lambda value: value.update(runtime={"python": "3.13.0"}), "unsupported runtime identity"),
        (
            lambda value: value.update(runtime={"python": "3.14.3", "distributions": {}}),
            "does not contain pinned",
        ),
    ]
    for index, (mutate, message) in enumerate(cases):
        envelope_path = _build_envelope(tmp_path / f"header-{index}")
        envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
        mutate(envelope)
        envelope_path.write_text(json.dumps(envelope), encoding="utf-8")
        with pytest.raises(EvidenceError, match=message):
            _validate(envelope_path)


def test_exploration_envelope_rejects_bad_json_symlink_and_oversize(tmp_path: Path) -> None:
    invalid = tmp_path / "invalid.json"
    invalid.write_bytes(b"not-json")
    with pytest.raises(EvidenceError, match="not valid UTF-8 JSON"):
        _validate(invalid)
    array = tmp_path / "array.json"
    array.write_text("[]", encoding="utf-8")
    with pytest.raises(EvidenceError, match="must be a JSON object"):
        _validate(array)
    oversized = tmp_path / "oversized.json"
    oversized.write_bytes(b" " * (16 * 1024 * 1024 + 1))
    with pytest.raises(EvidenceError, match="exceeds 16 MiB"):
        _validate(oversized)
    valid = _build_envelope(tmp_path / "valid")
    symlink = tmp_path / "symlink.json"
    symlink.symlink_to(valid)
    with pytest.raises(EvidenceError, match="must not be a symlink"):
        _validate(symlink)


def test_unexamined_module_calculation_uses_only_targets_that_ran() -> None:
    impact = {
        "affected_python_modules": [
            "waxprep.teacher.engine",
            "waxprep.teacher.turn",
            "waxprep.teacher.extra",
            "waxprep.core.pure",
        ]
    }
    assert _unexamined_affected_modules(
        impact,
        [
            {"target": "teacher-engine"},
            {"target": "core-pure"},
        ],
    ) == ["waxprep.teacher.extra", "waxprep.teacher.turn"]


def test_unexamined_module_calculation_handles_missing_and_malformed_input() -> None:
    assert _unexamined_affected_modules(None, []) == []
    assert _unexamined_affected_modules({"affected_python_modules": "invalid"}, []) == []
    assert _unexamined_affected_modules(
        {"affected_python_modules": ["waxprep.teacher.engine"]},
        [{}, {"target": None}, {"target": "unregistered"}],
    ) == ["waxprep.teacher.engine"]


def test_changed_code_report_accounts_for_unmapped_modules(tmp_path: Path) -> None:
    path = _build_envelope(tmp_path / "unmapped", lane="changed-code")
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["impact"]["affected_python_modules"].append("waxprep.unmapped.feature")
    path.write_text(json.dumps(payload), encoding="utf-8")

    assert _validate(path, lane="changed-code")["unexamined_modules"] == [
        "waxprep.unmapped.feature"
    ]


def test_remaining_native_rejection_branches(tmp_path: Path) -> None:
    cases = [
        ("unknown-pair", "unregistered engine/target pair"),
        ("bad-budget", "budget different from policy"),
    ]
    for index, (change, message) in enumerate(cases):
        path = _build_envelope(tmp_path / f"native-edge-{index}")
        envelope = json.loads(path.read_text(encoding="utf-8"))
        run = next(item for item in envelope["runs"] if item["engine"] == "mutmut")
        if change == "unknown-pair":
            run["engine"] = "unknown"
            run["target"] = "unknown"
        else:
            run["budget_seconds"] = 1
        with pytest.raises(EvidenceError, match=message):
            evidence_module._validate_native_exploration_result(
                run, expected_commit=COMMIT, lane="repository-wide"
            )


def test_remaining_envelope_policy_edges(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cases = [
        (
            "missing-distributions",
            lambda payload: payload.update(runtime={"python": "3.14.3", "distributions": None}),
            "no engine distribution inventory",
        ),
        (
            "bad-runtime",
            lambda payload: payload.update(runtime={"python": "3.14.3", "distributions": {}}),
            "pinned",
        ),
        ("bad-impact", lambda payload: payload.update(impact={}), "must not claim"),
        (
            "bad-decisions-type",
            lambda payload: payload["target_decisions"].__setitem__(0, None),
            "decision is malformed",
        ),
        (
            "bad-pair",
            lambda payload: payload["target_decisions"][0].update(engine="unknown"),
            "unknown or duplicate pair",
        ),
        (
            "bad-selection",
            lambda payload: payload["target_decisions"][0].update(selected=False),
            "selection does not match",
        ),
        (
            "bad-run-type",
            lambda payload: payload["runs"].__setitem__(0, None),
            "engine run is malformed",
        ),
        (
            "duplicate-run",
            lambda payload: payload["runs"].__setitem__(1, payload["runs"][0]),
            "duplicate or unselected engine/target result",
        ),
        (
            "bad-rationale",
            lambda payload: payload["target_decisions"][0].update(reason=" "),
            "explicit rationale",
        ),
        (
            "unselected-run",
            lambda payload: payload["runs"][0].update(target="other"),
            "unregistered engine/target pair",
        ),
    ]
    for index, (name, mutate, message) in enumerate(cases):
        path = _build_envelope(tmp_path / f"envelope-edge-{index}")
        payload = json.loads(path.read_text(encoding="utf-8"))
        mutate(payload)
        path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(EvidenceError, match=message):
            _validate(path)

    invalid_lane = _build_envelope(tmp_path / "invalid-lane")
    with pytest.raises(EvidenceError, match="unknown required exploration lane"):
        validate_exploration_envelope(
            invalid_lane,
            expected_commit=COMMIT,
            expected_workflow_run_id=RUN_ID,
            expected_lane="unknown",
        )
    invalid_commit = _build_envelope(tmp_path / "invalid-commit")
    with pytest.raises(EvidenceError, match="full lowercase commit SHA"):
        validate_exploration_envelope(
            invalid_commit,
            expected_commit="bad",
            expected_workflow_run_id=RUN_ID,
            expected_lane="repository-wide",
        )

    invalid_run = _build_envelope(tmp_path / "invalid-run")
    with pytest.raises(EvidenceError, match="unusable workflow_run_id"):
        validate_exploration_envelope(
            invalid_run,
            expected_commit=COMMIT,
            expected_workflow_run_id="not-numeric",
            expected_lane="repository-wide",
        )

    base_is_head = _build_envelope(tmp_path / "base-is-head")
    payload = json.loads(base_is_head.read_text(encoding="utf-8"))
    payload["base_commit"] = COMMIT
    base_is_head.write_text(json.dumps(payload), encoding="utf-8")
    result = validate_exploration_envelope(
        base_is_head,
        expected_commit=COMMIT,
        expected_workflow_run_id=RUN_ID,
        expected_lane="repository-wide",
        expected_base_commit=COMMIT,
    )
    assert result["base_commit"] == COMMIT

    invalid_finish = _build_envelope(tmp_path / "invalid-finish")
    payload = json.loads(invalid_finish.read_text(encoding="utf-8"))
    payload["finished_at"] = "2020-01-01T00:00:00+00:00"
    invalid_finish.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(EvidenceError, match="finishes before it starts"):
        _validate(invalid_finish)

    count_invalid = _build_envelope(tmp_path / "count-invalid")
    payload = json.loads(count_invalid.read_text(encoding="utf-8"))
    payload["inventory"] = None
    count_invalid.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(EvidenceError, match="empty source inventory"):
        _validate(count_invalid)

    changed_impact = _build_envelope(tmp_path / "changed-impact", lane="changed-code")
    payload = json.loads(changed_impact.read_text(encoding="utf-8"))
    payload["impact"]["head_commit"] = "d" * 40
    changed_impact.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(EvidenceError, match="another source range"):
        _validate(changed_impact, lane="changed-code")

    too_large = _build_envelope(tmp_path / "total-size")
    monkeypatch.setattr(evidence_module, "EXPLORATION_MAX_TOTAL_BYTES", 1)
    with pytest.raises(EvidenceError, match="exceed the 128 MiB total size limit"):
        _validate(too_large)


def test_remaining_atheris_artifact_branches(tmp_path: Path) -> None:
    for index, change in enumerate(("missing-run-id", "missing-finding-artifact")):
        path = _build_envelope(
            tmp_path / f"atheris-edge-{index}",
            finding_pair=("atheris-libfuzzer", "cron-parser")
            if change != "missing-run-id"
            else None,
        )
        payload = json.loads(path.read_text(encoding="utf-8"))
        run = next(
            item
            for item in payload["runs"]
            if item["engine"] == "atheris-libfuzzer" and item["target"] == "cron-parser"
        )
        native = run["orchestration"]["results"][0]["engine_evidence"]["report"]
        if change == "missing-run-id":
            native.pop("run_id")
            message = "no stable artifact run identifier"
        else:
            native["findings"][0]["name"] = "missing-crash"
            message = "finding artifact is absent"
        _sync_run_artifact_bytes(path, payload, run)
        path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(EvidenceError, match=message):
            _validate(path)


def test_valid_minimized_atheris_artifact_is_accepted(tmp_path: Path) -> None:
    path = _build_envelope(
        tmp_path / "valid-minimized",
        finding_pair=("atheris-libfuzzer", "cron-parser"),
    )
    payload = json.loads(path.read_text(encoding="utf-8"))
    run = next(
        item
        for item in payload["runs"]
        if item["engine"] == "atheris-libfuzzer" and item["target"] == "cron-parser"
    )
    native = run["orchestration"]["results"][0]["engine_evidence"]["report"]
    minimized = b"minimized-case"
    mini_name = "crash-test.minimized"
    native["findings"][0]["minimized_case"] = {
        "name": mini_name,
        "size_bytes": len(minimized),
        "sha256": hashlib.sha256(minimized).hexdigest(),
    }
    run_dir = (
        path.parent / "runs" / f"{payload['runs'].index(run):02d}-{run['engine']}-{run['target']}"
    )
    native_run_id = native["run_id"]
    mini_path = run_dir / native_run_id / "artifacts" / mini_name
    mini_path.parent.mkdir(parents=True, exist_ok=True)
    mini_path.write_bytes(minimized)
    payload["artifacts"].append({
        "path": mini_path.relative_to(path.parent).as_posix(),
        "size_bytes": len(minimized),
        "sha256": hashlib.sha256(minimized).hexdigest(),
    })
    _sync_run_artifact_bytes(path, payload, run)
    path.write_text(json.dumps(payload), encoding="utf-8")

    result = _validate(path)

    assert result["artifact_count"] == 14


@pytest.mark.parametrize(
    ("result_status", "expected_message"),
    [
        ("failed", None),
        ("completed", "completed or findings exploration omitted its native artifact"),
    ],
)
def test_failed_result_can_omit_native_report_but_success_cannot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    result_status: str,
    expected_message: str | None,
) -> None:
    path = _build_envelope(tmp_path / result_status)
    envelope = json.loads(path.read_text(encoding="utf-8"))
    run = next(item for item in envelope["runs"] if item["engine"] == "mutmut")
    result = run["orchestration"]["results"][0]
    result["status"] = run["orchestration"]["status"] = result_status
    if result_status == "failed":
        result["error"] = "engine failed"
        result["process_exit_code"] = 2
    else:
        # Drive the envelope layer directly; a successful native result normally
        # requires a native report in _validate_native_exploration_result.
        original_validate = evidence_module._validate_native_exploration_result

        def validate_one_without_native(
            selected_run: dict[str, Any],
            *,
            expected_commit: str,
            lane: str,
            repository_root: Path | None = None,
        ) -> dict[str, Any]:
            if selected_run.get("engine") == "mutmut" and selected_run.get("target") == "core-pure":
                return {
                    "engine": "mutmut",
                    "target": "core-pure",
                    "budget_seconds": 180,
                    "status": "completed",
                    "summary": result["summary"],
                }
            return original_validate(
                selected_run,
                expected_commit=expected_commit,
                lane=lane,
                repository_root=repository_root,
            )

        monkeypatch.setattr(
            evidence_module, "_validate_native_exploration_result", validate_one_without_native
        )
    native_path = path.parent / run["native_artifact"]
    native_path.unlink()
    envelope["artifacts"] = [
        item for item in envelope["artifacts"] if item["path"] != run["native_artifact"]
    ]
    run["native_artifact"] = None
    result.pop("engine_evidence")
    _sync_run_artifact_bytes(path, envelope, run)
    path.write_text(json.dumps(envelope), encoding="utf-8")

    if expected_message is None:
        assert _validate(path)["lane"] == "repository-wide"
    else:
        with pytest.raises(EvidenceError, match=expected_message):
            _validate(path)


def test_relative_envelope_path_excludes_the_envelope_from_artifact_inventory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    envelope_path = _build_envelope(tmp_path / "relative-bundle")
    relative_path = envelope_path.relative_to(tmp_path)
    monkeypatch.chdir(tmp_path)

    result = validate_exploration_envelope(
        relative_path,
        expected_commit=COMMIT,
        expected_workflow_run_id=RUN_ID,
        expected_lane="repository-wide",
        expected_base_commit=BASE,
    )

    assert result["artifact_count"] == len(
        json.loads(envelope_path.read_text(encoding="utf-8"))["artifacts"]
    )


def test_artifact_manifest_rejects_malformed_and_tampered_entries(tmp_path: Path) -> None:
    cases = [
        (lambda payload: payload.update(artifacts=[]), "manifest is empty"),
        (lambda payload: payload.update(artifacts=[{}] * 8193), "file-count limit"),
        (lambda payload: payload["artifacts"].__setitem__(0, None), "entry is malformed"),
        (
            lambda payload: payload["artifacts"].append(dict(payload["artifacts"][0])),
            "duplicate or invalid path",
        ),
        (
            lambda payload: payload["artifacts"][0].update(size_bytes=-1),
            "invalid artifact byte size",
        ),
        (lambda payload: payload["artifacts"][0].update(sha256="bad"), "digest/size mismatch"),
        (lambda payload: payload["artifacts"][0].update(size_bytes=999999), "digest/size mismatch"),
    ]
    for index, (mutate, message) in enumerate(cases):
        envelope_path = _build_envelope(tmp_path / f"artifact-{index}")
        payload = json.loads(envelope_path.read_text(encoding="utf-8"))
        mutate(payload)
        envelope_path.write_text(json.dumps(payload), encoding="utf-8")
        with pytest.raises(EvidenceError, match=message):
            _validate(envelope_path)


def test_artifact_bundle_rejects_unmanifested_files_and_symlinks(tmp_path: Path) -> None:
    unmanifested = _build_envelope(tmp_path / "unmanifested")
    (unmanifested.parent / "extra.bin").write_bytes(b"extra")
    with pytest.raises(EvidenceError, match="missing or unmanifested files"):
        _validate(unmanifested)

    symlinked = _build_envelope(tmp_path / "extra-symlink")
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"outside")
    (symlinked.parent / "extra-link").symlink_to(outside)
    with pytest.raises(EvidenceError, match="contains a symlink"):
        _validate(symlinked)


def test_atheris_corpus_manifest_rejects_missing_and_malformed_entries(tmp_path: Path) -> None:
    for index, mutation in enumerate(("missing", "malformed")):
        envelope_path = _build_envelope(tmp_path / f"corpus-{index}")
        envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
        run = next(item for item in envelope["runs"] if item["engine"] == "atheris-libfuzzer")
        native = run["orchestration"]["results"][0]["engine_evidence"]["report"]
        if mutation == "missing":
            native["corpus"][0]["name"] = "absent-seed"
            message = "corpus artifact is absent"
        else:
            native["corpus"] = [None]
            message = "corpus manifest is malformed"
        envelope_path.write_text(json.dumps(envelope), encoding="utf-8")
        with pytest.raises(EvidenceError, match=message):
            _validate(envelope_path)


def test_atheris_finding_and_minimized_artifacts_are_validated(tmp_path: Path) -> None:
    envelope_path = _build_envelope(
        tmp_path / "minimized",
        finding_pair=("atheris-libfuzzer", "cron-parser"),
    )
    envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
    run = next(
        item
        for item in envelope["runs"]
        if item["engine"] == "atheris-libfuzzer" and item["target"] == "cron-parser"
    )
    native = run["orchestration"]["results"][0]["engine_evidence"]["report"]
    native["findings"][0]["minimized_case"] = "malformed"
    envelope_path.write_text(json.dumps(envelope), encoding="utf-8")
    with pytest.raises(EvidenceError, match="minimized case manifest is malformed"):
        _validate(envelope_path)

    native["findings"][0]["minimized_case"] = {
        "name": "missing-minimized-case",
        "size_bytes": 4,
        "sha256": hashlib.sha256(b"mini").hexdigest(),
    }
    envelope_path.write_text(json.dumps(envelope), encoding="utf-8")
    with pytest.raises(EvidenceError, match="minimized replay artifact is absent"):
        _validate(envelope_path)


def test_artifact_references_and_report_bytes_must_match_manifest(tmp_path: Path) -> None:
    cases = [
        (
            "missing-orchestration-reference",
            "run",
            "orchestration_artifact",
            None,
            "missing its orchestration artifact reference",
        ),
        (
            "unmanifested-orchestration-reference",
            "run",
            "orchestration_artifact",
            "missing.json",
            "absent from the manifest",
        ),
        (
            "missing-native-reference",
            "run",
            "native_artifact",
            None,
            "native report is embedded but its artifact reference is missing",
        ),
        (
            "unmanifested-native-reference",
            "run",
            "native_artifact",
            "missing.json",
            "references a missing or unmanifested native artifact",
        ),
    ]
    for directory, _level, key, value, message in cases:
        envelope_path = _build_envelope(tmp_path / directory)
        envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
        target = envelope["runs"][0]
        target[key] = value
        envelope_path.write_text(json.dumps(envelope), encoding="utf-8")
        with pytest.raises(EvidenceError, match=message):
            _validate(envelope_path)

    envelope_path = _build_envelope(tmp_path / "orchestration-bytes")
    envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
    run = envelope["runs"][0]
    orchestration_path = envelope_path.parent / run["orchestration_artifact"]
    orchestration_path.write_text("{}", encoding="utf-8")
    _refresh_artifact_manifest(envelope_path, envelope, orchestration_path)
    with pytest.raises(EvidenceError, match="orchestration report bytes differ"):
        _validate(envelope_path)

    envelope_path = _build_envelope(tmp_path / "native-bytes")
    envelope = json.loads(envelope_path.read_text(encoding="utf-8"))
    run = envelope["runs"][0]
    native_path = envelope_path.parent / run["native_artifact"]
    native_path.write_text("{}", encoding="utf-8")
    _refresh_artifact_manifest(envelope_path, envelope, native_path)
    with pytest.raises(EvidenceError, match="native report bytes differ"):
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


def test_mutmut_counts_cannot_hide_a_survivor(tmp_path: Path) -> None:
    path = _build_envelope(tmp_path / "hidden-survivor")
    envelope = json.loads(path.read_text(encoding="utf-8"))
    run = next(item for item in envelope["runs"] if item["engine"] == "mutmut")
    native = run["orchestration"]["results"][0]["engine_evidence"]["report"]
    native["mutants"][0].update(exit_code=0, outcome="survived")
    with pytest.raises(EvidenceError, match="counts contradict individual mutant outcomes"):
        evidence_module._validate_native_exploration_result(
            run, expected_commit=COMMIT, lane="repository-wide"
        )


def test_mutmut_rejects_duplicate_identities(tmp_path: Path) -> None:
    path = _build_envelope(tmp_path / "duplicate-mutant")
    envelope = json.loads(path.read_text(encoding="utf-8"))
    run = next(item for item in envelope["runs"] if item["engine"] == "mutmut")
    native = run["orchestration"]["results"][0]["engine_evidence"]["report"]
    native["mutants"].append(dict(native["mutants"][0]))
    native["outcomes"]["killed"] += 1
    run["orchestration"]["results"][0]["summary"]["killed"] += 1
    with pytest.raises(EvidenceError, match="duplicate mutant identity"):
        evidence_module._validate_native_exploration_result(
            run, expected_commit=COMMIT, lane="repository-wide"
        )


def test_mutmut_verifier_uses_registered_target_not_the_core_sentinel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _build_envelope(tmp_path / "new-target")
    envelope = json.loads(path.read_text(encoding="utf-8"))
    run = next(item for item in envelope["runs"] if item["engine"] == "mutmut")
    run["target"] = "teacher-engine"
    orchestration = run["orchestration"]
    orchestration["plan"][0]["target"] = "teacher-engine"
    orchestration["results"][0]["target"] = "teacher-engine"
    native = orchestration["results"][0]["engine_evidence"]["report"]
    native["source"]["target"] = "src/waxprep/teacher/engine.py"
    monkeypatch.setattr(
        evidence_module, "EXPLORATION_SUPPORTED_PAIRS", (("mutmut", "teacher-engine"),)
    )
    monkeypatch.setitem(
        evidence_module.TARGET_CONTRACTS,
        "teacher-engine",
        evidence_module.TARGET_CONTRACTS["core-pure"].__class__(
            "test",
            "mutation-testing",
            {
                "mutation_target": "src/waxprep/teacher/engine.py",
                "tests": ["tests/unit/test_core_pure.py"],
            },
        ),
    )
    assert (
        evidence_module._validate_native_exploration_result(
            run, expected_commit=COMMIT, lane="repository-wide"
        )["status"]
        == "completed"
    )
    native["source"]["target"] = "src/waxprep/core/pure.py"
    with pytest.raises(EvidenceError, match="another commit or source target"):
        evidence_module._validate_native_exploration_result(
            run, expected_commit=COMMIT, lane="repository-wide"
        )


@pytest.mark.parametrize("mutation_target", [None, "", 7])
def test_mutmut_verifier_rejects_invalid_registered_source(
    tmp_path: Path, monkeypatch, mutation_target
):
    path = _build_envelope(tmp_path / "bad-contract")
    envelope = json.loads(path.read_text(encoding="utf-8"))
    run = next(item for item in envelope["runs"] if item["engine"] == "mutmut")
    native = run["orchestration"]["results"][0]["engine_evidence"]["report"]
    native["source"]["target"] = mutation_target
    contract = evidence_module.TARGET_CONTRACTS["core-pure"]
    monkeypatch.setitem(
        evidence_module.TARGET_CONTRACTS,
        "core-pure",
        contract.__class__(
            contract.description, contract.capability_tag, {"mutation_target": mutation_target}
        ),
    )
    with pytest.raises(EvidenceError, match="another commit or source target"):
        evidence_module._validate_native_exploration_result(
            run, expected_commit=COMMIT, lane="repository-wide"
        )


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("tests", ["tests/unit/weak.py"], "focused tests"),
        ("tests", [], "focused tests"),
        ("checkout_clean_before_run", False, "clean checkout"),
        ("checkout_clean_before_run", 1, "clean checkout"),
        ("target_sha256", "not-a-digest", "invalid source digest"),
    ],
)
def test_mutmut_native_rejects_forged_source_metadata(tmp_path, field, value, message):
    path = _build_envelope(tmp_path / "forgery")
    run = next(x for x in json.loads(path.read_text())["runs"] if x["engine"] == "mutmut")
    run["orchestration"]["results"][0]["engine_evidence"]["report"]["source"][field] = value
    with pytest.raises(EvidenceError, match=message):
        evidence_module._validate_native_exploration_result(
            run, expected_commit=COMMIT, lane="repository-wide"
        )


@pytest.mark.parametrize("exit_code", [None, 1, True, "0"])
def test_mutmut_native_rejects_nonzero_or_invalid_exit(tmp_path, exit_code):
    path = _build_envelope(tmp_path / "forgery")
    run = next(x for x in json.loads(path.read_text())["runs"] if x["engine"] == "mutmut")
    run["orchestration"]["results"][0]["engine_evidence"]["report"]["process_exit_code"] = exit_code
    with pytest.raises(EvidenceError, match="native process"):
        evidence_module._validate_native_exploration_result(
            run, expected_commit=COMMIT, lane="repository-wide"
        )


def test_mutmut_native_digest_verified_against_exact_commit(tmp_path, monkeypatch):
    source = _make_source_repo(tmp_path / "source")
    commit = current_commit(source)
    monkeypatch.setitem(globals(), "COMMIT", commit)
    path = _build_envelope(tmp_path / "bundle")
    run = next(x for x in json.loads(path.read_text())["runs"] if x["engine"] == "mutmut")

    def validate():
        return evidence_module._validate_native_exploration_result(
            run, expected_commit=commit, lane="repository-wide", repository_root=source
        )

    assert validate()["status"] == "completed"
    native_source = run["orchestration"]["results"][0]["engine_evidence"]["report"]["source"]
    native_source["target_sha256"] = "0" * 64
    with pytest.raises(EvidenceError, match="does not match assessed commit"):
        validate()


def test_changed_code_impact_is_recomputed_from_exact_git_commits(tmp_path, monkeypatch):
    source = _make_source_repo(tmp_path / "source")
    base = current_commit(source)
    (source / "src/waxprep/core/pure.py").write_text("x = 1\n")
    _git(source, "add", "src/waxprep/core/pure.py")
    _git(source, "commit", "-q", "-m", "change")
    commit = current_commit(source)
    monkeypatch.setitem(globals(), "COMMIT", commit)
    monkeypatch.setitem(globals(), "BASE", base)
    path = _build_envelope(tmp_path / "bundle", lane="changed-code")
    envelope = json.loads(path.read_text())
    impact = evidence_module.build_impact_report(source, base, commit).to_dict()
    envelope["impact"] = impact
    count, tree = commit_tree_identity(source, commit)
    envelope["inventory"] = {"tracked_files": count, "tree_sha": tree}
    # This fixture selects cron; use the real analyzer impact to test mismatch before selection.
    forged = json.loads(json.dumps(envelope))
    forged["impact"]["affected_python_modules"] = []
    path.write_text(json.dumps(forged))
    with pytest.raises(EvidenceError, match="independently recomputed"):
        _validate(path, lane="changed-code", repository_root=source)
    verified_impact = dict(impact)
    verified_impact["analysis_complete"] = True
    envelope["impact"] = verified_impact
    path.write_text(json.dumps(envelope))
    monkeypatch.setattr(
        evidence_module,
        "build_impact_report",
        lambda *args: SimpleNamespace(to_dict=lambda: verified_impact),
    )
    with pytest.raises(EvidenceError, match="selection does not match"):
        _validate(path, lane="changed-code", repository_root=source)
    monkeypatch.setattr(
        evidence_module,
        "build_impact_report",
        lambda *args: (_ for _ in ()).throw(evidence_module.ImpactAnalysisError("broken analyzer")),
    )
    path.write_text(json.dumps(envelope))
    with pytest.raises(EvidenceError, match="cannot independently recompute"):
        _validate(path, lane="changed-code", repository_root=source)


def test_mutmut_native_digest_git_failure_is_rejected(tmp_path, monkeypatch):
    source = _make_source_repo(tmp_path / "source")
    commit = current_commit(source)
    monkeypatch.setitem(globals(), "COMMIT", commit)
    path = _build_envelope(tmp_path / "bundle")
    run = next(x for x in json.loads(path.read_text())["runs"] if x["engine"] == "mutmut")

    def fail_git(*args, **kwargs):
        raise subprocess.CalledProcessError(128, args[0], stderr=b"missing commit")

    monkeypatch.setattr(evidence_module.subprocess, "run", fail_git)
    with pytest.raises(EvidenceError, match="cannot verify mutmut source digest"):
        evidence_module._validate_native_exploration_result(
            run, expected_commit=commit, lane="repository-wide", repository_root=source
        )

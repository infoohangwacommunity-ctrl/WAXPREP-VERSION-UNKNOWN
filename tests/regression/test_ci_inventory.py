"""Repository inventory and verification classification tests (Phase 2)."""

from __future__ import annotations

import inspect
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import waxprep.ci.inventory as inventory_module
from waxprep.ci.inventory import (
    ClassificationRule,
    ClassifierRegistry,
    Disposition,
    FileKind,
    InventoryError,
    InventoryPolicy,
    ReviewedDisposition,
    VerificationMethod,
    build_report,
    classify,
    collect_tracked_files,
    commit_tree_identity,
    current_commit,
    default_policy,
    default_registry,
    detect_kind,
    write_report,
)

pytestmark = pytest.mark.regression


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def make_repo(tmp_path: Path, files: dict[str, str]) -> Path:
    """Create a git repo containing ``files`` (path -> content)."""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")
    for name, content in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "init")
    return root


# ── Registry ────────────────────────────────────────────────────────────────


def test_registry_rejects_duplicate_rule_names() -> None:
    registry = ClassifierRegistry()
    rule = ClassificationRule("a", ("*.py",), (VerificationMethod.SYNTAX,))
    registry.register(rule)
    with pytest.raises(InventoryError, match="already registered"):
        registry.register(rule)


def test_registry_unions_methods_across_matching_rules() -> None:
    registry = ClassifierRegistry((
        ClassificationRule("a", ("src/*.py",), (VerificationMethod.SYNTAX,)),
        ClassificationRule("b", ("src/*.py",), (VerificationMethod.LINT,)),
    ))
    assert registry.methods_for("src/x.py") == (
        VerificationMethod.SYNTAX,
        VerificationMethod.LINT,
    )
    assert registry.rules[0].name == "a"


def test_rule_exclusion_prevents_a_match() -> None:
    rule = ClassificationRule("py", ("*.py",), (VerificationMethod.SYNTAX,), exclude=("src/*",))
    assert rule.matches("tests/x.py") is True
    assert rule.matches("src/x.py") is False


# ── Policy ─────────────────────────────────────────────────────────────────


def test_policy_review_and_generated_match() -> None:
    policy = InventoryPolicy(
        reviewed=(ReviewedDisposition("LICENSE", "legal"),),
        generated=("*.pyc",),
    )
    assert policy.review_reason("LICENSE") == "legal"
    assert policy.review_reason("README.md") is None
    assert policy.is_generated("a/b.pyc") is True
    assert policy.is_generated("a/b.py") is False


# ── Kind detection ─────────────────────────────────────────────────────────


def test_detect_kind_uses_git_mode_for_symlink_and_submodule(tmp_path: Path) -> None:
    assert detect_kind(tmp_path, "x", "120000") is FileKind.SYMLINK
    assert detect_kind(tmp_path, "x", "160000") is FileKind.SUBMODULE


def test_detect_kind_sniffs_binary_and_text(tmp_path: Path) -> None:
    (tmp_path / "bin").write_bytes(b"\x00\x01\x02")
    (tmp_path / "txt").write_text("hello", encoding="utf-8")
    assert detect_kind(tmp_path, "bin", "100644") is FileKind.BINARY
    assert detect_kind(tmp_path, "txt", "100644") is FileKind.TEXT


def test_detect_kind_tolerates_a_missing_file(tmp_path: Path) -> None:
    assert detect_kind(tmp_path, "absent", "100644") is FileKind.TEXT


# ── Classification precedence ──────────────────────────────────────────────


def test_classify_verified_when_a_rule_matches() -> None:
    record = classify(
        "src/x.py",
        FileKind.TEXT,
        registry=default_registry(),
        policy=default_policy(),
    )
    assert record.disposition is Disposition.VERIFIED
    assert VerificationMethod.BRANCH_COVERAGE in record.methods


def test_classify_maintenance_script_for_its_real_checks() -> None:
    record = classify(
        "scripts/mutation_pilot.py",
        FileKind.TEXT,
        registry=default_registry(),
        policy=default_policy(),
    )

    assert record.disposition is Disposition.VERIFIED
    assert set(record.methods) == {
        VerificationMethod.SYNTAX,
        VerificationMethod.LINT,
        VerificationMethod.TYPECHECK,
        VerificationMethod.TEST,
    }


def test_migrated_root_documents_remain_classified_for_deletion_diffs() -> None:
    policy = default_policy()
    for legacy_path in ("the task", "review from my team"):
        record = classify(
            legacy_path,
            FileKind.TEXT,
            registry=default_registry(),
            policy=policy,
        )
        assert record.disposition is Disposition.REVIEWED
        assert "migrated" in record.reason


def test_classify_reviewed_uses_policy_reason() -> None:
    record = classify(
        "LICENSE",
        FileKind.TEXT,
        registry=default_registry(),
        policy=default_policy(),
    )
    assert record.disposition is Disposition.REVIEWED
    assert record.reason


def test_classify_unclassified_is_not_silently_safe() -> None:
    record = classify(
        "mystery.unknownext",
        FileKind.TEXT,
        registry=default_registry(),
        policy=default_policy(),
    )
    assert record.disposition is Disposition.UNCLASSIFIED


def test_classify_generated_takes_precedence_over_rules() -> None:
    registry = ClassifierRegistry((
        ClassificationRule("py", ("*.py",), (VerificationMethod.SYNTAX,)),
    ))
    record = classify(
        "pkg/mod.py",
        FileKind.TEXT,
        registry=registry,
        policy=InventoryPolicy(generated=("*mod.py",)),
    )
    assert record.disposition is Disposition.GENERATED


def test_classify_binary_gains_binary_inspection() -> None:
    record = classify(
        "LICENSE",
        FileKind.BINARY,
        registry=ClassifierRegistry(),
        policy=InventoryPolicy(),
    )
    assert VerificationMethod.BINARY_INSPECTION in record.methods


def test_classify_submodule_gains_submodule_check() -> None:
    record = classify(
        "vendor",
        FileKind.SUBMODULE,
        registry=ClassifierRegistry(),
        policy=InventoryPolicy(reviewed=(ReviewedDisposition("vendor", "submodule"),)),
    )
    assert VerificationMethod.SUBMODULE_CHECK in record.methods


# ── Enumeration / commit ───────────────────────────────────────────────────


def test_collect_tracked_files_and_commit(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"a.py": "x = 1\n", "docs/b.md": "# b\n"})
    tracked = collect_tracked_files(root)
    assert {path for path, _ in tracked} == {"a.py", "docs/b.md"}
    commit = current_commit(root)
    assert len(commit) == 40


def test_commit_tree_identity_is_stable_across_checkouts_and_ignores_staging(
    tmp_path: Path,
) -> None:
    root = make_repo(tmp_path, {"a.py": "x = 1\\n", "docs/b.md": "# b\\n"})
    commit = current_commit(root)
    count, tree = commit_tree_identity(root, commit)
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-q", str(root), str(clone))

    assert commit_tree_identity(clone, commit) == (count, tree)

    (root / "staged.py").write_text("y = 2\\n", encoding="utf-8")
    _git(root, "add", "staged.py")
    assert commit_tree_identity(root, commit) == (count, tree)


def test_commit_tree_identity_changes_for_committed_additions_and_deletions(
    tmp_path: Path,
) -> None:
    root = make_repo(tmp_path, {"a.py": "x = 1\\n"})
    initial_commit = current_commit(root)
    initial = commit_tree_identity(root, initial_commit)

    (root / "b.py").write_text("y = 2\\n", encoding="utf-8")
    _git(root, "add", "b.py")
    _git(root, "commit", "-q", "-m", "add tracked file")
    added_commit = current_commit(root)
    added = commit_tree_identity(root, added_commit)
    assert added[0] == initial[0] + 1
    assert added[1] != initial[1]

    _git(root, "rm", "-q", "a.py")
    _git(root, "commit", "-q", "-m", "remove tracked file")
    removed = commit_tree_identity(root, current_commit(root))
    assert removed[0] == initial[0]
    assert removed[1] != added[1]


def test_commit_tree_identity_rejects_invalid_git_tree_sha(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    def fake_run(command: list[str], **kwargs: object) -> SimpleNamespace:
        if "rev-parse" in command:
            return SimpleNamespace(stdout="not-a-tree-sha")
        return SimpleNamespace(stdout=b"tracked.py\\0")

    monkeypatch.setattr("waxprep.ci.inventory.subprocess.run", fake_run)
    with pytest.raises(InventoryError, match="invalid commit tree SHA"):
        commit_tree_identity(tmp_path, "a" * 40)


def test_commit_tree_identity_rejects_invalid_commit_and_missing_repository(
    tmp_path: Path,
) -> None:
    with pytest.raises(InventoryError, match="full lowercase Git SHA-1"):
        commit_tree_identity(tmp_path, "not-a-sha")
    with pytest.raises(InventoryError, match="cannot determine committed tree identity"):
        commit_tree_identity(tmp_path, "a" * 40)


def test_collect_tracked_files_outside_a_repo_raises(tmp_path: Path) -> None:
    with pytest.raises(InventoryError, match="cannot enumerate"):
        collect_tracked_files(tmp_path)


def test_collect_tracked_files_skips_a_record_with_an_empty_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    class _Out:
        # One real record, one record that has a tab but no path, plus a blank.
        stdout = "100644 aaaa 0\tkeep.py\0\0100644 bbbb 0\t\0"

    monkeypatch.setattr("waxprep.ci.inventory.subprocess.run", lambda *a, **k: _Out())
    assert collect_tracked_files(tmp_path) == (("keep.py", "100644"),)


def test_current_commit_outside_a_repo_raises(tmp_path: Path) -> None:
    with pytest.raises(InventoryError, match="cannot determine"):
        current_commit(tmp_path)


def test_duplicate_methods_are_deduplicated() -> None:
    registry = ClassifierRegistry((
        ClassificationRule("a", ("*.py",), (VerificationMethod.SYNTAX, VerificationMethod.LINT)),
        ClassificationRule("b", ("*.py",), (VerificationMethod.LINT,)),
    ))
    # LINT appears in both rules but must be listed once.
    assert registry.methods_for("x.py") == (VerificationMethod.SYNTAX, VerificationMethod.LINT)


def test_empty_commit_is_rejected(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    class _Blank:
        stdout = "  \n"

    monkeypatch.setattr("waxprep.ci.inventory.subprocess.run", lambda *a, **k: _Blank())
    with pytest.raises(InventoryError, match="empty commit"):
        current_commit(tmp_path)


def test_inventory_cli_passes_and_writes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from waxprep.ci.cli import main

    root = make_repo(tmp_path, {"src/a.py": "x = 1\n", "LICENSE": "MIT\n"})
    out = tmp_path / "inventory.json"
    assert main(["inventory", "--root", str(root), "--output", str(out)]) == 0
    assert out.is_file()
    assert "PASSED" in capsys.readouterr().out


def test_inventory_cli_fails_on_unclassified(tmp_path: Path) -> None:
    from waxprep.ci.cli import main

    root = make_repo(tmp_path, {"mystery.zzz": "?"})
    assert main(["inventory", "--root", str(root)]) == 1


def test_inventory_cli_reports_enumeration_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from waxprep.ci.cli import main

    # A directory that is not a git repository cannot be enumerated.
    assert main(["inventory", "--root", str(tmp_path)]) == 1
    assert "inventory error" in capsys.readouterr().err


# ── Report ─────────────────────────────────────────────────────────────────


def test_build_report_is_deterministic_and_commit_bound(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"src/a.py": "x = 1\n", "README.md": "# r\n"})
    first = build_report(root)
    second = build_report(root)
    assert [entry.path for entry in first.entries] == ["README.md", "src/a.py"]
    assert first.commit == second.commit
    assert first.to_dict() == second.to_dict()


def test_report_ok_is_false_with_unclassified_files(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"unknown.zzz": "?"})
    report = build_report(root)
    assert not report.ok
    assert report.unclassified[0].path == "unknown.zzz"
    assert any("UNCLASSIFIED" in line for line in report.summary_lines())


def test_report_ok_is_false_with_generated_files(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"coverage.xml": "<coverage/>"})
    report = build_report(root)
    assert not report.ok
    assert report.generated[0].path == "coverage.xml"
    assert any("GENERATED" in line for line in report.summary_lines())


def test_report_ok_true_for_a_clean_repo(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"src/a.py": "x = 1\n", "LICENSE": "MIT\n"})
    report = build_report(root)
    assert report.ok
    data = report.to_dict()
    assert data["total_files"] == 2
    assert data["verified"] == 1
    assert data["reviewed"] == 1


def test_write_report_round_trips(tmp_path: Path) -> None:
    root = make_repo(tmp_path, {"src/a.py": "x = 1\n"})
    out = write_report(build_report(root), tmp_path / "out" / "inventory.json")
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["inventory_version"] == "2"
    assert payload["classifier_version"] == "4"
    assert payload["files"][0]["path"] == "src/a.py"
    assert payload["files"][0]["categories"] == ["python"]


def test_file_record_verified_property() -> None:
    record = classify(
        "src/a.py", FileKind.TEXT, registry=default_registry(), policy=default_policy()
    )
    assert record.verified is True


# ── Honesty: a method must name a check that actually exists ─────────────────


def test_markdown_is_verified_by_the_repository_documentation_checker() -> None:
    record = classify(
        "docs/GUIDE.md",
        FileKind.TEXT,
        registry=default_registry(),
        policy=default_policy(),
    )

    assert record.verified is True
    assert record.disposition is Disposition.VERIFIED
    assert VerificationMethod.DOC_LINK_CHECK in record.methods


def test_documentation_verification_method_has_a_real_gate_command() -> None:
    # The inventory method is truthful only because the exact checker is run by
    # both the local blocking target and the GitHub quality gate.
    root = Path(__file__).resolve().parents[2]
    haystack = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (
            root / "Makefile",
            root / ".github" / "workflows" / "quality-gate.yml",
        )
    )
    assert "scripts/check_documentation.py" in haystack
    for markdown_path in ("README.md", "docs/README.md", "docs/GUIDE.md"):
        record = classify(
            markdown_path,
            FileKind.TEXT,
            registry=default_registry(),
            policy=default_policy(),
        )
        assert VerificationMethod.DOC_LINK_CHECK in record.methods

    repository_markdown = [
        path.relative_to(root).as_posix()
        for path in root.rglob("*.md")
        if not any(part in {".git", ".venv", "node_modules"} for part in path.parts)
    ]
    assert repository_markdown
    for path in repository_markdown:
        record = classify(
            path,
            FileKind.TEXT,
            registry=default_registry(),
            policy=default_policy(),
        )
        assert VerificationMethod.DOC_LINK_CHECK in record.methods


# ── Robustness: a hung git must not block the gate forever ──────────────────


def test_git_calls_are_given_an_explicit_timeout() -> None:
    # Both subprocess invocations must pass a timeout; without one a wedged git
    # (index lock, network filesystem, hook) blocks acceptance indefinitely.
    source = inspect.getsource(inventory_module)
    calls = [chunk for chunk in source.split("subprocess.run(") if chunk.strip()]
    assert len(calls) == 5  # committed tree identity, tracked files and current commit
    for chunk in calls[1:]:
        assert "timeout=_GIT_TIMEOUT_SECONDS" in chunk, "a git subprocess call has no timeout"


# ── Test-only affordances must not live in production classes ───────────────


def test_schedule_store_has_no_test_only_constructor() -> None:
    # A ``started_for_testing`` classmethod on the production store bypasses its
    # own lifecycle guard. Test scaffolding belongs in ``tests/support``; the
    # helper there drives the real ``start()`` instead.
    from waxprep.scheduling.memory import InMemoryScheduleStore

    assert not hasattr(InMemoryScheduleStore, "started_for_testing")


def test_the_test_support_helper_still_produces_a_started_store() -> None:
    from tests.support.stores import started_store
    from waxprep.scheduling.memory import InMemoryScheduleStore

    store = started_store()

    assert isinstance(store, InMemoryScheduleStore)
    assert store.started is True

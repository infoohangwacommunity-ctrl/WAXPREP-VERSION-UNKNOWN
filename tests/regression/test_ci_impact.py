"""Regression tests for changed-file and dependency impact analysis."""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from waxprep.ci.impact import (
    ChangeKind,
    ImpactAnalysisError,
    _call_name,
    _combine_graphs,
    _DynamicCallScopeVisitor,
    _import_graph,
    _ImportBindingScope,
    _ImportGraph,
    _module_name,
    _ModuleInfo,
    _parse_diff,
    _read_blobs,
    _read_tree,
    _resolve_commit,
    _resolve_dynamic_alias,
    _resolve_relative,
    _reverse_closure,
    _scope_binds_name,
    _ScopeBindingCollector,
    _snapshot,
    _TreeEntry,
    _TreeSnapshot,
    build_impact_report,
    write_impact_report,
)
from waxprep.ci.inventory import (
    ClassificationRule,
    ClassifierRegistry,
    Disposition,
    FileCategory,
    FileKind,
    VerificationMethod,
    default_policy,
    default_registry,
)

pytestmark = pytest.mark.regression


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, check=True, text=True
    )
    return result.stdout.strip()


def _make_repo(tmp_path: Path, files: dict[str, str]) -> tuple[Path, str]:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "impact@example.invalid")
    _git(root, "config", "user.name", "impact-test")
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    return root, _git(root, "rev-parse", "HEAD")


def _commit(root: Path, message: str) -> str:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", message)
    return _git(root, "rev-parse", "HEAD")


def _seed_files() -> dict[str, str]:
    return {
        "src/waxprep/__init__.py": '"""Sample package."""\n',
        "src/waxprep/core.py": "def calculate(value: int) -> int:\n    return value + 1\n",
        "src/waxprep/service.py": "from waxprep.core import calculate\n\ndef run(value: int) -> int:\n    return calculate(value)\n",
        "src/waxprep/unused.py": "VALUE = 1\n",
        "src/waxprep/contracts/__init__.py": '"""Contracts."""\n',
        "src/waxprep/contracts/result.py": "class Result:\n    pass\n",
        "tests/__init__.py": '"""Tests."""\n',
        "tests/conftest.py": "VALUE = 1\n",
        "tests/test_service.py": "from waxprep.service import run\n\ndef test_run() -> None:\n    assert run(1) == 2\n",
        "tests/contract/test_schema.py": "from waxprep.contracts.result import Result\n\ndef test_result() -> None:\n    assert Result()\n",
        "contracts/schemas/result.schema.json": '{"title": "result"}\n',
        "contracts/baseline/result.schema.json": '{"title": "old-result"}\n',
        "contracts/compatibility-decisions.toml": "version = 1\n",
        "docs/guide.md": "# Guide\nStable content for rename detection.\n",
        ".github/workflows/quality.yml": "name: quality\non: push\n",
        "config/settings.toml": "[app]\nmode = 'test'\n",
    }


def test_impact_finds_callers_contracts_and_file_categories(tmp_path: Path) -> None:
    root, base = _make_repo(tmp_path, _seed_files())
    (root / "src/waxprep/core.py").write_text(
        "def calculate(value: int) -> int:\n    return value + 2\n", encoding="utf-8"
    )
    (root / "docs/guide.md").rename(root / "docs/guide-v2.md")
    (root / "contracts/schemas/result.schema.json").write_text(
        '{"title": "result-v2"}\n', encoding="utf-8"
    )
    (root / ".github/workflows/quality.yml").write_text(
        "name: quality\non: [push, pull_request]\n", encoding="utf-8"
    )
    (root / "config/settings.toml").write_text("[app]\nmode = 'production'\n", encoding="utf-8")
    (root / "coverage.xml").write_text("<coverage/>\n", encoding="utf-8")
    (root / "src/waxprep/unused.py").unlink()
    (root / "tests/test_service.py").write_text(
        "from waxprep.service import run\n\ndef test_run() -> None:\n    assert run(1) == 3\n",
        encoding="utf-8",
    )
    head = _commit(root, "phase5 changes")

    report = build_impact_report(root, base, head)
    by_path = {change.new_path or change.old_path: change for change in report.changes}

    assert report.analysis_complete is True
    assert report.changed_python_modules == (
        "tests.test_service",
        "waxprep.core",
        "waxprep.unused",
    )
    assert {"waxprep.core", "waxprep.service", "tests.test_service"}.issubset(
        set(report.affected_python_modules)
    )
    assert "tests/test_service.py" in report.candidate_tests
    assert "tests/contract/test_schema.py" in report.candidate_tests
    assert "contracts/schemas/result.schema.json" in report.affected_contracts
    assert by_path["docs/guide-v2.md"].kind is ChangeKind.RENAMED
    assert by_path["docs/guide-v2.md"].before is not None
    assert FileCategory.DOCUMENTATION in by_path["docs/guide-v2.md"].after.categories
    assert FileCategory.WORKFLOW in by_path[".github/workflows/quality.yml"].after.categories
    assert FileCategory.CONFIGURATION in by_path["config/settings.toml"].after.categories
    assert by_path["coverage.xml"].after.disposition is Disposition.GENERATED
    assert by_path["src/waxprep/unused.py"].kind is ChangeKind.DELETED
    assert report.full_suite_required is True
    assert report.changed_line_coverage_sufficient is False
    assert "AST import analysis" in report.limitations[0]
    assert "changed-line coverage alone: insufficient" in "\n".join(report.summary_lines())


def test_impact_handles_all_required_statuses_and_unusual_paths(tmp_path: Path) -> None:
    root, base = _make_repo(
        tmp_path,
        {"old name\n.md": "old\n", "gone.txt": "gone\n", "changed.txt": "before\n"},
    )
    (root / "old name\n.md").rename(root / "renamed name\n.md")
    (root / "new [file].txt").write_text("new\n", encoding="utf-8")
    (root / "gone.txt").unlink()
    (root / "changed.txt").write_text("after\n", encoding="utf-8")
    (root / "old name\n.md").unlink(missing_ok=True)
    head = _commit(root, "change unusual paths")

    report = build_impact_report(root, base, head)
    assert {item.kind for item in report.changes} >= {
        ChangeKind.ADDED,
        ChangeKind.MODIFIED,
        ChangeKind.DELETED,
        ChangeKind.RENAMED,
    }
    assert any("new [file].txt" == item.new_path for item in report.changes)
    assert report.analysis_complete is False
    assert "changed.txt" in report.unclassified_paths
    assert report.base_commit == base
    assert report.head_commit == head


@pytest.mark.parametrize("missing_side", ["before", "after"])
def test_diff_path_missing_from_tree_is_classified_and_incomplete(
    missing_side: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import waxprep.ci.impact as impact

    root, base = _make_repo(tmp_path, {"README.md": "before\n"})
    (root / "README.md").write_text("after\n", encoding="utf-8")
    head = _commit(root, "change readme")
    read_tree = impact._read_tree
    calls = 0

    def omit_head_path(repo: Path, commit: str) -> dict[str, _TreeEntry]:
        nonlocal calls
        calls += 1
        missing_call = 1 if missing_side == "before" else 2
        return {} if calls == missing_call else read_tree(repo, commit)

    monkeypatch.setattr(impact, "_read_tree", omit_head_path)
    report = build_impact_report(root, base, head)
    changed = report.changes[0]
    classification = changed.before if missing_side == "before" else changed.after
    assert classification is not None
    assert classification.disposition is Disposition.UNCLASSIFIED
    assert "absent from" in classification.reason
    assert report.analysis_complete is False


def test_empty_tree_diff_is_a_complete_report(tmp_path: Path) -> None:
    root, commit = _make_repo(tmp_path, {"README.md": "unchanged\n"})
    report = build_impact_report(root, commit, commit)
    assert report.changes == ()
    assert report.analysis_complete is True
    assert report.affected_python_modules == ()


def test_unknown_path_is_reported_as_unclassified_and_incomplete(tmp_path: Path) -> None:
    root, base = _make_repo(tmp_path, {"README.md": "base\n"})
    (root / "unknown.weird").write_text("content\n", encoding="utf-8")
    head = _commit(root, "add unknown type")
    report = build_impact_report(root, base, head)
    assert report.analysis_complete is False
    assert report.unclassified_paths == ("unknown.weird",)
    assert "unknown.weird" in report.summary_lines()[-1]


def test_type_change_and_binary_file_are_classified(tmp_path: Path) -> None:
    root, base = _make_repo(tmp_path, {"data.bin": "plain text\n"})
    (root / "data.bin").unlink()
    (root / "data.bin").symlink_to("target.bin")
    head = _commit(root, "replace regular file with symlink")
    report = build_impact_report(root, base, head)
    change = report.changes[0]
    assert change.kind is ChangeKind.TYPE_CHANGED
    assert change.before is not None and change.before.kind is FileKind.TEXT
    assert change.after is not None and change.after.kind is FileKind.SYMLINK
    assert FileCategory.UNCLASSIFIED in change.after.categories
    assert report.analysis_complete is False

    (root / "data.bin").unlink()
    (root / "data.bin").write_bytes(b"\x00\x01")
    second = _commit(root, "replace symlink with binary")
    binary_report = build_impact_report(root, head, second)
    assert binary_report.changes[0].after.kind is FileKind.BINARY
    assert FileCategory.BINARY in binary_report.changes[0].after.categories


def test_unresolved_dependencies_outside_impact_are_reported_without_false_incompleteness(
    tmp_path: Path,
) -> None:
    root, base = _make_repo(
        tmp_path,
        {
            "src/waxprep/dynamic.py": "import importlib\nimportlib.import_module(name)\n",
            "docs/guide.md": "before\n",
        },
    )
    (root / "docs/guide.md").write_text("after\n", encoding="utf-8")
    head = _commit(root, "change unrelated docs")
    report = build_impact_report(root, base, head)
    assert report.analysis_complete is True
    assert report.unresolved_dependencies
    assert any(
        "dynamic import target is not a literal" in x for x in report.unresolved_dependencies
    )
    assert report.relevant_unresolved_dependencies == ()


def test_deleted_module_uses_base_graph_to_retain_dependents(tmp_path: Path) -> None:
    files = _seed_files()
    files["tests/test_service.py"] = (
        "from waxprep.unused import VALUE\n\ndef test_value() -> None:\n    assert VALUE == 1\n"
    )
    root, base = _make_repo(tmp_path, files)
    (root / "src/waxprep/unused.py").unlink()
    (root / "tests/test_service.py").write_text(
        "def test_value() -> None:\n    assert True\n", encoding="utf-8"
    )
    head = _commit(root, "delete an imported module")
    report = build_impact_report(root, base, head)
    assert "waxprep.unused" in report.changed_python_modules
    assert "tests.test_service" in report.affected_python_modules
    assert "tests/test_service.py" in report.candidate_tests
    assert "unresolved project import waxprep.unused" not in " ".join(
        report.unresolved_dependencies
    )


def test_renamed_python_module_keeps_old_and_new_import_impact(tmp_path: Path) -> None:
    files = _seed_files()
    files["tests/test_service.py"] = "from waxprep.core import calculate\n"
    root, base = _make_repo(tmp_path, files)
    _git(root, "mv", "src/waxprep/core.py", "src/waxprep/math_core.py")
    (root / "src/waxprep/service.py").write_text(
        "from waxprep.math_core import calculate\n", encoding="utf-8"
    )
    (root / "tests/test_service.py").write_text(
        "from waxprep.math_core import calculate\n", encoding="utf-8"
    )
    head = _commit(root, "rename Python module")
    report = build_impact_report(root, base, head)
    assert any(item.kind is ChangeKind.RENAMED for item in report.changes)
    assert {"waxprep.core", "waxprep.math_core"}.issubset(set(report.changed_python_modules))
    assert "tests.test_service" in report.affected_python_modules


def test_schema_or_contract_change_selects_contract_tests_and_sources(tmp_path: Path) -> None:
    root, base = _make_repo(tmp_path, _seed_files())
    (root / "contracts/schemas/result.schema.json").write_text(
        '{"title": "new"}\n', encoding="utf-8"
    )
    (root / "src/waxprep/contracts/result.py").write_text(
        "class Result:\n    value = 2\n", encoding="utf-8"
    )
    head = _commit(root, "change contract schema")
    report = build_impact_report(root, base, head)
    assert "contracts/schemas/result.schema.json" in report.affected_contracts
    assert "contracts/baseline/result.schema.json" in report.affected_contracts
    assert "tests/contract/test_schema.py" in report.candidate_tests
    assert VerificationMethod.CONTRACT_SCHEMA in report.verification_methods
    assert "src/waxprep/contracts/result.py" in report.affected_contracts


def test_configuration_workflow_documentation_and_schema_labels(tmp_path: Path) -> None:
    registry = default_registry()
    expected = {
        "src/waxprep/config.py": FileCategory.CONFIGURATION,
        ".github/workflows/quality.yml": FileCategory.WORKFLOW,
        "docs/guide.md": FileCategory.DOCUMENTATION,
        "contracts/schemas/x.json": FileCategory.SCHEMA,
    }
    for path, category in expected.items():
        assert category in registry.categories_for(path)


def test_commit_validation_rejects_short_noncommit_and_mismatch(tmp_path: Path) -> None:
    root, commit = _make_repo(tmp_path, {"README.md": "x\n"})
    with pytest.raises(ImpactAnalysisError, match="full 40- or 64-character"):
        build_impact_report(root, "abc", commit)
    with pytest.raises(ImpactAnalysisError, match="could not resolve"):
        _resolve_commit(root, "0" * 40)
    assert _resolve_commit(root, commit.upper()) == commit

    import waxprep.ci.impact as impact

    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(impact, "_git", lambda *args, **kwargs: b"not-a-commit\n")
        with pytest.raises(ImpactAnalysisError, match="invalid commit ID"):
            _resolve_commit(root, commit)
        monkeypatch.setattr(impact, "_git", lambda *args, **kwargs: b"0" * 40 + b"\n")
        with pytest.raises(ImpactAnalysisError, match="same full commit"):
            _resolve_commit(root, commit)


def test_git_command_failures_are_bounded_and_reported(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import waxprep.ci.impact as impact

    def timeout(*args: Any, **kwargs: Any) -> Any:
        raise subprocess.TimeoutExpired("git", 60)

    monkeypatch.setattr(impact.subprocess, "run", timeout)
    with pytest.raises(ImpactAnalysisError, match="timed out"):
        impact._git(tmp_path, ("diff",))

    def failed(*args: Any, **kwargs: Any) -> Any:
        raise subprocess.CalledProcessError(2, "git diff", stderr=b"bad base")

    monkeypatch.setattr(impact.subprocess, "run", failed)
    with pytest.raises(ImpactAnalysisError, match="bad base"):
        impact._git(tmp_path, ("diff",))

    def absent(*args: Any, **kwargs: Any) -> Any:
        raise FileNotFoundError("git")

    monkeypatch.setattr(impact.subprocess, "run", absent)
    with pytest.raises(ImpactAnalysisError, match="cannot run git"):
        impact._git(tmp_path, ("diff",))


def test_diff_parser_handles_all_git_status_shapes() -> None:
    result = _parse_diff(
        b"A\0new\0M\0modified\0D\0deleted\0T\0typed\0U\0conflict\0"
        b"R087\0old name\0new name\0C100\0source\0copy\0X\0unknown\0"
    )
    assert [item.kind for item in result] == [
        ChangeKind.ADDED,
        ChangeKind.MODIFIED,
        ChangeKind.DELETED,
        ChangeKind.TYPE_CHANGED,
        ChangeKind.UNMERGED,
        ChangeKind.RENAMED,
        ChangeKind.COPIED,
        ChangeKind.UNKNOWN,
    ]
    assert result[5].similarity == 87
    assert result[6].similarity == 100
    assert _parse_diff(b"") == ()
    assert _parse_diff(b"M\0line\nname\0")[0].new_path == "line\nname"
    assert _parse_diff(b"M\0path")[0].new_path == "path"
    assert _parse_diff(b"R\0old\0new")[0].similarity is None


@pytest.mark.parametrize(
    "raw, message",
    [
        (b"Rabc\0old\0new\0", "similarity"),
        (b"R101\0old\0new\0", "similarity"),
        (b"R100\0old\0", "truncated"),
        (b"R\0old\0", "truncated"),
        (b"\0path\0", "empty status"),
        (b"M\0", "truncated"),
        (b"M\0\0", "empty path"),
        (b"R100\0old\0\0", "empty path"),
        (b"\xff\0path\0", "non-ASCII"),
        (b"M100\0path\0", "suffix"),
    ],
)
def test_diff_parser_rejects_malformed_records(raw: bytes, message: str) -> None:
    with pytest.raises(ImpactAnalysisError, match=message):
        _parse_diff(raw)


def test_tree_reader_preserves_paths_and_rejects_malformed_data(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import waxprep.ci.impact as impact

    oid = "a" * 40
    monkeypatch.setattr(
        impact, "_git", lambda *args, **kwargs: f"100644 blob {oid}\tfile name.py\0".encode()
    )
    assert _read_tree(tmp_path, oid)["file name.py"].object_id == oid
    monkeypatch.setattr(impact, "_git", lambda *args, **kwargs: b"broken\0")
    with pytest.raises(ImpactAnalysisError, match="malformed"):
        _read_tree(tmp_path, oid)
    good_entry = f"100644 blob {oid}\tduplicate\0".encode()
    monkeypatch.setattr(impact, "_git", lambda *args, **kwargs: good_entry + good_entry)
    with pytest.raises(ImpactAnalysisError, match="duplicate path"):
        _read_tree(tmp_path, oid)
    monkeypatch.setattr(
        impact,
        "_git",
        lambda *args, **kwargs: b"100644 bl\xffb " + b"a" * 40 + b"\tduplicate\0",
    )
    with pytest.raises(ImpactAnalysisError, match="non-ASCII"):
        _read_tree(tmp_path, oid)


def test_blob_batch_reader_validates_empty_valid_and_corrupt_frames(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import waxprep.ci.impact as impact

    assert _read_blobs(tmp_path, ()) == {}
    oid = "a" * 40
    entry = _TreeEntry("100644", oid, "blob", "x.py")
    monkeypatch.setattr(impact, "_git", lambda *args, **kwargs: oid.encode() + b" blob 3\nabc\n")
    assert _read_blobs(tmp_path, (entry,))[oid] == b"abc"
    for output, message in (
        (b"", "truncated object header"),
        (b"bad\n", "did not return blob"),
        (b"b" * 40 + b" blob 1\nx\n", "unexpected object identity"),
        (oid.encode() + b" blob nope\nx\n", "invalid object header"),
        (oid.encode() + b" blob 5\nx\n", "truncated blob body"),
        (oid.encode() + b" blob 1\nx\nextra", "unexpected trailing"),
    ):
        monkeypatch.setattr(impact, "_git", lambda *args, data=output, **kwargs: data)
        with pytest.raises(ImpactAnalysisError, match=message):
            _read_blobs(tmp_path, (entry,))


def test_snapshot_reads_only_python_and_explicitly_relevant_blobs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import waxprep.ci.impact as impact

    py = _TreeEntry("100644", "a" * 40, "blob", "src/a.py")
    text = _TreeEntry("100644", "b" * 40, "blob", "README.md")
    other = _TreeEntry("100644", "c" * 40, "blob", "large.bin")
    monkeypatch.setattr(
        impact,
        "_read_blobs",
        lambda root, entries: {py.object_id: b"", text.object_id: b""},
    )
    result = _snapshot(tmp_path, {x.path: x for x in (py, text, other)}, {"README.md"})
    assert set(result.blobs) == {py.object_id, text.object_id}


def test_classifier_unknown_and_missing_paths_are_explicit() -> None:
    from waxprep.ci.impact import _classify_path

    missing = _TreeSnapshot({}, {})
    assert _classify_path("ghost.txt", missing, default_registry(), default_policy()) is None
    entry = _TreeEntry("100644", "oid", "blob", "ghost.zzz")
    unknown = _TreeSnapshot({entry.path: entry}, {entry.object_id: b"?"})
    classified = _classify_path("ghost.zzz", unknown, default_registry(), default_policy())
    assert classified is not None
    assert classified.disposition is Disposition.UNCLASSIFIED
    assert FileCategory.UNCLASSIFIED in classified.categories


def test_module_mapping_and_relative_import_resolution_boundaries() -> None:
    assert _module_name("src/waxprep/feature.py") == "waxprep.feature"
    assert _module_name("tests/unit/__init__.py") == "tests.unit"
    assert _module_name("__init__.py") is None
    assert _module_name("tests/bad-name.py") is None
    assert _module_name("README.md") is None
    assert (
        _resolve_relative("waxprep.pkg", "src/waxprep/pkg/__init__.py", 1, "child")
        == "waxprep.pkg.child"
    )
    assert _resolve_relative("waxprep.pkg", "__init__.py", 1, "child") == "waxprep.pkg.child"
    assert (
        _resolve_relative("waxprep.pkg.module", "src/waxprep/pkg/module.py", 1, "child")
        == "waxprep.pkg.child"
    )
    assert (
        _resolve_relative("waxprep.pkg.module", "src/waxprep/pkg/module.py", 2, "child")
        == "waxprep.child"
    )
    assert _resolve_relative("waxprep.module", "src/waxprep/module.py", 2, None) is None
    assert _resolve_relative("module", "module.py", 1, "child") is None
    assert _call_name(ast.parse("obj.method()", mode="eval").body.func) == "obj.method"
    assert _call_name(ast.parse("factory().method()", mode="eval").body.func) is None
    assert _call_name(ast.Constant("not a call target")) is None


def test_import_graph_resolves_internal_and_relative_edges_and_flags_gaps() -> None:
    sources = {
        "waxprep": _ModuleInfo("waxprep", "src/waxprep/__init__.py"),
        "waxprep.core": _ModuleInfo("waxprep.core", "src/waxprep/core.py"),
        "waxprep.pkg": _ModuleInfo("waxprep.pkg", "src/waxprep/pkg/__init__.py"),
        "waxprep.pkg.client": _ModuleInfo("waxprep.pkg.client", "src/waxprep/pkg/client.py"),
        "tests.test_client": _ModuleInfo("tests.test_client", "tests/test_client.py"),
    }
    contents = {
        "src/waxprep/__init__.py": "import waxprep.core\n",
        "src/waxprep/core.py": "VALUE = 1\n",
        "src/waxprep/pkg/__init__.py": '"""Package."""\n',
        "src/waxprep/pkg/client.py": "from . import service\n",
        "tests/test_client.py": "from waxprep.pkg.client import run\n",
    }
    entries: dict[str, _TreeEntry] = {}
    blobs: dict[str, bytes] = {}
    for index, info in enumerate(sources.values()):
        oid = f"{index:040x}"
        entries[info.path] = _TreeEntry("100644", oid, "blob", info.path)
        blobs[oid] = contents[info.path].encode()
    # The imported sibling is present in the tree and should be discovered from its path.
    entries["src/waxprep/pkg/service.py"] = _TreeEntry(
        "100644", "f" * 40, "blob", "src/waxprep/pkg/service.py"
    )
    blobs["f" * 40] = b"def run() -> None: ...\n"
    graph = _import_graph(_TreeSnapshot(entries, blobs))
    assert "waxprep.core" in graph.edges["waxprep"]
    assert "waxprep.pkg.service" in graph.edges["waxprep.pkg.client"]
    assert "waxprep.pkg.client" in graph.edges["tests.test_client"]
    assert not graph.unresolved
    package_init = _TreeSnapshot(
        {
            "src/waxprep/pkg/__init__.py": _TreeEntry(
                "100644", "0" * 40, "blob", "src/waxprep/pkg/__init__.py"
            ),
            "src/waxprep/pkg/client.py": _TreeEntry(
                "100644", "3" * 40, "blob", "src/waxprep/pkg/client.py"
            ),
        },
        {"0" * 40: b"from . import client\n", "3" * 40: b"VALUE = 1\n"},
    )
    assert "waxprep.pkg.client" in _import_graph(package_init).edges["waxprep.pkg"]
    bad_relative = _TreeSnapshot(
        {"src/waxprep/module.py": _TreeEntry("100644", "1" * 40, "blob", "src/waxprep/module.py")},
        {"1" * 40: b"from .... import outside\n"},
    )
    assert any("escapes its package" in item for item in _import_graph(bad_relative).unresolved)
    star_import = _TreeSnapshot(
        {"src/waxprep/module.py": _TreeEntry("100644", "2" * 40, "blob", "src/waxprep/module.py")},
        {"2" * 40: b"from waxprep import *\n"},
    )
    assert _import_graph(star_import).edges["waxprep.module"] == frozenset({"waxprep.module"})


def test_import_graph_resolves_aliased_dynamic_imports_and_reports_unknown_targets() -> None:
    sources = {
        "src/waxprep/target.py": b"VALUE = 1\n",
        "src/waxprep/module_alias.py": (
            b"import importlib as loader\n"
            b"import os\n"
            b"from importlib import util\n"
            b"loader.import_module('waxprep.target')\n"
            b"loader.import_module(dynamic_name)\n"
        ),
        "src/waxprep/function_alias.py": (
            b"from importlib import import_module as load\n"
            b"load('waxprep.target')\n"
            b"load(dynamic_name)\n"
        ),
    }
    entries: dict[str, _TreeEntry] = {}
    blobs: dict[str, bytes] = {}
    for index, (path, content) in enumerate(sources.items()):
        oid = f"{index:040x}"
        entries[path] = _TreeEntry("100644", oid, "blob", path)
        blobs[oid] = content

    graph = _import_graph(_TreeSnapshot(entries, blobs))

    assert "waxprep.target" in graph.edges["waxprep.module_alias"]
    assert "waxprep.target" in graph.edges["waxprep.function_alias"]
    assert any(
        "src/waxprep/module_alias.py:5: dynamic import target is not a literal string" == item
        for item in graph.unresolved
    )
    assert any(
        "src/waxprep/function_alias.py:3: dynamic import target is not a literal string" == item
        for item in graph.unresolved
    )


def test_parameter_annotation_dynamic_import_impacts_importer_and_candidate_test(
    tmp_path: Path,
) -> None:
    root, base = _make_repo(
        tmp_path,
        {
            "src/waxprep/target.py": "class Target:\n    pass\n",
            "src/waxprep/annotation_loader.py": (
                "from importlib import import_module as load\n"
                "def use_target(value: load('waxprep.target').Target) -> None:\n"
                "    pass\n"
            ),
            "tests/test_annotation_loader.py": (
                "from waxprep.annotation_loader import use_target\n"
                "def test_use_target():\n"
                "    assert use_target is not None\n"
            ),
        },
    )
    target = root / "src/waxprep/target.py"
    target.write_text("class Target:\n    changed = True\n", encoding="utf-8")
    head = _commit(root, "change target loaded by a parameter annotation")

    report = build_impact_report(root, base, head)

    assert report.analysis_complete is True
    assert {"waxprep.annotation_loader", "tests.test_annotation_loader"}.issubset(
        report.affected_python_modules
    )
    assert "tests/test_annotation_loader.py" in report.candidate_tests


def test_parameter_annotations_cover_all_argument_kinds_and_async_functions() -> None:
    source = b"""from importlib import import_module as load

def positional_only(value: load(target_name), /):
    pass

def positional_or_keyword(value: load(target_name)):
    pass

def variadic(*values: load(target_name)):
    pass

def keyword_only(*, value: load(target_name)):
    pass

def keyword_variadic(**values: load(target_name)):
    pass

async def asynchronous(value: load(target_name)):
    pass
"""
    path = "src/waxprep/parameter_annotations.py"
    entry = _TreeEntry("100644", "a" * 40, "blob", path)

    graph = _import_graph(_TreeSnapshot({path: entry}, {entry.object_id: source}))

    diagnostics = {
        item for item in graph.unresolved if "dynamic import target is not a literal string" in item
    }
    assert diagnostics == {
        f"{path}:{line}: dynamic import target is not a literal string"
        for line in (3, 6, 9, 12, 15, 18)
    }


def test_shadowed_import_alias_parameters_are_not_dynamic_imports(tmp_path: Path) -> None:
    root, base = _make_repo(
        tmp_path,
        _seed_files()
        | {
            "src/waxprep/shadowed.py": (
                "import importlib as loader\n"
                "from importlib import import_module as load\n"
                "def ordinary(load, loader):\n"
                "    load(module_name)\n"
                "    loader.import_module(module_name)\n"
            )
        },
    )
    shadowed = root / "src/waxprep/shadowed.py"
    shadowed.write_text(shadowed.read_text(encoding="utf-8") + "# reviewed\n", encoding="utf-8")
    head = _commit(root, "change module with shadowed alias parameters")

    report = build_impact_report(root, base, head)

    assert report.analysis_complete is True
    assert not report.relevant_unresolved_dependencies


def test_reassigned_import_alias_is_not_misread_as_dynamic_import(tmp_path: Path) -> None:
    root, base = _make_repo(
        tmp_path,
        _seed_files()
        | {
            "src/waxprep/reassigned.py": (
                "from importlib import import_module as load\n"
                "def ordinary():\n"
                "    load = local_loader\n"
                "    load(module_name)\n"
            )
        },
    )
    path = root / "src/waxprep/reassigned.py"
    path.write_text(path.read_text(encoding="utf-8") + "# changed\n", encoding="utf-8")
    head = _commit(root, "change module with reassigned alias")

    report = build_impact_report(root, base, head)

    assert report.analysis_complete is True
    assert not report.relevant_unresolved_dependencies


def test_nested_function_resolves_outer_dynamic_import_alias(tmp_path: Path) -> None:
    root, base = _make_repo(
        tmp_path,
        {
            "src/waxprep/target.py": "VALUE = 1\n",
            "src/waxprep/nested_loader.py": (
                "from importlib import import_module as load\n"
                "def outer():\n"
                "    def inner():\n"
                "        return load('waxprep.target')\n"
                "    return inner()\n"
            ),
            "tests/test_nested_loader.py": (
                "from waxprep.nested_loader import outer\ndef test_outer():\n    assert outer()\n"
            ),
        },
    )
    target = root / "src/waxprep/target.py"
    target.write_text("VALUE = 2\n", encoding="utf-8")
    head = _commit(root, "change target loaded in nested function")

    report = build_impact_report(root, base, head)

    assert report.analysis_complete is True
    assert {"waxprep.nested_loader", "tests.test_nested_loader"}.issubset(
        report.affected_python_modules
    )
    assert "tests/test_nested_loader.py" in report.candidate_tests


def test_dynamic_alias_scope_resolution_handles_python_binding_forms() -> None:
    source = b"""from importlib import import_module as load
import importlib as loader
import importlib.util as util
import importlib.util
from os import path as os_path
importlib.import_module("waxprep.target")

@load("waxprep.target")
def decorated(value=load("waxprep.target"), *args, required, option=load(module_name), **kwargs) -> object:
    return load("waxprep.target")

async def asynchronous(value=load(module_name)):
    return value

class UsesAliases(load("waxprep.target"), metaclass=load(factory())):
    def shadowed(self, load):
        return load(module_name)
    def inherited(self):
        return loader.import_module(module_name)
    def unusual(self):
        return factory().import_module(module_name)

def outer():
    from importlib import import_module as inner_load
    def inner():
        nonlocal inner_load
        return inner_load(module_name)
    return inner

def global_reference():
    global load
    return load(module_name)

lambda_value = lambda value=load(module_name): load(module_name)
required_keyword_lambda = lambda *, required: load(module_name)
ordinary_attribute = object.method()
builtin_value = __import__(module_name)
def shadowed_builtin(__import__):
    return __import__(module_name)
__import__ = ordinary_loader
def global_builtin_shadow():
    global __import__
    return __import__(module_name)
"""
    entries = {
        "src/waxprep/module.py": _TreeEntry("100644", "1" * 40, "blob", "src/waxprep/module.py"),
        "src/waxprep/target.py": _TreeEntry("100644", "2" * 40, "blob", "src/waxprep/target.py"),
        "src/waxprep/builtin.py": _TreeEntry("100644", "3" * 40, "blob", "src/waxprep/builtin.py"),
    }
    graph = _import_graph(
        _TreeSnapshot(
            entries,
            {
                "1" * 40: source,
                "2" * 40: b"VALUE = 1\n",
                "3" * 40: b"def builtin(): return __import__(module_name)\n",
            },
        )
    )

    assert "waxprep.target" in graph.edges["waxprep.module"]
    diagnostics = [
        item for item in graph.unresolved if "dynamic import target is not a literal" in item
    ]
    assert len(diagnostics) == 9
    assert not any(
        ":17: dynamic import target is not a literal string" in item for item in diagnostics
    )


def test_comprehension_target_shadows_alias_only_inside_comprehension() -> None:
    source = b"""from importlib import import_module as load
def collect(values):
    [load(module_name) for load in values]
    return [load("waxprep.target") for value in values]
set_value = {load("waxprep.target") for value in values}
generator_value = (load("waxprep.target") for value in values)
mapping = {load("waxprep.target"): load("waxprep.target") for value in values}
nested = [load("waxprep.target") for outer in values for inner in load("waxprep.target") if load("waxprep.target")]
"""
    entries = {
        "src/waxprep/module.py": _TreeEntry("100644", "1" * 40, "blob", "src/waxprep/module.py"),
        "src/waxprep/target.py": _TreeEntry("100644", "2" * 40, "blob", "src/waxprep/target.py"),
    }

    graph = _import_graph(_TreeSnapshot(entries, {"1" * 40: source, "2" * 40: b"VALUE = 1\n"}))

    assert "waxprep.target" in graph.edges["waxprep.module"]
    assert not graph.unresolved


def test_empty_comprehension_helpers_are_safe() -> None:
    collector = _ScopeBindingCollector()
    collector.visit(ast.parse("[value for value in ()]"))
    visitor = _DynamicCallScopeVisitor(ast.parse(""))
    visitor._visit_comprehension([], ())


def test_nonlocal_binding_without_an_enclosing_function_is_conservative() -> None:
    module = _ImportBindingScope(
        parent=None,
        kind="module",
        dynamic_aliases={},
        local_names=frozenset(),
        global_names=frozenset(),
        nonlocal_names=frozenset({"load", "__import__"}),
    )
    class_scope = _ImportBindingScope(
        parent=module,
        kind="class",
        dynamic_aliases={},
        local_names=frozenset(),
        global_names=frozenset(),
        nonlocal_names=frozenset({"load", "__import__"}),
    )

    assert _resolve_dynamic_alias(class_scope, "load") is None
    assert _scope_binds_name(class_scope, "__import__") is False


def test_global_alias_reference_resolves_module_import_binding() -> None:
    sources = {
        "src/waxprep/module.py": (
            b"from importlib import import_module as load\n"
            b"def call():\n"
            b"    global load\n"
            b"    return load(module_name)\n"
        )
    }
    entries: dict[str, _TreeEntry] = {}
    blobs: dict[str, bytes] = {}
    path, content = next(iter(sources.items()))
    entries[path] = _TreeEntry("100644", "a" * 40, "blob", path)
    blobs["a" * 40] = content

    graph = _import_graph(_TreeSnapshot(entries, blobs))

    assert any("dynamic import target is not a literal string" in item for item in graph.unresolved)


def test_changed_target_includes_importlib_module_alias_dependents(tmp_path: Path) -> None:
    root, base = _make_repo(
        tmp_path,
        {
            "src/waxprep/target.py": "VALUE = 1\n",
            "src/waxprep/alias_loader.py": (
                "import importlib as loader\n"
                "def load_target():\n"
                "    return loader.import_module('waxprep.target')\n"
            ),
            "tests/test_alias_loader.py": (
                "from waxprep.alias_loader import load_target\n"
                "def test_load_target():\n"
                "    assert load_target()\n"
            ),
        },
    )
    (root / "src/waxprep/target.py").write_text("VALUE = 2\n", encoding="utf-8")
    head = _commit(root, "change target reached by aliased dynamic import")

    report = build_impact_report(root, base, head)

    assert report.analysis_complete is True
    assert {"waxprep.alias_loader", "tests.test_alias_loader"}.issubset(
        report.affected_python_modules
    )
    assert "tests/test_alias_loader.py" in report.candidate_tests


@pytest.mark.parametrize(
    ("source", "diagnostic_line"),
    [
        ("import importlib as loader\nloader.import_module(module_name)\n", 2),
        ("from importlib import import_module as load\nload(module_name)\n", 2),
    ],
)
def test_changed_aliased_dynamic_import_with_unknown_target_is_incomplete(
    source: str, diagnostic_line: int, tmp_path: Path
) -> None:
    root, base = _make_repo(tmp_path, _seed_files())
    alias_path = root / "src/waxprep/alias_loader.py"
    alias_path.write_text(source, encoding="utf-8")
    head = _commit(root, "add aliased dynamic import")

    report = build_impact_report(root, base, head)

    assert report.analysis_complete is False
    assert any(
        f"src/waxprep/alias_loader.py:{diagnostic_line}: dynamic import target is not a literal string"
        == item
        for item in report.relevant_unresolved_dependencies
    )


def test_import_graph_handles_an_empty_absolute_import_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import waxprep.ci.impact as impact

    tree = ast.Module(
        body=[ast.ImportFrom(module="", names=[], level=0, lineno=1, col_offset=0)],
        type_ignores=[],
    )
    monkeypatch.setattr(impact.ast, "parse", lambda *args, **kwargs: tree)
    entry = _TreeEntry("100644", "1" * 40, "blob", "src/waxprep/module.py")
    graph = _import_graph(_TreeSnapshot({entry.path: entry}, {entry.object_id: b"ignored"}))
    assert graph.edges["waxprep.module"] == frozenset()


def test_import_graph_reports_parse_errors_dynamic_imports_and_collisions() -> None:
    sources = {
        "src/waxprep/__init__.py": b"\xff",
        "src/waxprep/bad.py": b"def broken(:\n",
        "src/waxprep/dynamic.py": b"import importlib\nimportlib.import_module(name)\n",
        "src/waxprep/missing.py": b"import waxprep.not_here\n",
        "src/waxprep/tool.py": b"from importlib import import_module\nimport_module('waxprep.missing')\n",
    }
    entries: dict[str, _TreeEntry] = {}
    blobs: dict[str, bytes] = {}
    for index, (path, content) in enumerate(sources.items()):
        oid = f"{index:040x}"
        entries[path] = _TreeEntry("100644", oid, "blob", path)
        blobs[oid] = content
    graph = _import_graph(_TreeSnapshot(entries, blobs))
    assert any(
        "cannot parse Python source (UnicodeDecodeError)" in item for item in graph.unresolved
    )
    assert any("cannot parse Python source (SyntaxError)" in item for item in graph.unresolved)
    assert any("dynamic import target is not a literal" in item for item in graph.unresolved)
    assert any("unresolved project import waxprep.not_here" in item for item in graph.unresolved)

    collision_entries = {
        "src/waxprep/x.py": _TreeEntry("100644", "a" * 40, "blob", "src/waxprep/x.py"),
        "src/waxprep/x/__init__.py": _TreeEntry(
            "100644", "b" * 40, "blob", "src/waxprep/x/__init__.py"
        ),
    }
    collision_blobs = {"a" * 40: b"X = 1\n", "b" * 40: b"X = 2\n"}
    collisions = _import_graph(_TreeSnapshot(collision_entries, collision_blobs))
    assert any("collides" in item for item in collisions.unresolved)

    odd_path = _TreeSnapshot(
        {
            "src/waxprep/bad-name.py": _TreeEntry(
                "100644", "c" * 40, "blob", "src/waxprep/bad-name.py"
            )
        },
        {"c" * 40: b"VALUE = 1\n"},
    )
    assert any("cannot map source path" in item for item in _import_graph(odd_path).unresolved)
    missing_blob = _TreeSnapshot(
        {
            "src/waxprep/no_blob.py": _TreeEntry(
                "100644", "d" * 40, "blob", "src/waxprep/no_blob.py"
            )
        },
        {},
    )
    assert any(
        "source blob was not available" in item for item in _import_graph(missing_blob).unresolved
    )
    non_python = _TreeSnapshot(
        {
            "src/waxprep/not_python.py": _TreeEntry(
                "100644", "e" * 40, "tree", "src/waxprep/not_python.py"
            )
        },
        {},
    )
    assert _import_graph(non_python).modules == {}


def test_graph_helpers_union_dependencies_and_close_reverse_edges() -> None:
    first = _ImportGraph(
        {"a": _ModuleInfo("a", "src/a.py"), "b": _ModuleInfo("b", "src/b.py")},
        {"a": frozenset({"b"})},
        (),
    )
    second = _ImportGraph(
        {"b": _ModuleInfo("b", "src/b.py"), "c": _ModuleInfo("c", "src/c.py")},
        {"c": frozenset({"b"})},
        (),
    )
    edges, modules = _combine_graphs(first, second)
    assert edges == {"a": frozenset({"b"}), "c": frozenset({"b"})}
    assert set(modules) == {"a", "b", "c"}
    assert _reverse_closure({"b"}, edges) == {"a", "b", "c"}
    assert _reverse_closure((), edges) == set()
    assert _reverse_closure({"missing"}, edges) == {"missing"}


def test_cli_writes_successful_report_and_fails_on_incomplete_analysis(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from waxprep.ci.cli import main

    root, base = _make_repo(tmp_path, {"README.md": "base\n"})
    (root / "README.md").write_text("head\n", encoding="utf-8")
    head = _commit(root, "docs change")
    output = tmp_path / "out" / "impact.json"
    assert (
        main([
            "impact",
            "--root",
            str(root),
            "--base",
            base,
            "--head",
            head,
            "--output",
            str(output),
        ])
        == 0
    )
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["base_commit"] == base
    assert report["repository_wide_deterministic_checks_required"] is True
    assert "changed-line coverage alone: insufficient" in capsys.readouterr().out

    (root / "mystery.zzz").write_text("x\n", encoding="utf-8")
    incomplete = _commit(root, "unknown change")
    assert main(["impact", "--root", str(root), "--base", head, "--head", incomplete]) == 1
    assert "incomplete" in capsys.readouterr().err

    (root / "src/waxprep").mkdir(parents=True)
    (root / "src/waxprep/dynamic.py").write_text(
        "import importlib\nimportlib.import_module(name)\n", encoding="utf-8"
    )
    dynamic_head = _commit(root, "add dynamic import")
    report = build_impact_report(root, incomplete, dynamic_head)
    assert report.analysis_complete is False
    assert "unresolved imports/dynamic dependencies" in "\\n".join(report.summary_lines())
    assert "dynamic import target is not a literal" in "\\n".join(report.unresolved_dependencies)
    assert main(["impact", "--root", str(root), "--base", incomplete, "--head", dynamic_head]) == 1
    assert "incomplete" in capsys.readouterr().err

    assert main(["impact", "--root", str(root), "--base", "short", "--head", incomplete]) == 1
    assert "full 40- or 64-character" in capsys.readouterr().err


def test_report_writer_is_stable_and_creates_parent(tmp_path: Path) -> None:
    root, commit = _make_repo(tmp_path, {"README.md": "unchanged\n"})
    report = build_impact_report(root, commit, commit)
    output = write_impact_report(report, tmp_path / "nested" / "impact.json")
    first = output.read_text(encoding="utf-8")
    assert first.endswith("\n")
    assert json.loads(first)["impact_report_version"] == "1"
    write_impact_report(report, output)
    assert output.read_text(encoding="utf-8") == first


def test_classification_categories_are_additive_and_deduplicated() -> None:
    registry = ClassifierRegistry((
        ClassificationRule(
            "one", ("*.py",), (), categories=(FileCategory.PYTHON, FileCategory.CONTRACT)
        ),
        ClassificationRule(
            "two", ("*.py",), (), categories=(FileCategory.CONTRACT, FileCategory.SCHEMA)
        ),
    ))
    assert registry.categories_for("module.py") == (
        FileCategory.PYTHON,
        FileCategory.CONTRACT,
        FileCategory.SCHEMA,
    )


def test_add_import_target_handles_empty_known_prefixes_and_external_names() -> None:
    from waxprep.ci.impact import _add_import_target

    edges: set[str] = set()
    unresolved: set[str] = set()
    _add_import_target("", "empty", frozenset(), frozenset(), edges, unresolved)
    _add_import_target(
        "waxprep",
        "package",
        frozenset({"waxprep.child"}),
        frozenset({"waxprep"}),
        edges,
        unresolved,
    )
    _add_import_target(
        "third_party",
        "external",
        frozenset({"waxprep.child"}),
        frozenset({"waxprep"}),
        edges,
        unresolved,
    )
    _add_import_target(
        "waxprep.missing",
        "internal",
        frozenset({"waxprep.child"}),
        frozenset({"waxprep"}),
        edges,
        unresolved,
        missing_is_error=False,
    )
    _add_import_target(
        "waxprep.missing",
        "internal",
        frozenset({"waxprep.child"}),
        frozenset({"waxprep"}),
        edges,
        unresolved,
    )
    assert edges == {"waxprep.child"}
    assert unresolved == {"internal: unresolved project import waxprep.missing"}

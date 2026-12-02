"""Changed-file classification and conservative Python dependency impact analysis.

The report is a review and test-selection aid. It never replaces the repository-wide
checks or claims that static imports describe every runtime dependency.
"""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
from collections import defaultdict, deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from waxprep.ci.inventory import (
    CLASSIFIER_VERSION,
    POLICY_VERSION,
    ClassifierRegistry,
    Disposition,
    FileCategory,
    FileKind,
    InventoryPolicy,
    VerificationMethod,
    classify,
    default_policy,
    default_registry,
    detect_kind_from_bytes,
)

IMPACT_REPORT_VERSION = "1"
_GIT_TIMEOUT_SECONDS = 60
_GIT_SHA = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})\Z")
_PYTHON_SUFFIX = ".py"
_EMPTY_DIFF_FIELD = b""
_PACKAGE_INIT_STEM = "__init__"
_WILDCARD_IMPORT = "*"


class ImpactAnalysisError(RuntimeError):
    """Raised when Git cannot provide an authoritative revision comparison."""


class ChangeKind(StrEnum):
    """Change types reported by Git's name-status diff."""

    ADDED = "added"
    MODIFIED = "modified"
    DELETED = "deleted"
    RENAMED = "renamed"
    COPIED = "copied"
    TYPE_CHANGED = "type-changed"
    UNMERGED = "unmerged"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class PathClassification:
    """Classification of one path as it exists in one compared tree."""

    path: str
    kind: FileKind
    categories: tuple[FileCategory, ...]
    methods: tuple[VerificationMethod, ...]
    disposition: Disposition
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "kind": self.kind.value,
            "categories": [category.value for category in self.categories],
            "verification_methods": [method.value for method in self.methods],
            "disposition": self.disposition.value,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class FileChange:
    """One Git change, keeping both paths for a rename or copy."""

    kind: ChangeKind
    old_path: str | None
    new_path: str | None
    similarity: int | None
    before: PathClassification | None
    after: PathClassification | None
    raw_status: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.kind.value,
            "git_status": self.raw_status,
            "similarity_percent": self.similarity,
            "old_path": self.old_path,
            "new_path": self.new_path,
            "before": self.before.to_dict() if self.before is not None else None,
            "after": self.after.to_dict() if self.after is not None else None,
        }


@dataclass(frozen=True)
class ImpactReport:
    """Deterministic report tied to the exact base and head commits."""

    base_commit: str
    head_commit: str
    changes: tuple[FileChange, ...]
    changed_python_modules: tuple[str, ...]
    affected_python_modules: tuple[str, ...]
    affected_contracts: tuple[str, ...]
    candidate_tests: tuple[str, ...]
    verification_methods: tuple[VerificationMethod, ...]
    unresolved_dependencies: tuple[str, ...]
    relevant_unresolved_dependencies: tuple[str, ...]
    analysis_complete: bool
    full_suite_required: bool
    changed_line_coverage_sufficient: bool
    limitations: tuple[str, ...]

    @property
    def unclassified_paths(self) -> tuple[str, ...]:
        """Return changed paths that lack a semantic or reviewed classification."""
        paths: set[str] = set()
        for change in self.changes:
            for record in (change.before, change.after):
                if record is not None and record.disposition is Disposition.UNCLASSIFIED:
                    paths.add(record.path)
        return tuple(sorted(paths))

    def to_dict(self) -> dict[str, Any]:
        return {
            "impact_report_version": IMPACT_REPORT_VERSION,
            "classifier_version": CLASSIFIER_VERSION,
            "policy_version": POLICY_VERSION,
            "base_commit": self.base_commit,
            "head_commit": self.head_commit,
            "changes": [change.to_dict() for change in self.changes],
            "changed_python_modules": list(self.changed_python_modules),
            "affected_python_modules": list(self.affected_python_modules),
            "affected_contracts": list(self.affected_contracts),
            "candidate_tests": list(self.candidate_tests),
            "verification_methods": [method.value for method in self.verification_methods],
            "unresolved_dependencies": list(self.unresolved_dependencies),
            "relevant_unresolved_dependencies": list(self.relevant_unresolved_dependencies),
            "unclassified_paths": list(self.unclassified_paths),
            "analysis_complete": self.analysis_complete,
            "repository_wide_deterministic_checks_required": self.full_suite_required,
            "changed_line_coverage_is_sufficient": self.changed_line_coverage_sufficient,
            "limitations": list(self.limitations),
        }

    def summary_lines(self) -> tuple[str, ...]:
        """Return a concise human-readable summary without hiding limitations."""
        lines = [
            f"Changed-code impact: {self.base_commit[:12]}..{self.head_commit[:12]}",
            f"  changed files: {len(self.changes)}",
            f"  changed Python modules: {len(self.changed_python_modules)}",
            f"  affected Python modules: {len(self.affected_python_modules)}",
            f"  affected contracts/schemas: {len(self.affected_contracts)}",
            f"  candidate tests: {len(self.candidate_tests)}",
            f"  analysis complete: {'yes' if self.analysis_complete else 'no'}",
            "  repository-wide deterministic checks: required",
            "  changed-line coverage alone: insufficient",
        ]
        if self.unclassified_paths:
            lines.append(f"  unclassified changed paths: {', '.join(self.unclassified_paths)}")
        if self.unresolved_dependencies:
            lines.append(
                f"  unresolved imports/dynamic dependencies: {len(self.unresolved_dependencies)}"
            )
            lines.append(
                f"    relevant to this change: {len(self.relevant_unresolved_dependencies)}"
            )
            lines.extend(f"    - {item}" for item in self.unresolved_dependencies)
        return tuple(lines)


@dataclass(frozen=True)
class _ChangePaths:
    kind: ChangeKind
    old_path: str | None
    new_path: str | None
    similarity: int | None
    raw_status: str


@dataclass(frozen=True)
class _TreeEntry:
    mode: str
    object_id: str
    object_type: str
    path: str


@dataclass(frozen=True)
class _TreeSnapshot:
    entries: Mapping[str, _TreeEntry]
    blobs: Mapping[str, bytes]


@dataclass(frozen=True)
class _ModuleInfo:
    name: str
    path: str


@dataclass(frozen=True)
class _ImportGraph:
    modules: Mapping[str, _ModuleInfo]
    edges: Mapping[str, frozenset[str]]
    unresolved: tuple[str, ...]


def _git(root: Path, arguments: Sequence[str], *, input_bytes: bytes | None = None) -> bytes:
    """Run one bounded Git command without invoking a shell."""
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *arguments],
            input=input_bytes,
            capture_output=True,
            check=True,
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as exc:
        raise ImpactAnalysisError(f"git command timed out after {_GIT_TIMEOUT_SECONDS}s") from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.decode("utf-8", errors="replace").strip() if exc.stderr else ""
        raise ImpactAnalysisError(
            f"git {arguments[0]} failed: {detail or 'non-zero exit'}"
        ) from exc
    except OSError as exc:
        raise ImpactAnalysisError(f"cannot run git: {exc}") from exc
    return result.stdout


def _resolve_commit(root: Path, revision: str) -> str:
    """Require a full object ID resolving to a commit, never a mutable ref."""
    if not _GIT_SHA.fullmatch(revision):
        raise ImpactAnalysisError("base and head must be full 40- or 64-character commit IDs")
    try:
        output = _git(root, ("rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}"))
    except ImpactAnalysisError as exc:
        raise ImpactAnalysisError(f"could not resolve commit {revision!r}: {exc}") from exc
    resolved = output.decode("ascii", errors="strict").strip().lower()
    if not _GIT_SHA.fullmatch(resolved):
        raise ImpactAnalysisError(f"git returned an invalid commit ID for {revision!r}")
    if resolved != revision.lower():
        raise ImpactAnalysisError(f"revision {revision!r} did not resolve to the same full commit")
    return resolved


def _parse_diff(output: bytes) -> tuple[_ChangePaths, ...]:
    """Parse ``git diff --name-status -z`` without assuming filenames are lines."""
    if not output:
        return ()
    fields = output.split(b"\0")
    # NUL-framing sentinel comparison, not conversational or user-text routing.
    # nosemgrep: semgrep.whd-001-fixed-string-comparison
    if fields[-1] == _EMPTY_DIFF_FIELD:
        fields.pop()
    parsed: list[_ChangePaths] = []
    index = 0
    while index < len(fields):
        try:
            raw = fields[index].decode("ascii", errors="strict")
        except UnicodeDecodeError as exc:
            raise ImpactAnalysisError("git diff returned a non-ASCII status token") from exc
        index += 1
        if not raw:
            raise ImpactAnalysisError("git diff returned an empty status token")
        code = raw[0]
        similarity_text = raw[1:]
        similarity = None
        old_path: str | None
        new_path: str | None
        if code in {"R", "C"}:
            if similarity_text:
                if not similarity_text.isdecimal():
                    raise ImpactAnalysisError(f"invalid Git similarity status {raw!r}")
                similarity = int(similarity_text)
                if not 0 <= similarity <= 100:
                    raise ImpactAnalysisError(f"invalid Git similarity status {raw!r}")
            if index + 1 >= len(fields):
                raise ImpactAnalysisError(f"truncated Git rename/copy record {raw!r}")
            old_path = os.fsdecode(fields[index])
            new_path = os.fsdecode(fields[index + 1])
            index += 2
            if not old_path or not new_path:
                raise ImpactAnalysisError(f"empty path in Git rename/copy record {raw!r}")
            kind = ChangeKind.RENAMED if code == "R" else ChangeKind.COPIED
        else:
            if similarity_text:
                raise ImpactAnalysisError(f"unexpected suffix in Git status {raw!r}")
            if index >= len(fields):
                raise ImpactAnalysisError(f"truncated Git file record {raw!r}")
            path = os.fsdecode(fields[index])
            index += 1
            if not path:
                raise ImpactAnalysisError(f"empty path in Git file record {raw!r}")
            old_path = None if code == "A" else path
            new_path = None if code == "D" else path
            kind = {
                "A": ChangeKind.ADDED,
                "M": ChangeKind.MODIFIED,
                "D": ChangeKind.DELETED,
                "T": ChangeKind.TYPE_CHANGED,
                "U": ChangeKind.UNMERGED,
            }.get(code, ChangeKind.UNKNOWN)
        parsed.append(_ChangePaths(kind, old_path, new_path, similarity, raw))
    return tuple(parsed)


def _read_tree(root: Path, commit: str) -> dict[str, _TreeEntry]:
    """Read a committed tree, preserving Git's NUL-delimited path boundaries."""
    output = _git(root, ("ls-tree", "-r", "-z", "--full-tree", commit))
    entries: dict[str, _TreeEntry] = {}
    for record in output.split(b"\0"):
        if not record:
            continue
        metadata, separator, raw_path = record.partition(b"\t")
        fields = metadata.split(b" ")
        if not separator or len(fields) != 3:
            raise ImpactAnalysisError("git ls-tree returned a malformed tree entry")
        mode, object_type, raw_oid = fields
        path = os.fsdecode(raw_path)
        try:
            entry = _TreeEntry(
                mode.decode("ascii"),
                raw_oid.decode("ascii"),
                object_type.decode("ascii"),
                path,
            )
        except UnicodeDecodeError as exc:
            raise ImpactAnalysisError("git ls-tree returned non-ASCII metadata") from exc
        if path in entries:
            raise ImpactAnalysisError(f"git ls-tree returned a duplicate path {path!r}")
        entries[path] = entry
    return entries


def _read_blobs(root: Path, entries: Iterable[_TreeEntry]) -> dict[str, bytes]:
    """Read selected blob objects in one cat-file batch, validating every frame."""
    object_ids = tuple(
        dict.fromkeys(entry.object_id for entry in entries if entry.object_type == "blob")
    )
    if not object_ids:
        return {}
    request = b"".join(object_id.encode("ascii") + b"\n" for object_id in object_ids)
    output = _git(root, ("cat-file", "--batch"), input_bytes=request)
    content_by_id: dict[str, bytes] = {}
    position = 0
    for expected_id in object_ids:
        newline = output.find(b"\n", position)
        if newline < 0:
            raise ImpactAnalysisError("git cat-file returned a truncated object header")
        header = output[position:newline].split()
        position = newline + 1
        if len(header) != 3 or header[1] != b"blob":
            raise ImpactAnalysisError(f"git cat-file did not return blob {expected_id}")
        try:
            actual_id = header[0].decode("ascii")
            size = int(header[2])
        except (UnicodeDecodeError, ValueError) as exc:
            raise ImpactAnalysisError("git cat-file returned an invalid object header") from exc
        if actual_id != expected_id or size < 0:
            raise ImpactAnalysisError("git cat-file returned an unexpected object identity or size")
        end = position + size
        if end >= len(output) or output[end : end + 1] != b"\n":
            raise ImpactAnalysisError("git cat-file returned a truncated blob body")
        content_by_id[expected_id] = output[position:end]
        position = end + 1
    if position != len(output):
        raise ImpactAnalysisError("git cat-file returned unexpected trailing data")
    return content_by_id


def _snapshot(
    root: Path, entries: dict[str, _TreeEntry], relevant_paths: set[str]
) -> _TreeSnapshot:
    selected = tuple(
        entry
        for path, entry in entries.items()
        if path in relevant_paths or path.endswith(_PYTHON_SUFFIX)
    )
    blobs = _read_blobs(root, selected)
    return _TreeSnapshot(entries, blobs)


def _missing_path_classification(path: str) -> PathClassification:
    """Classify a diff path missing from its claimed tree as incomplete data."""
    return PathClassification(
        path=path,
        kind=FileKind.TEXT,
        categories=(FileCategory.UNCLASSIFIED,),
        methods=(),
        disposition=Disposition.UNCLASSIFIED,
        reason="diff path is absent from the corresponding committed tree",
    )


def _classify_path(
    path: str,
    snapshot: _TreeSnapshot,
    registry: ClassifierRegistry,
    policy: InventoryPolicy,
) -> PathClassification | None:
    entry = snapshot.entries.get(path)
    if entry is None:
        return None
    content = snapshot.blobs.get(entry.object_id, b"")
    kind = detect_kind_from_bytes(entry.mode, content)
    record = classify(path, kind, registry=registry, policy=policy)
    return PathClassification(
        path=path,
        kind=kind,
        categories=record.categories,
        methods=record.methods,
        disposition=record.disposition,
        reason=record.reason,
    )


def _module_name(path: str) -> str | None:
    """Map repository Python paths to import names without importing code."""
    if not path.endswith(_PYTHON_SUFFIX):
        return None
    if path.startswith("src/"):
        relative = path[4:]
    else:
        relative = path
    parts = relative[:-3].split("/")
    # Python's package initializer filename is a finite syntax marker.
    # nosemgrep: semgrep.whd-001-fixed-string-comparison
    if parts[-1] == _PACKAGE_INIT_STEM:
        parts.pop()
    if not parts or any(not part.isidentifier() for part in parts):
        return None
    return ".".join(parts)


def _resolve_relative(module_name: str, path: str, level: int, module: str | None) -> str | None:
    """Resolve an ImportFrom relative name using the importing file's package."""
    parts = module_name.split(".")
    if path.endswith("/__init__.py") or path == "__init__.py":
        package = parts
    else:
        package = parts[:-1]
    remove = level - 1
    if not package or (remove >= len(package) and remove > 0):
        return None
    base = package[: len(package) - remove] if remove else package
    if module:
        base.extend(module.split("."))
    return ".".join(base)


def _call_name(node: ast.expr) -> str | None:
    """Return a dotted call target when it is syntactically explicit."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _call_name(node.value)
        return f"{prefix}.{node.attr}" if prefix else None
    return None


@dataclass(frozen=True)
class _ImportBindingScope:
    """Import aliases and shadowing names in one Python lexical scope."""

    parent: _ImportBindingScope | None
    kind: str
    dynamic_aliases: Mapping[str, str]
    local_names: frozenset[str]
    global_names: frozenset[str]
    nonlocal_names: frozenset[str]


class _ScopeBindingCollector(ast.NodeVisitor):
    """Collect direct bindings without attributing nested scopes to their parent."""

    def __init__(self) -> None:
        self.dynamic_aliases: dict[str, set[str]] = defaultdict(set)
        self.local_names: set[str] = set()
        self.global_names: set[str] = set()
        self.nonlocal_names: set[str] = set()

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.local_names.add(node.id)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            bound_name = alias.asname or alias.name.split(".", 1)[0]
            if alias.name == "importlib" or (
                alias.asname is None and alias.name.startswith("importlib.")
            ):
                self.dynamic_aliases[bound_name].add("module")
            else:
                self.local_names.add(bound_name)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        for alias in node.names:
            # Wildcard is a finite Python import-grammar marker.
            # nosemgrep: semgrep.whd-001-fixed-string-comparison
            if alias.name == _WILDCARD_IMPORT:
                continue
            bound_name = alias.asname or alias.name
            if node.module == "importlib" and alias.name == "import_module":
                self.dynamic_aliases[bound_name].add("function")
            else:
                self.local_names.add(bound_name)

    def _collect_function_bindings(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.local_names.add(node.name)
        for expression in (*node.decorator_list, *node.args.defaults, *node.args.kw_defaults):
            if expression is not None:
                self.visit(expression)
        if node.returns is not None:
            self.visit(node.returns)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._collect_function_bindings(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._collect_function_bindings(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.local_names.add(node.name)
        for expression in (
            *node.decorator_list,
            *node.bases,
            *(item.value for item in node.keywords),
        ):
            self.visit(expression)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        for expression in (*node.args.defaults, *node.args.kw_defaults):
            if expression is not None:
                self.visit(expression)

    def _visit_comprehension_expressions(
        self, generators: list[ast.comprehension], values: Iterable[ast.expr]
    ) -> None:
        for generator in generators:
            self.visit(generator.iter)
            for condition in generator.ifs:
                self.visit(condition)
        for value in values:
            self.visit(value)

    def visit_ListComp(self, node: ast.ListComp) -> None:
        self._visit_comprehension_expressions(node.generators, (node.elt,))

    def visit_SetComp(self, node: ast.SetComp) -> None:
        self._visit_comprehension_expressions(node.generators, (node.elt,))

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self._visit_comprehension_expressions(node.generators, (node.elt,))

    def visit_DictComp(self, node: ast.DictComp) -> None:
        self._visit_comprehension_expressions(node.generators, (node.key, node.value))

    def visit_Global(self, node: ast.Global) -> None:
        self.global_names.update(node.names)

    def visit_Nonlocal(self, node: ast.Nonlocal) -> None:
        self.nonlocal_names.update(node.names)


def _new_binding_scope(
    nodes: Iterable[ast.stmt],
    parent: _ImportBindingScope | None,
    kind: str,
    arguments: ast.arguments | None = None,
) -> _ImportBindingScope:
    collector = _ScopeBindingCollector()
    for statement in nodes:
        collector.visit(statement)
    if arguments is not None:
        for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs):
            collector.local_names.add(argument.arg)
        if arguments.vararg is not None:
            collector.local_names.add(arguments.vararg.arg)
        if arguments.kwarg is not None:
            collector.local_names.add(arguments.kwarg.arg)
    aliases = {
        name: next(iter(kinds))
        for name, kinds in collector.dynamic_aliases.items()
        if len(kinds) == 1 and name not in collector.local_names
    }
    local_names = frozenset(
        (collector.local_names - collector.global_names - collector.nonlocal_names)
        | collector.dynamic_aliases.keys()
    )
    return _ImportBindingScope(
        parent,
        kind,
        aliases,
        local_names,
        frozenset(collector.global_names),
        frozenset(collector.nonlocal_names),
    )


def _binding_parent(scope: _ImportBindingScope) -> _ImportBindingScope | None:
    parent = scope.parent
    if (
        scope.kind in {"function", "comprehension"}
        and parent is not None
        and parent.kind == "class"
    ):
        return parent.parent
    return parent


def _resolve_dynamic_alias(scope: _ImportBindingScope, name: str) -> str | None:
    """Resolve an alias through lexical scopes; nearer non-import bindings shadow it."""
    current: _ImportBindingScope | None = scope
    while current is not None:
        if name in current.global_names:
            while current.parent is not None:
                current = current.parent
            return current.dynamic_aliases.get(name)
        if name in current.nonlocal_names:
            current = _binding_parent(current)
            while current is not None and current.kind != "function":
                current = _binding_parent(current)
            if current is None:
                return None
        if name in current.local_names:
            return current.dynamic_aliases.get(name)
        current = _binding_parent(current)
    return None


def _scope_binds_name(scope: _ImportBindingScope, name: str) -> bool:
    """Return whether lexical lookup finds any local binding, including a shadow."""
    current: _ImportBindingScope | None = scope
    while current is not None:
        if name in current.global_names:
            while current.parent is not None:
                current = current.parent
            return name in current.local_names
        if name in current.nonlocal_names:
            current = _binding_parent(current)
            while current is not None and current.kind != "function":
                current = _binding_parent(current)
            return current is not None and name in current.local_names
        if name in current.local_names:
            return True
        current = _binding_parent(current)
    return False


class _DynamicCallScopeVisitor(ast.NodeVisitor):
    """Visit calls with lexical binding context, avoiding false alias matches."""

    def __init__(self, module: ast.Module) -> None:
        self.scope = _new_binding_scope(module.body, None, "module")
        self.calls: list[tuple[ast.Call, str | None]] = []

    def _visit_in_scope(
        self, kind: str, body: Iterable[ast.stmt], arguments: ast.arguments | None = None
    ) -> None:
        previous = self.scope
        self.scope = _new_binding_scope(body, previous, kind, arguments)
        for statement in body:
            self.visit(statement)
        self.scope = previous

    def visit_Module(self, node: ast.Module) -> None:
        for statement in node.body:
            self.visit(statement)

    def _visit_function_scope(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        for expression in (*node.decorator_list, *node.args.defaults, *node.args.kw_defaults):
            if expression is not None:
                self.visit(expression)
        parameters = (
            *node.args.posonlyargs,
            *node.args.args,
            *((node.args.vararg,) if node.args.vararg is not None else ()),
            *node.args.kwonlyargs,
            *((node.args.kwarg,) if node.args.kwarg is not None else ()),
        )
        for parameter in parameters:
            if parameter.annotation is not None:
                # Annotation expressions belong to the definition's enclosing scope.
                self.visit(parameter.annotation)
        if node.returns is not None:
            self.visit(node.returns)
        self._visit_in_scope("function", node.body, node.args)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_function_scope(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_function_scope(node)

    def visit_Lambda(self, node: ast.Lambda) -> None:
        for expression in (*node.args.defaults, *node.args.kw_defaults):
            if expression is not None:
                self.visit(expression)
        previous = self.scope
        self.scope = _new_binding_scope((), previous, "function", node.args)
        self.visit(node.body)
        self.scope = previous

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for expression in (
            *node.decorator_list,
            *node.bases,
            *(item.value for item in node.keywords),
        ):
            self.visit(expression)
        self._visit_in_scope("class", node.body)

    def _visit_comprehension(
        self, generators: list[ast.comprehension], values: Iterable[ast.expr]
    ) -> None:
        if not generators:
            return
        self.visit(generators[0].iter)
        collector = _ScopeBindingCollector()
        for generator in generators:
            collector.visit(generator.target)
        previous = self.scope
        self.scope = _ImportBindingScope(
            previous,
            "comprehension",
            {},
            frozenset(collector.local_names),
            frozenset(),
            frozenset(),
        )
        for index, generator in enumerate(generators):
            if index:
                self.visit(generator.iter)
            for condition in generator.ifs:
                self.visit(condition)
        for value in values:
            self.visit(value)
        self.scope = previous

    def visit_ListComp(self, node: ast.ListComp) -> None:
        self._visit_comprehension(node.generators, (node.elt,))

    def visit_SetComp(self, node: ast.SetComp) -> None:
        self._visit_comprehension(node.generators, (node.elt,))

    def visit_GeneratorExp(self, node: ast.GeneratorExp) -> None:
        self._visit_comprehension(node.generators, (node.elt,))

    def visit_DictComp(self, node: ast.DictComp) -> None:
        self._visit_comprehension(node.generators, (node.key, node.value))

    def visit_Call(self, node: ast.Call) -> None:
        called = _call_name(node.func)
        alias_kind: str | None = None
        if isinstance(node.func, ast.Name):
            alias_kind = _resolve_dynamic_alias(self.scope, node.func.id)
            if (
                node.func.id == "__import__"
                and alias_kind is None
                and not _scope_binds_name(self.scope, node.func.id)
            ):
                alias_kind = "function"
        elif isinstance(node.func, ast.Attribute) and node.func.attr == "import_module":
            if isinstance(node.func.value, ast.Name):
                alias_kind = _resolve_dynamic_alias(self.scope, node.func.value.id)
        if called is not None and alias_kind is not None:
            self.calls.append((node, alias_kind))
        self.generic_visit(node)


def _import_graph(snapshot: _TreeSnapshot) -> _ImportGraph:
    """Build a static project import graph and surface unresolved internal edges."""
    modules: dict[str, _ModuleInfo] = {}
    unresolved: set[str] = set()
    parsed_trees: dict[str, ast.Module] = {}
    for path, entry in sorted(snapshot.entries.items()):
        name = _module_name(path)
        if path.endswith(_PYTHON_SUFFIX) and name is None and path.startswith(("src/", "tests/")):
            unresolved.add(f"{path}: cannot map source path to a Python module name")
            continue
        if name is None or entry.object_type != "blob" or entry.mode not in {"100644", "100755"}:
            continue
        if name in modules:
            unresolved.add(f"{path}: module name {name!r} collides with {modules[name].path!r}")
            continue
        content = snapshot.blobs.get(entry.object_id)
        if content is None:
            unresolved.add(f"{path}: source blob was not available")
            continue
        try:
            source = content.decode("utf-8")
            tree = ast.parse(source, filename=path)
        except (UnicodeDecodeError, SyntaxError, ValueError) as exc:
            unresolved.add(f"{path}: cannot parse Python source ({type(exc).__name__})")
            continue
        modules[name] = _ModuleInfo(name, path)
        # Keep the parsed tree attached below without evaluating repository code.
        parsed_trees[name] = tree

    known_names = frozenset(modules)
    internal_roots = frozenset(name.split(".", 1)[0] for name in known_names)
    edges: dict[str, set[str]] = {name: set() for name in modules}
    for name, tree in parsed_trees.items():
        path = modules[name].path
        call_scope_visitor = _DynamicCallScopeVisitor(tree)
        call_scope_visitor.visit(tree)
        dynamic_calls = {id(call) for call, _kind in call_scope_visitor.calls}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    _add_import_target(
                        alias.name,
                        f"{path}:{node.lineno}: import {alias.name}",
                        known_names,
                        internal_roots,
                        edges[name],
                        unresolved,
                    )
            elif isinstance(node, ast.ImportFrom):
                target = (
                    node.module
                    if node.level == 0
                    else _resolve_relative(name, path, node.level, node.module)
                )
                if target is None:
                    unresolved.add(f"{path}:{node.lineno}: relative import escapes its package")
                    continue
                if target:
                    before = len(edges[name])
                    _add_import_target(
                        target,
                        f"{path}:{node.lineno}: from {target} import ...",
                        known_names,
                        internal_roots,
                        edges[name],
                        unresolved,
                    )
                    resolved_target = len(edges[name]) > before or target in known_names
                else:
                    resolved_target = True
                if resolved_target:
                    for alias in node.names:
                        # Wildcard is a finite Python import-grammar marker.
                        # nosemgrep: semgrep.whd-001-fixed-string-comparison
                        if alias.name == _WILDCARD_IMPORT:
                            continue
                        _add_import_target(
                            f"{target}.{alias.name}" if target else alias.name,
                            f"{path}:{node.lineno}: imported module {alias.name}",
                            known_names,
                            internal_roots,
                            edges[name],
                            unresolved,
                            missing_is_error=False,
                        )
            elif isinstance(node, ast.Call):
                if id(node) not in dynamic_calls:
                    continue
                if (
                    not node.args
                    or not isinstance(node.args[0], ast.Constant)
                    or not isinstance(node.args[0].value, str)
                ):
                    unresolved.add(
                        f"{path}:{node.lineno}: dynamic import target is not a literal string"
                    )
                    continue
                dynamic_target = node.args[0].value
                _add_import_target(
                    dynamic_target,
                    f"{path}:{node.lineno}: dynamic import {dynamic_target}",
                    known_names,
                    internal_roots,
                    edges[name],
                    unresolved,
                )
    return _ImportGraph(
        modules=modules,
        edges={name: frozenset(targets) for name, targets in edges.items()},
        unresolved=tuple(sorted(unresolved)),
    )


def _add_import_target(
    target: str,
    origin: str,
    known_names: frozenset[str],
    internal_roots: frozenset[str],
    edges: set[str],
    unresolved: set[str],
    *,
    missing_is_error: bool = True,
) -> None:
    """Add a resolved internal module edge or record a conservative gap."""
    if not target:
        return
    if target in known_names:
        edges.add(target)
        return
    matches = {name for name in known_names if name.startswith(f"{target}.")}
    if matches:
        edges.update(matches)
        return
    if target.split(".", 1)[0] in internal_roots and missing_is_error:
        unresolved.add(f"{origin}: unresolved project import {target}")


def _reverse_closure(seeds: Iterable[str], edges: Mapping[str, frozenset[str]]) -> set[str]:
    """Return changed modules and every transitive importer in a dependency graph."""
    reverse: dict[str, set[str]] = defaultdict(set)
    for importer, dependencies in edges.items():
        for dependency in dependencies:
            reverse[dependency].add(importer)
    affected = set(seeds)
    queue = deque(affected)
    while queue:
        dependency = queue.popleft()
        for importer in reverse.get(dependency, ()):
            if importer not in affected:
                affected.add(importer)
                queue.append(importer)
    return affected


def _collect_changed_paths(changes: Sequence[_ChangePaths]) -> set[str]:
    return {
        path
        for change in changes
        for path in (change.old_path, change.new_path)
        if path is not None
    }


def _combine_graphs(
    first: _ImportGraph, second: _ImportGraph
) -> tuple[dict[str, frozenset[str]], dict[str, _ModuleInfo]]:
    combined_edges: dict[str, set[str]] = defaultdict(set)
    combined_modules = dict(first.modules)
    combined_modules.update(second.modules)
    for graph in (first, second):
        for importer, dependencies in graph.edges.items():
            combined_edges[importer].update(dependencies)
    return (
        {name: frozenset(targets) for name, targets in combined_edges.items()},
        combined_modules,
    )


def build_impact_report(
    root: Path,
    base: str,
    head: str,
    *,
    registry: ClassifierRegistry | None = None,
    policy: InventoryPolicy | None = None,
) -> ImpactReport:
    """Compare two committed trees and conservatively identify dependency impact.

    This command intentionally takes explicit full commit IDs. Missing shallow
    history, malformed Git output, unresolved project imports, or unknown changed
    paths remain visible and can never be reported as a complete analysis.
    """
    resolved_root = root.resolve()
    active_registry = registry if registry is not None else default_registry()
    active_policy = policy if policy is not None else default_policy()
    base_commit = _resolve_commit(resolved_root, base)
    head_commit = _resolve_commit(resolved_root, head)
    raw_changes = _parse_diff(
        _git(
            resolved_root,
            ("diff", "--name-status", "-z", "--find-renames=50%", base_commit, head_commit, "--"),
        )
    )
    relevant_paths = _collect_changed_paths(raw_changes)
    base_entries = _read_tree(resolved_root, base_commit)
    head_entries = _read_tree(resolved_root, head_commit)
    base_snapshot = _snapshot(resolved_root, base_entries, relevant_paths)
    head_snapshot = _snapshot(resolved_root, head_entries, relevant_paths)
    changes: list[FileChange] = []
    for change in raw_changes:
        before = (
            _classify_path(change.old_path, base_snapshot, active_registry, active_policy)
            if change.old_path is not None
            else None
        )
        after = (
            _classify_path(change.new_path, head_snapshot, active_registry, active_policy)
            if change.new_path is not None
            else None
        )
        if change.old_path is not None and before is None:
            before = _missing_path_classification(change.old_path)
        if change.new_path is not None and after is None:
            after = _missing_path_classification(change.new_path)
        changes.append(
            FileChange(
                change.kind,
                change.old_path,
                change.new_path,
                change.similarity,
                before,
                after,
                change.raw_status,
            )
        )
    changes.sort(key=lambda item: (item.new_path or item.old_path or "", item.kind.value))

    base_graph = _import_graph(base_snapshot)
    head_graph = _import_graph(head_snapshot)
    graph_edges, graph_modules = _combine_graphs(base_graph, head_graph)
    changed_modules: set[str] = set()
    for item in changes:
        for path, snapshot in ((item.old_path, base_snapshot), (item.new_path, head_snapshot)):
            if path is None:
                continue
            module_name = _module_name(path)
            if module_name is not None and module_name in snapshot_module_names(snapshot):
                changed_modules.add(module_name)

    affected_modules = _reverse_closure(changed_modules, graph_edges)
    affected_contracts: set[str] = set()
    changed_schema_or_contract = False
    for item in changes:
        for record in (item.before, item.after):
            if record is None:
                continue
            if (
                FileCategory.CONTRACT in record.categories
                or FileCategory.SCHEMA in record.categories
            ):
                affected_contracts.add(record.path)
                changed_schema_or_contract = True
    for module_name in affected_modules:
        info = graph_modules.get(module_name)
        if module_name.startswith("waxprep.contracts") and info is not None:
            affected_contracts.add(info.path)
            changed_schema_or_contract = True
    if changed_schema_or_contract:
        affected_contracts.update(
            path
            for path in set(base_entries).union(head_entries)
            if path.startswith("contracts/")
            and (
                "/schemas/" in path
                or "/baseline/" in path
                or path.endswith("compatibility-decisions.toml")
            )
        )

    test_paths = {
        info.path
        for module_name, info in graph_modules.items()
        if module_name in affected_modules
        and (info.path.startswith("tests/") or Path(info.path).name == "conftest.py")
    }
    if changed_schema_or_contract:
        test_paths.update(
            info.path for info in graph_modules.values() if info.path.startswith("tests/contract/")
        )
    methods: set[VerificationMethod] = set()
    unclassified = False
    missing_tree_paths = any(
        (item.old_path is not None and item.old_path not in base_entries)
        or (item.new_path is not None and item.new_path not in head_entries)
        for item in raw_changes
    )
    for item in changes:
        for record in (item.before, item.after):
            if record is None:
                continue
            methods.update(record.methods)
            if record.disposition is Disposition.UNCLASSIFIED:
                unclassified = True
    unresolved = tuple(sorted(set(base_graph.unresolved).union(head_graph.unresolved)))
    impacted_paths = set(relevant_paths)
    impacted_paths.update(
        info.path for module_name, info in graph_modules.items() if module_name in affected_modules
    )
    relevant_unresolved = tuple(
        issue
        for issue in unresolved
        if any(issue == path or issue.startswith(f"{path}:") for path in impacted_paths)
    )
    unknown_change_status = any(item.kind is ChangeKind.UNKNOWN for item in raw_changes)
    complete = (
        not relevant_unresolved
        and not unclassified
        and not unknown_change_status
        and not missing_tree_paths
    )
    return ImpactReport(
        base_commit=base_commit,
        head_commit=head_commit,
        changes=tuple(changes),
        changed_python_modules=tuple(sorted(changed_modules)),
        affected_python_modules=tuple(sorted(affected_modules)),
        affected_contracts=tuple(sorted(affected_contracts)),
        candidate_tests=tuple(sorted(test_paths)),
        verification_methods=tuple(sorted(methods, key=lambda method: method.value)),
        unresolved_dependencies=unresolved,
        relevant_unresolved_dependencies=relevant_unresolved,
        analysis_complete=complete,
        full_suite_required=True,
        changed_line_coverage_sufficient=False,
        limitations=(
            "AST import analysis cannot discover every runtime, reflection, or plugin dependency.",
            "Affected tests are candidates; they do not replace the full deterministic suite.",
        ),
    )


def snapshot_module_names(snapshot: _TreeSnapshot) -> frozenset[str]:
    """Return module names present in a snapshot's parseable-source candidates."""
    return frozenset(
        name
        for path, entry in snapshot.entries.items()
        if entry.object_type == "blob"
        and entry.mode in {"100644", "100755"}
        and (name := _module_name(path)) is not None
    )


def write_impact_report(report: ImpactReport, path: Path) -> Path:
    """Write stable, human-readable JSON for local review or a CI artifact."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report.to_dict(), indent=2, sort_keys=True, ensure_ascii=True) + "\n",
        encoding="utf-8",
    )
    return path

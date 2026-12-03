"""Tracked repository inventory and verification classification.

Every tracked file is enumerated from Git and assigned one or more verification
methods by a *registration* mechanism, not a hardcoded extension chain. A file
that matches no rule is reported as ``unclassified``; the policy decides whether
it is an explicitly reviewed exception or a new category that must fail the
inventory. An unknown file is never silently treated as safe.
"""

from __future__ import annotations

import fnmatch
import json
import subprocess
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

INVENTORY_VERSION = "2"
CLASSIFIER_VERSION = "4"
POLICY_VERSION = "2"

#: Seconds to wait for a git query before failing the inventory. A wedged git
#: (index lock, hung hook, dead network filesystem) must not block acceptance.
_GIT_TIMEOUT_SECONDS = 60

#: Bytes read from the head of a file to decide text versus binary.
BINARY_SNIFF_BYTES = 8000

#: ``git ls-files --stage`` file modes that identify non-regular entries.
GIT_MODE_SYMLINK = "120000"
GIT_MODE_SUBMODULE = "160000"


class InventoryError(RuntimeError):
    """Raised when the repository cannot be enumerated."""


class VerificationMethod(StrEnum):
    """A bounded catalogue of verification techniques.

    This is a genuinely bounded contract (§4), not a prediction of every future
    tool: a new *rule* can reuse any of these methods, and a new method is added
    only when a real technique exists.
    """

    SYNTAX = "syntax"
    LINT = "lint"
    TYPECHECK = "typecheck"
    IMPORT_ARCHITECTURE = "import-architecture"
    TEST = "test"
    STATEMENT_COVERAGE = "statement-coverage"
    BRANCH_COVERAGE = "branch-coverage"
    CONTRACT_SCHEMA = "contract-schema"
    WORKFLOW_AUDIT = "workflow-audit"
    CONFIG_VALIDATION = "config-validation"
    LOCKFILE_CONSISTENCY = "lockfile-consistency"
    SUPPLY_CHAIN = "supply-chain"
    DOC_LINK_CHECK = "doc-link-check"
    BUILD_PACKAGE = "build-package"
    BINARY_INSPECTION = "binary-inspection"
    SUBMODULE_CHECK = "submodule-check"
    CREDENTIAL_SCAN = "credential-scan"


class FileKind(StrEnum):
    """How a tracked entry exists on disk."""

    TEXT = "text"
    BINARY = "binary"
    SYMLINK = "symlink"
    SUBMODULE = "submodule"


class FileCategory(StrEnum):
    """Semantic roles used by repository inventory and change-impact reports."""

    PYTHON = "python"
    PYTHON_TEST = "python-test"
    CONTRACT = "contract"
    SCHEMA = "schema"
    CONFIGURATION = "configuration"
    WORKFLOW = "workflow"
    DOCUMENTATION = "documentation"
    GENERATED = "generated"
    REVIEWED = "reviewed"
    UNCLASSIFIED = "unclassified"
    BINARY = "binary"
    SUBMODULE = "submodule"


class Disposition(StrEnum):
    """The outcome of classifying one tracked file."""

    VERIFIED = "verified"
    REVIEWED = "reviewed"
    GENERATED = "generated"
    UNCLASSIFIED = "unclassified"


@dataclass(frozen=True)
class ClassificationRule:
    """Maps paths matching ``patterns`` (and not ``exclude``) to methods."""

    name: str
    patterns: tuple[str, ...]
    methods: tuple[VerificationMethod, ...]
    exclude: tuple[str, ...] = ()
    categories: tuple[FileCategory, ...] = ()

    def matches(self, relpath: str) -> bool:
        """Return True when ``relpath`` matches a pattern and no exclusion."""
        if any(fnmatch.fnmatch(relpath, excluded) for excluded in self.exclude):
            return False
        return any(fnmatch.fnmatch(relpath, pattern) for pattern in self.patterns)


class ClassifierRegistry:
    """Ordered collection of classification rules.

    Rules are additive: a path may match several rules, and the union of their
    methods is applied. Registration is the extension seam — a new file category
    needs a new rule, not an edit to a central ``if/elif``.
    """

    def __init__(self, rules: Iterable[ClassificationRule] = ()) -> None:
        self._rules: list[ClassificationRule] = []
        for rule in rules:
            self.register(rule)

    def register(self, rule: ClassificationRule) -> None:
        """Append a rule. Duplicate names are rejected."""
        if any(existing.name == rule.name for existing in self._rules):
            raise InventoryError(f"rule {rule.name!r} is already registered")
        self._rules.append(rule)

    @property
    def rules(self) -> tuple[ClassificationRule, ...]:
        return tuple(self._rules)

    def methods_for(self, relpath: str) -> tuple[VerificationMethod, ...]:
        """Return the union of methods from every matching rule, in rule order."""
        ordered: list[VerificationMethod] = []
        for rule in self._rules:
            if not rule.matches(relpath):
                continue
            for method in rule.methods:
                if method not in ordered:
                    ordered.append(method)
        return tuple(ordered)

    def categories_for(self, relpath: str) -> tuple[FileCategory, ...]:
        """Return semantic categories from every matching rule, in rule order."""
        ordered: list[FileCategory] = []
        for rule in self._rules:
            if not rule.matches(relpath):
                continue
            for category in rule.categories:
                if category not in ordered:
                    ordered.append(category)
        return tuple(ordered)


@dataclass(frozen=True)
class ReviewedDisposition:
    """An explicitly reviewed, non-verifiable file pattern."""

    pattern: str
    reason: str


@dataclass(frozen=True)
class InventoryPolicy:
    """How to treat files that no rule verifies."""

    reviewed: tuple[ReviewedDisposition, ...] = ()
    generated: tuple[str, ...] = ()

    def review_reason(self, relpath: str) -> str | None:
        """Return the review reason for a reviewed path, or ``None``."""
        for disposition in self.reviewed:
            if fnmatch.fnmatch(relpath, disposition.pattern):
                return disposition.reason
        return None

    def is_generated(self, relpath: str) -> bool:
        """Return True when a tracked path is a generated artifact."""
        return any(fnmatch.fnmatch(relpath, pattern) for pattern in self.generated)


@dataclass(frozen=True)
class FileRecord:
    """One classified tracked file."""

    path: str
    kind: FileKind
    categories: tuple[FileCategory, ...]
    methods: tuple[VerificationMethod, ...]
    disposition: Disposition
    reason: str

    @property
    def verified(self) -> bool:
        """True when the file is verified by at least one method."""
        return self.disposition is Disposition.VERIFIED

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "kind": self.kind.value,
            "categories": [category.value for category in self.categories],
            "methods": [method.value for method in self.methods],
            "disposition": self.disposition.value,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class InventoryReport:
    """A deterministic, commit-bound inventory of the tracked tree."""

    commit: str
    classifier_version: str
    policy_version: str
    entries: tuple[FileRecord, ...]

    @property
    def unclassified(self) -> tuple[FileRecord, ...]:
        """Tracked files that no rule and no review covers."""
        return tuple(
            entry for entry in self.entries if entry.disposition is Disposition.UNCLASSIFIED
        )

    @property
    def generated(self) -> tuple[FileRecord, ...]:
        """Tracked files that look like generated artifacts."""
        return tuple(entry for entry in self.entries if entry.disposition is Disposition.GENERATED)

    @property
    def ok(self) -> bool:
        """Acceptable only when nothing is unclassified or a tracked artifact."""
        return not self.unclassified and not self.generated

    def to_dict(self) -> dict[str, Any]:
        return {
            "inventory_version": INVENTORY_VERSION,
            "classifier_version": self.classifier_version,
            "policy_version": self.policy_version,
            "commit": self.commit,
            "total_files": len(self.entries),
            "verified": sum(
                1 for entry in self.entries if entry.disposition is Disposition.VERIFIED
            ),
            "reviewed": sum(
                1 for entry in self.entries if entry.disposition is Disposition.REVIEWED
            ),
            "generated": len(self.generated),
            "unclassified": len(self.unclassified),
            "files": [entry.to_dict() for entry in self.entries],
        }

    def summary_lines(self) -> tuple[str, ...]:
        """Human-readable summary for a CI log (no per-file dump)."""
        lines = [
            f"Repository inventory @ {self.commit[:12]}",
            f"  tracked files: {len(self.entries)}",
            f"  verified: {
                sum(1 for entry in self.entries if entry.disposition is Disposition.VERIFIED)
            }",
            f"  reviewed (non-verifiable): {
                sum(1 for entry in self.entries if entry.disposition is Disposition.REVIEWED)
            }",
            f"  generated (should not be tracked): {len(self.generated)}",
            f"  unclassified: {len(self.unclassified)}",
        ]
        for entry in self.generated:
            lines.append(f"  GENERATED: {entry.path} ({entry.reason})")
        for entry in self.unclassified:
            lines.append(f"  UNCLASSIFIED: {entry.path} (no verification rule matched)")
        return tuple(lines)


def default_registry() -> ClassifierRegistry:
    """Rules for the repository's current file categories.

    New categories are added here as rules; the classifier core needs no edit.
    """
    return ClassifierRegistry((
        ClassificationRule(
            name="python-production",
            patterns=("src/*.py",),
            methods=(
                VerificationMethod.SYNTAX,
                VerificationMethod.LINT,
                VerificationMethod.TYPECHECK,
                VerificationMethod.IMPORT_ARCHITECTURE,
                VerificationMethod.TEST,
                VerificationMethod.STATEMENT_COVERAGE,
                VerificationMethod.BRANCH_COVERAGE,
                VerificationMethod.CREDENTIAL_SCAN,
            ),
            categories=(FileCategory.PYTHON,),
        ),
        ClassificationRule(
            name="configuration-module",
            patterns=("src/waxprep/config.py",),
            methods=(),
            categories=(FileCategory.CONFIGURATION,),
        ),
        ClassificationRule(
            name="python-tests",
            patterns=("tests/*.py",),
            methods=(
                VerificationMethod.SYNTAX,
                VerificationMethod.LINT,
                VerificationMethod.TYPECHECK,
                VerificationMethod.TEST,
            ),
            categories=(FileCategory.PYTHON_TEST,),
        ),
        ClassificationRule(
            name="python-other",
            patterns=("*.py",),
            exclude=("src/*", "tests/*", "scripts/*"),
            methods=(
                VerificationMethod.SYNTAX,
                VerificationMethod.LINT,
                VerificationMethod.TYPECHECK,
            ),
            categories=(FileCategory.PYTHON,),
        ),
        ClassificationRule(
            name="python-maintenance-tools",
            patterns=("scripts/*.py", "scripts/**/*.py"),
            methods=(
                VerificationMethod.SYNTAX,
                VerificationMethod.LINT,
                VerificationMethod.TYPECHECK,
                VerificationMethod.TEST,
            ),
            categories=(FileCategory.PYTHON,),
        ),
        ClassificationRule(
            name="workflows",
            patterns=(".github/workflows/*.yml", ".github/workflows/*.yaml"),
            methods=(
                VerificationMethod.WORKFLOW_AUDIT,
                VerificationMethod.SYNTAX,
                VerificationMethod.CREDENTIAL_SCAN,
            ),
            categories=(FileCategory.WORKFLOW, FileCategory.CONFIGURATION),
        ),
        ClassificationRule(
            name="yaml",
            patterns=("*.yml", "*.yaml"),
            methods=(VerificationMethod.SYNTAX, VerificationMethod.CONFIG_VALIDATION),
            categories=(FileCategory.CONFIGURATION,),
        ),
        ClassificationRule(
            name="toml",
            patterns=("*.toml",),
            methods=(VerificationMethod.SYNTAX, VerificationMethod.CONFIG_VALIDATION),
            categories=(FileCategory.CONFIGURATION,),
        ),
        ClassificationRule(
            name="lockfile",
            patterns=("uv.lock",),
            methods=(
                VerificationMethod.LOCKFILE_CONSISTENCY,
                VerificationMethod.SUPPLY_CHAIN,
            ),
            categories=(FileCategory.CONFIGURATION,),
        ),
        ClassificationRule(
            name="contract-schema",
            patterns=("contracts/*.json",),
            methods=(VerificationMethod.CONTRACT_SCHEMA, VerificationMethod.SYNTAX),
            categories=(FileCategory.CONTRACT, FileCategory.SCHEMA),
        ),
        ClassificationRule(
            name="json",
            patterns=("*.json",),
            methods=(VerificationMethod.SYNTAX,),
            categories=(FileCategory.CONFIGURATION,),
        ),
        ClassificationRule(
            name="contract-python",
            patterns=("src/waxprep/contracts/*.py",),
            methods=(),
            categories=(FileCategory.CONTRACT,),
        ),
        ClassificationRule(
            name="contract-metadata",
            patterns=("contracts/*.toml", "contracts/**/*.toml"),
            methods=(VerificationMethod.CONFIG_VALIDATION,),
            categories=(FileCategory.CONTRACT, FileCategory.CONFIGURATION),
        ),
        ClassificationRule(
            name="reviewed-configuration",
            patterns=(
                "Makefile",
                "justfile",
                ".env.example",
                ".gitignore",
                ".importlinter",
                ".github/*.yml",
                ".github/*.yaml",
                ".semgrep/*",
            ),
            methods=(),
            categories=(FileCategory.CONFIGURATION,),
        ),
        ClassificationRule(
            name="documentation",
            patterns=("*.md",),
            methods=(VerificationMethod.DOC_LINK_CHECK,),
            categories=(FileCategory.DOCUMENTATION,),
        ),
    ))


def default_policy() -> InventoryPolicy:
    """Explicit reviewed dispositions and generated-artifact patterns."""
    return InventoryPolicy(
        reviewed=(
            ReviewedDisposition("LICENSE", "licence text; human/legal review"),
            ReviewedDisposition("Makefile", "build commands; executed by `make check`"),
            ReviewedDisposition("justfile", "build commands; executed by `just`"),
            ReviewedDisposition(".gitignore", "VCS configuration"),
            ReviewedDisposition(".env.example", "configuration template; reviewed manually"),
            ReviewedDisposition(".importlinter", "consumed by import-linter at check time"),
            ReviewedDisposition(
                "alembic.ini",
                "migration script location and logging only; connection secrets are loaded at runtime",
            ),
            ReviewedDisposition(
                "migrations/script.py.mako",
                "reviewed Alembic revision template; exercised by migration tests",
            ),
            # Keep deleted legacy root files classified in changed-tree reports
            # when a PR migrates them into docs/reviews/.
            ReviewedDisposition(
                "the task",
                "legacy root document migrated to docs/reviews/; historical review source",
            ),
            ReviewedDisposition(
                "review from my team",
                "legacy root document migrated to docs/reviews/; non-authoritative review",
            ),
            ReviewedDisposition(
                "fuzz/corpus/*",
                "small reviewed seed inputs for the opt-in, target-specific Phase 8 fuzz pilot",
            ),
        ),
        generated=(
            "*.pyc",
            "*/__pycache__/*",
            "__pycache__/*",
            "coverage.xml",
            ".coverage",
            "artifacts/*",
            ".pytest_cache/*",
            ".venv/*",
            "node_modules/*",
        ),
    )


def _read_prefix(path: Path) -> bytes:
    """Return the first ``BINARY_SNIFF_BYTES`` of ``path``."""
    with path.open("rb") as handle:
        return handle.read(BINARY_SNIFF_BYTES)


def detect_kind_from_bytes(mode: str, content: bytes) -> FileKind:
    """Classify a tree entry using its Git mode and committed content."""
    # Git file-mode strings, not user-input routing.
    if mode == GIT_MODE_SYMLINK:  # nosemgrep: semgrep.whd-001-fixed-string-comparison
        return FileKind.SYMLINK
    if mode == GIT_MODE_SUBMODULE:  # nosemgrep: semgrep.whd-001-fixed-string-comparison
        return FileKind.SUBMODULE
    return FileKind.BINARY if b"\x00" in content[:BINARY_SNIFF_BYTES] else FileKind.TEXT


def detect_kind(root: Path, relpath: str, mode: str) -> FileKind:
    """Classify a tracked entry by git mode, then by content sniffing."""
    if mode in (GIT_MODE_SYMLINK, GIT_MODE_SUBMODULE):
        return detect_kind_from_bytes(mode, b"")
    try:
        prefix = _read_prefix(root / relpath)
    except OSError:
        return FileKind.TEXT
    return detect_kind_from_bytes(mode, prefix)


def commit_tree_identity(root: Path, commit: str) -> tuple[int, str]:
    """Return a commit's tracked-file count and immutable Git tree object ID.

    Both values are read from the named commit, never the mutable index or
    worktree, so separate CI checkouts of the same commit get identical identity.
    """
    try:
        if len(commit) != 40 or any(char not in "0123456789abcdef" for char in commit):
            raise ValueError("commit must be a full lowercase Git SHA-1")
        tree = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--verify", f"{commit}^{{tree}}"],
            capture_output=True,
            text=True,
            check=True,
            timeout=_GIT_TIMEOUT_SECONDS,
        ).stdout.strip()
        paths = subprocess.run(
            ["git", "-C", str(root), "ls-tree", "-r", "--name-only", "-z", commit],
            capture_output=True,
            check=True,
            timeout=_GIT_TIMEOUT_SECONDS,
        ).stdout
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError) as exc:
        raise InventoryError(f"cannot determine committed tree identity: {exc}") from exc
    if len(tree) != 40 or any(char not in "0123456789abcdef" for char in tree):
        raise InventoryError("Git returned an invalid commit tree SHA")
    entries = tuple(path for path in paths.split(b"\0") if path)
    return len(entries), tree


def collect_tracked_files(root: Path) -> tuple[tuple[str, str], ...]:
    """Return ``(relpath, git-mode)`` for every file tracked by Git.

    Enumeration comes from ``git ls-files --stage`` so the result is exactly the
    tracked set — not whatever happens to be on disk — and so symlink and
    submodule modes are visible.
    """
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z", "--stage"],
            capture_output=True,
            text=True,
            check=True,
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise InventoryError(f"cannot enumerate tracked files: {exc}") from exc

    tracked: list[tuple[str, str]] = []
    for record in completed.stdout.split("\0"):
        if not record:
            continue
        meta, _, relpath = record.partition("\t")
        if not relpath:
            continue
        mode = meta.split(" ", 1)[0]
        tracked.append((relpath, mode))
    return tuple(tracked)


def current_commit(root: Path) -> str:
    """Return the full commit SHA of the checked-out repository."""
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=_GIT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise InventoryError(f"cannot determine commit: {exc}") from exc
    commit = completed.stdout.strip()
    if not commit:
        raise InventoryError("git returned an empty commit")
    return commit


def classify(
    relpath: str,
    kind: FileKind,
    *,
    registry: ClassifierRegistry,
    policy: InventoryPolicy,
) -> FileRecord:
    """Classify one tracked path.

    Precedence: a tracked generated artifact or an explicitly reviewed path is
    reported as such; otherwise a rule match verifies the file; otherwise it is
    ``unclassified`` and must be resolved before the inventory can pass.
    """
    methods = list(registry.methods_for(relpath))
    categories = list(registry.categories_for(relpath))
    if kind is FileKind.BINARY and FileCategory.BINARY not in categories:
        categories.append(FileCategory.BINARY)
    if kind is FileKind.SUBMODULE and FileCategory.SUBMODULE not in categories:
        categories.append(FileCategory.SUBMODULE)
    if kind is FileKind.BINARY and VerificationMethod.BINARY_INSPECTION not in methods:
        methods.append(VerificationMethod.BINARY_INSPECTION)
    if kind is FileKind.SUBMODULE and VerificationMethod.SUBMODULE_CHECK not in methods:
        methods.append(VerificationMethod.SUBMODULE_CHECK)

    if policy.is_generated(relpath):
        categories.append(FileCategory.GENERATED)
        return FileRecord(
            relpath,
            kind,
            tuple(dict.fromkeys(categories)),
            tuple(methods),
            Disposition.GENERATED,
            "tracked generated artifact; should not be committed",
        )

    if methods:
        return FileRecord(
            relpath,
            kind,
            tuple(dict.fromkeys(categories)),
            tuple(methods),
            Disposition.VERIFIED,
            "rule matched",
        )

    reason = policy.review_reason(relpath)
    if reason is not None:
        categories.append(FileCategory.REVIEWED)
        return FileRecord(
            relpath,
            kind,
            tuple(dict.fromkeys(categories)),
            (),
            Disposition.REVIEWED,
            reason,
        )

    categories.append(FileCategory.UNCLASSIFIED)
    return FileRecord(
        relpath,
        kind,
        tuple(dict.fromkeys(categories)),
        (),
        Disposition.UNCLASSIFIED,
        "no verification rule matched",
    )


def build_report(
    root: Path = Path("."),
    *,
    registry: ClassifierRegistry | None = None,
    policy: InventoryPolicy | None = None,
    commit: str | None = None,
    tracked: Sequence[tuple[str, str]] | None = None,
) -> InventoryReport:
    """Build the inventory for ``root``, deterministic and commit-bound."""
    active_registry = registry if registry is not None else default_registry()
    active_policy = policy if policy is not None else default_policy()
    resolved_commit = commit if commit is not None else current_commit(root)
    files = tracked if tracked is not None else collect_tracked_files(root)

    entries = tuple(
        sorted(
            (
                classify(
                    relpath,
                    detect_kind(root, relpath, mode),
                    registry=active_registry,
                    policy=active_policy,
                )
                for relpath, mode in files
            ),
            key=lambda entry: entry.path,
        )
    )
    return InventoryReport(
        commit=resolved_commit,
        classifier_version=CLASSIFIER_VERSION,
        policy_version=POLICY_VERSION,
        entries=entries,
    )


def write_report(report: InventoryReport, path: Path) -> Path:
    """Write the machine-readable inventory and return its path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path

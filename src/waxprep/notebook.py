"""Provider-neutral Stage 35 Student Notebook domain and curation boundary.

The Notebook stores derived understanding. Conversation history and Stage 33B
remain source owners; source references are links, not copied source content.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID, uuid4

import structlog

from waxprep.security import SecurityContext

logger = structlog.get_logger()


class NotebookError(Exception):
    """Base error for Notebook operations."""


class NotebookConflictError(NotebookError):
    """The Notebook changed since the caller read its version."""


class NotebookEvidenceError(NotebookError):
    """A proposed note lacks valid in-scope source evidence."""


class NotebookEntryKind(StrEnum):
    """Origin and use of a note; these categories must never be conflated."""

    DIRECT_STATEMENT = "direct_statement"
    OBSERVATION = "observation"
    RECOMMENDATION = "recommendation"


class NotebookEntryStatus(StrEnum):
    """Notebook-owned lifecycle state; deletion is distinct from archiving."""

    ACTIVE = "active"
    ARCHIVED = "archived"
    DELETED = "deleted"


class NotebookReadStatus(StrEnum):
    """A read state; an unavailable Notebook is an error, never an empty one."""

    EMPTY = "empty"
    READY = "ready"
    STALE = "stale"
    INCOMPLETE = "incomplete"


class NotebookOperation(StrEnum):
    """Auditable, idempotent Notebook-owned mutations."""

    CREATE = "create"
    REVISE = "revise"
    ARCHIVE = "archive"
    DELETE = "delete"
    OVERVIEW = "overview"


@dataclass(frozen=True, slots=True)
class NotebookSourceReference:
    """A minimal pointer to source-owned material, never a copied conversation."""

    source_system: str
    source_id: str
    locator: str | None = None
    source_recorded_at: datetime | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.source_system, str) or not self.source_system.strip():
            raise ValueError("source_system must be non-empty text")
        if len(self.source_system) > 128:
            raise ValueError("source_system is too long")
        if not isinstance(self.source_id, str) or not self.source_id.strip():
            raise ValueError("source_id must be non-empty text")
        if len(self.source_id) > 256:
            raise ValueError("source_id is too long")
        if self.locator is not None and (
            not isinstance(self.locator, str) or len(self.locator) > 1024
        ):
            raise ValueError("locator is invalid")
        if self.source_recorded_at is not None and (
            not isinstance(self.source_recorded_at, datetime)
            or self.source_recorded_at.utcoffset() is None
        ):
            raise ValueError("source_recorded_at must be timezone-aware")


@dataclass(frozen=True, slots=True)
class NotebookRevision:
    """Immutable revision of one open-vocabulary Notebook entry."""

    revision_id: UUID
    entry_id: UUID
    revision_number: int
    kind: NotebookEntryKind
    title: str
    content: str
    source_references: tuple[NotebookSourceReference, ...]
    created_at: datetime
    observed_at: datetime | None = None
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    supersedes_revision_id: UUID | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.revision_id, UUID) or not isinstance(self.entry_id, UUID):
            raise TypeError("revision and entry IDs must be UUIDs")
        if isinstance(self.revision_number, bool) or self.revision_number < 1:
            raise ValueError("revision_number must be positive")
        if not isinstance(self.kind, NotebookEntryKind):
            raise TypeError("kind must be a NotebookEntryKind")
        if not isinstance(self.title, str) or not self.title.strip() or len(self.title) > 500:
            raise ValueError("title must be non-empty and at most 500 characters")
        if (
            not isinstance(self.content, str)
            or not self.content.strip()
            or len(self.content) > 20_000
        ):
            raise ValueError("content must be non-empty and at most 20000 characters")
        if not isinstance(self.source_references, tuple) or not self.source_references:
            raise NotebookEvidenceError("every Notebook revision must have source references")
        if not all(isinstance(item, NotebookSourceReference) for item in self.source_references):
            raise TypeError("source_references must contain NotebookSourceReference values")
        if len(set(self.source_references)) != len(self.source_references):
            raise ValueError("source_references must be unique")
        for name in ("created_at", "observed_at", "valid_from", "valid_until"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, datetime) or value.utcoffset() is None):
                raise ValueError(f"{name} must be timezone-aware")
        if (
            self.valid_from is not None
            and self.valid_until is not None
            and self.valid_until <= self.valid_from
        ):
            raise ValueError("valid_until must be later than valid_from")


@dataclass(frozen=True, slots=True)
class NotebookEntry:
    """Current projection pointing to the immutable current revision."""

    entry_id: UUID
    revision: NotebookRevision
    status: NotebookEntryStatus
    version: int
    created_at: datetime
    updated_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.entry_id, UUID) or self.entry_id != self.revision.entry_id:
            raise ValueError("entry ID must match its revision")
        if not isinstance(self.status, NotebookEntryStatus):
            raise TypeError("status must be a NotebookEntryStatus")
        if isinstance(self.version, bool) or self.version < 1:
            raise ValueError("version must be positive")
        for name in ("created_at", "updated_at"):
            value = getattr(self, name)
            if not isinstance(value, datetime) or value.utcoffset() is None:
                raise ValueError(f"{name} must be timezone-aware")


@dataclass(frozen=True, slots=True)
class NotebookOverview:
    """Current living overview and explicitly distinguishable read state."""

    notebook_id: UUID | None
    version: int
    status: NotebookReadStatus
    content: str
    entry_ids: tuple[UUID, ...]
    updated_at: datetime

    def __post_init__(self) -> None:
        if self.notebook_id is not None and not isinstance(self.notebook_id, UUID):
            raise TypeError("notebook_id must be UUID or None for an uninitialized empty Notebook")
        if isinstance(self.version, bool) or self.version < 0:
            raise ValueError("version must be non-negative")
        if not isinstance(self.status, NotebookReadStatus):
            raise TypeError("status must be NotebookReadStatus")
        if not isinstance(self.content, str) or len(self.content) > 20_000:
            raise ValueError("overview content is invalid")
        if not isinstance(self.entry_ids, tuple) or len(set(self.entry_ids)) != len(self.entry_ids):
            raise ValueError("entry_ids must be a tuple of unique IDs")
        if not all(isinstance(item, UUID) for item in self.entry_ids):
            raise TypeError("entry_ids must contain UUIDs")
        if not isinstance(self.updated_at, datetime) or self.updated_at.utcoffset() is None:
            raise ValueError("updated_at must be timezone-aware")


@dataclass(frozen=True, slots=True)
class NotebookEntryPage:
    """Owner-scoped active-entry page; page size is not a total recall ceiling."""

    entries: tuple[NotebookEntry, ...]
    next_before_entry_id: UUID | None
    next_before_updated_at: datetime | None

    def __post_init__(self) -> None:
        if not isinstance(self.entries, tuple) or not all(
            isinstance(x, NotebookEntry) for x in self.entries
        ):
            raise TypeError("entries must contain NotebookEntry values")
        if (self.next_before_entry_id is None) != (self.next_before_updated_at is None):
            raise ValueError("entry cursor fields must both be present or absent")
        if self.next_before_entry_id is not None and not isinstance(
            self.next_before_entry_id, UUID
        ):
            raise TypeError("next_before_entry_id must be a UUID")
        if self.next_before_updated_at is not None and (
            not isinstance(self.next_before_updated_at, datetime)
            or self.next_before_updated_at.utcoffset() is None
        ):
            raise ValueError("next_before_updated_at must be timezone-aware")
        if self.next_before_entry_id is not None:
            if not self.entries:
                raise ValueError("a continuation cursor requires a non-empty page")
            last = self.entries[-1]
            if (last.updated_at, last.entry_id) != (
                self.next_before_updated_at,
                self.next_before_entry_id,
            ):
                raise ValueError("continuation cursor must identify the page's last entry")


@dataclass(frozen=True, slots=True)
class NotebookMutationResult:
    """Committed operation outcome; replaying its operation ID is idempotent."""

    notebook_version: int
    entry: NotebookEntry | None
    operation: NotebookOperation
    replayed: bool = False


class NotebookRepository(Protocol):
    """Trusted persistence port; provider details stay out of this module."""

    async def read_overview(self, context: SecurityContext) -> NotebookOverview: ...

    async def list_active_entries(
        self,
        context: SecurityContext,
        *,
        page_size: int = 50,
        before_updated_at: datetime | None = None,
        before_entry_id: UUID | None = None,
    ) -> NotebookEntryPage: ...

    async def get_entry(self, context: SecurityContext, entry_id: UUID) -> NotebookEntry | None: ...

    async def get_revision_by_id(
        self, context: SecurityContext, revision_id: UUID
    ) -> NotebookRevision | None: ...

    async def is_current_revision(self, context: SecurityContext, revision_id: UUID) -> bool: ...

    async def create_entry(
        self,
        context: SecurityContext,
        *,
        operation_id: UUID,
        expected_notebook_version: int,
        kind: NotebookEntryKind,
        title: str,
        content: str,
        source_references: tuple[NotebookSourceReference, ...],
        observed_at: datetime | None = None,
        valid_from: datetime | None = None,
        valid_until: datetime | None = None,
    ) -> NotebookMutationResult: ...

    async def revise_entry(
        self,
        context: SecurityContext,
        *,
        operation_id: UUID,
        entry_id: UUID,
        expected_notebook_version: int,
        expected_entry_version: int,
        kind: NotebookEntryKind,
        title: str,
        content: str,
        source_references: tuple[NotebookSourceReference, ...],
        observed_at: datetime | None = None,
        valid_from: datetime | None = None,
        valid_until: datetime | None = None,
    ) -> NotebookMutationResult: ...

    async def change_entry_status(
        self,
        context: SecurityContext,
        *,
        operation_id: UUID,
        entry_id: UUID,
        expected_notebook_version: int,
        expected_entry_version: int,
        status: NotebookEntryStatus,
    ) -> NotebookMutationResult: ...

    async def update_overview(
        self,
        context: SecurityContext,
        *,
        operation_id: UUID,
        expected_notebook_version: int,
        content: str,
        entry_ids: tuple[UUID, ...],
    ) -> NotebookMutationResult: ...


class SourceReferenceVerifier(Protocol):
    """Resolve source references and student-attributed statements in trusted scope."""

    async def verify(
        self, context: SecurityContext, reference: NotebookSourceReference
    ) -> bool: ...

    async def verify_student_statement(
        self, context: SecurityContext, reference: NotebookSourceReference, statement: str
    ) -> bool: ...


class NotebookCurator:
    """Validate provenance and perform typed Notebook mutations, never arbitrary SQL."""

    def __init__(
        self,
        repository: NotebookRepository,
        verifier: SourceReferenceVerifier,
        *,
        after_revision_commit: Callable[[SecurityContext], Awaitable[int]] | None = None,
    ) -> None:
        if any(
            not callable(getattr(repository, name, None))
            for name in ("create_entry", "revise_entry", "change_entry_status", "update_overview")
        ):
            raise TypeError("repository must implement all Notebook mutations")
        if not callable(getattr(verifier, "verify", None)):
            raise TypeError("verifier must implement source-reference verification")
        if after_revision_commit is not None and not callable(after_revision_commit):
            raise TypeError("after_revision_commit must be callable or None")
        self._repository = repository
        self._verifier = verifier
        self._after_revision_commit = after_revision_commit

    async def create_entry(
        self,
        context: SecurityContext,
        *,
        operation_id: UUID,
        expected_notebook_version: int,
        kind: NotebookEntryKind,
        title: str,
        content: str,
        source_references: tuple[NotebookSourceReference, ...],
        observed_at: datetime | None = None,
        valid_from: datetime | None = None,
        valid_until: datetime | None = None,
    ) -> NotebookMutationResult:
        self._validate_note(
            context, kind, title, content, source_references, observed_at, valid_from, valid_until
        )
        await self._verify_references(
            context,
            source_references,
            content,
            require_student_statement=kind is NotebookEntryKind.DIRECT_STATEMENT,
        )
        result = await self._repository.create_entry(
            context,
            operation_id=operation_id,
            expected_notebook_version=expected_notebook_version,
            kind=kind,
            title=title,
            content=content,
            source_references=source_references,
            observed_at=observed_at,
            valid_from=valid_from,
            valid_until=valid_until,
        )
        await self._dispatch_index_work(context)
        return result

    async def revise_entry(
        self,
        context: SecurityContext,
        *,
        operation_id: UUID,
        entry_id: UUID,
        expected_notebook_version: int,
        expected_entry_version: int,
        kind: NotebookEntryKind,
        title: str,
        content: str,
        source_references: tuple[NotebookSourceReference, ...],
        observed_at: datetime | None = None,
        valid_from: datetime | None = None,
        valid_until: datetime | None = None,
    ) -> NotebookMutationResult:
        self._validate_note(
            context, kind, title, content, source_references, observed_at, valid_from, valid_until
        )
        await self._verify_references(
            context,
            source_references,
            content,
            require_student_statement=kind is NotebookEntryKind.DIRECT_STATEMENT,
        )
        result = await self._repository.revise_entry(
            context,
            operation_id=operation_id,
            entry_id=entry_id,
            expected_notebook_version=expected_notebook_version,
            expected_entry_version=expected_entry_version,
            kind=kind,
            title=title,
            content=content,
            source_references=source_references,
            observed_at=observed_at,
            valid_from=valid_from,
            valid_until=valid_until,
        )
        await self._dispatch_index_work(context)
        return result

    async def dispatch_pending_embedding_work(self, context: SecurityContext) -> int:
        """Drain one bounded owner-scoped outbox page for crash recovery."""
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        dispatch = self._after_revision_commit
        if dispatch is None:
            return 0
        return await dispatch(context)

    async def _dispatch_index_work(self, context: SecurityContext) -> None:
        """Best-effort broker handoff after the source transaction already committed."""
        try:
            await self.dispatch_pending_embedding_work(context)
        except Exception as exc:
            # Never turn a committed Notebook write into an apparent failed write.
            # The transactional row remains pending for a later owner-scoped drain.
            logger.warning(
                "notebook_embedding_dispatch_deferred",
                error_type=type(exc).__name__,
            )

    async def change_entry_status(
        self,
        context: SecurityContext,
        *,
        operation_id: UUID,
        entry_id: UUID,
        expected_notebook_version: int,
        expected_entry_version: int,
        status: NotebookEntryStatus,
    ) -> NotebookMutationResult:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if status not in {NotebookEntryStatus.ARCHIVED, NotebookEntryStatus.DELETED}:
            raise ValueError("only archive and Notebook-specific delete are supported")
        return await self._repository.change_entry_status(
            context,
            operation_id=operation_id,
            entry_id=entry_id,
            expected_notebook_version=expected_notebook_version,
            expected_entry_version=expected_entry_version,
            status=status,
        )

    async def update_overview(
        self,
        context: SecurityContext,
        *,
        operation_id: UUID,
        expected_notebook_version: int,
        content: str,
        entry_ids: tuple[UUID, ...],
    ) -> NotebookMutationResult:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(content, str) or len(content) > 20_000:
            raise ValueError("overview content is invalid")
        if content.strip() and not entry_ids:
            raise NotebookEvidenceError("a non-empty overview must reference Notebook entries")
        return await self._repository.update_overview(
            context,
            operation_id=operation_id,
            expected_notebook_version=expected_notebook_version,
            content=content,
            entry_ids=entry_ids,
        )

    @staticmethod
    def _validate_note(
        context: SecurityContext,
        kind: NotebookEntryKind,
        title: str,
        content: str,
        refs: tuple[NotebookSourceReference, ...],
        observed_at: datetime | None,
        valid_from: datetime | None,
        valid_until: datetime | None,
    ) -> None:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        NotebookRevision(
            revision_id=uuid4(),
            entry_id=uuid4(),
            revision_number=1,
            kind=kind,
            title=title,
            content=content,
            source_references=refs,
            created_at=datetime.now(UTC),
            observed_at=observed_at,
            valid_from=valid_from,
            valid_until=valid_until,
        )

    async def _verify_references(
        self,
        context: SecurityContext,
        refs: tuple[NotebookSourceReference, ...],
        content: str,
        *,
        require_student_statement: bool,
    ) -> None:
        if not isinstance(refs, tuple) or not refs:
            raise NotebookEvidenceError("Notebook changes require source references")
        statement_verified = False
        verify_statement = getattr(self._verifier, "verify_student_statement", None)
        for reference in refs:
            try:
                valid = await self._verifier.verify(context, reference)
                if require_student_statement and callable(verify_statement):
                    statement_verified = statement_verified or await verify_statement(
                        context, reference, content
                    )
            except Exception as exc:
                raise NotebookEvidenceError("source evidence could not be verified") from exc
            if not valid:
                raise NotebookEvidenceError("source reference is not visible in the current scope")
        if require_student_statement and not statement_verified:
            raise NotebookEvidenceError(
                "direct statements require at least one verified student-authored source record"
            )


__all__ = [
    "NotebookConflictError",
    "NotebookEntry",
    "NotebookEntryKind",
    "NotebookEntryPage",
    "NotebookEntryStatus",
    "NotebookError",
    "NotebookMutationResult",
    "NotebookOperation",
    "NotebookOverview",
    "NotebookReadStatus",
    "NotebookRevision",
    "NotebookSourceReference",
    "NotebookCurator",
    "NotebookRepository",
    "NotebookSourceReference",
    "SourceReferenceVerifier",
]

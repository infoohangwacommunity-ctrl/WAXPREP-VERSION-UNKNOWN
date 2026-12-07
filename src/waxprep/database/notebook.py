"""PostgreSQL persistence for private, revisioned Stage 35 Notebooks."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import String, and_, delete, func, insert, or_, select, update
from sqlalchemy import cast as sql_cast
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping

from waxprep.database.embedding_schema import semantic_embeddings
from waxprep.database.embedding_work_schema import notebook_embedding_work
from waxprep.database.notebook_knowledge_schema import (
    knowledge_claims,
    knowledge_items,
)
from waxprep.database.notebook_schema import (
    notebook_entries,
    notebook_operations,
    notebook_overview_revisions,
    notebook_revisions,
    notebook_source_references,
    notebooks,
)
from waxprep.database.postgres import PostgresDatabase
from waxprep.notebook import (
    NotebookConflictError,
    NotebookEntry,
    NotebookEntryKind,
    NotebookEntryPage,
    NotebookEntryStatus,
    NotebookMutationResult,
    NotebookOperation,
    NotebookOverview,
    NotebookReadStatus,
    NotebookRevision,
    NotebookSourceReference,
)
from waxprep.security import SecurityContext

_PAGE_MAX = 100


class PostgresNotebookRepository:
    """Owner-scoped repository with CAS versions and append-only note revisions."""

    def __init__(self, database: PostgresDatabase, *, embedding_work_enabled: bool = False) -> None:
        if not isinstance(embedding_work_enabled, bool):
            raise TypeError("embedding_work_enabled must be boolean")
        self._database = database
        self._embedding_work_enabled = embedding_work_enabled

    async def read_overview(self, context: SecurityContext) -> NotebookOverview:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        async with self._database.authorized_transaction(context) as session:
            notebook = (
                (
                    await session.execute(
                        select(notebooks).where(
                            notebooks.c.tenant_id == context.tenant_id,
                            notebooks.c.owner_principal_id == context.principal_id,
                        )
                    )
                )
                .mappings()
                .first()
            )
            if notebook is None:
                return NotebookOverview(
                    notebook_id=None,
                    version=0,
                    status=NotebookReadStatus.EMPTY,
                    content="",
                    entry_ids=(),
                    updated_at=datetime.now(UTC),
                )
            active = await session.execute(
                select(notebook_entries.c.id).where(
                    notebook_entries.c.notebook_id == notebook["id"],
                    notebook_entries.c.tenant_id == context.tenant_id,
                    notebook_entries.c.owner_principal_id == context.principal_id,
                    notebook_entries.c.status == NotebookEntryStatus.ACTIVE.value,
                )
            )
            active_ids = {row[0] for row in active.all()}
            listed = tuple(UUID(str(value)) for value in notebook["overview_entry_ids"])
            visible_ids = tuple(value for value in listed if value in active_ids)
            status = NotebookReadStatus(notebook["overview_status"])
            if visible_ids != listed and status is not NotebookReadStatus.EMPTY:
                status = NotebookReadStatus.STALE
            if not active_ids and not notebook["overview_content"]:
                status = NotebookReadStatus.EMPTY
            elif status is NotebookReadStatus.EMPTY:
                status = NotebookReadStatus.STALE
            return NotebookOverview(
                notebook_id=notebook["id"],
                version=notebook["version"],
                status=status,
                content=(
                    notebook["overview_content"] if status is NotebookReadStatus.READY else ""
                ),
                entry_ids=visible_ids,
                updated_at=notebook["updated_at"],
            )

    async def list_active_entries(
        self,
        context: SecurityContext,
        *,
        page_size: int = 50,
        before_updated_at: datetime | None = None,
        before_entry_id: UUID | None = None,
    ) -> NotebookEntryPage:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if isinstance(page_size, bool) or not isinstance(page_size, int):
            raise TypeError("page_size must be an integer")
        if not 1 <= page_size <= _PAGE_MAX:
            raise ValueError(f"page_size must be between 1 and {_PAGE_MAX}")
        if (before_updated_at is None) != (before_entry_id is None):
            raise ValueError("entry cursor fields must both be set or absent")
        if before_updated_at is not None and before_updated_at.utcoffset() is None:
            raise ValueError("before_updated_at must be timezone-aware")
        async with self._database.authorized_transaction(context) as session:
            notebook = (
                (
                    await session.execute(
                        select(notebooks).where(
                            notebooks.c.tenant_id == context.tenant_id,
                            notebooks.c.owner_principal_id == context.principal_id,
                        )
                    )
                )
                .mappings()
                .first()
            )
            if notebook is None:
                return NotebookEntryPage((), None, None)
            statement = select(notebook_entries).where(
                notebook_entries.c.notebook_id == notebook["id"],
                notebook_entries.c.tenant_id == context.tenant_id,
                notebook_entries.c.owner_principal_id == context.principal_id,
                notebook_entries.c.status == NotebookEntryStatus.ACTIVE.value,
            )
            if before_updated_at is not None and before_entry_id is not None:
                statement = statement.where(
                    or_(
                        notebook_entries.c.updated_at < before_updated_at,
                        and_(
                            notebook_entries.c.updated_at == before_updated_at,
                            notebook_entries.c.id < before_entry_id,
                        ),
                    )
                )
            result = await session.execute(
                statement.order_by(
                    notebook_entries.c.updated_at.desc(), notebook_entries.c.id.desc()
                ).limit(page_size + 1)
            )
            rows = result.mappings().all()
            more = len(rows) > page_size
            chosen = rows[:page_size]
            entries = tuple([await self._load_entry(session, row) for row in chosen])
            cursor_entry = entries[-1] if more and entries else None
            return NotebookEntryPage(
                entries=entries,
                next_before_entry_id=cursor_entry.entry_id if cursor_entry else None,
                next_before_updated_at=cursor_entry.updated_at if cursor_entry else None,
            )

    async def get_entry(self, context: SecurityContext, entry_id: UUID) -> NotebookEntry | None:
        if not isinstance(context, SecurityContext) or not isinstance(entry_id, UUID):
            raise TypeError("trusted context and entry UUID are required")
        async with self._database.authorized_transaction(context) as session:
            row = (
                (
                    await session.execute(
                        select(notebook_entries).where(
                            notebook_entries.c.id == entry_id,
                            notebook_entries.c.tenant_id == context.tenant_id,
                            notebook_entries.c.owner_principal_id == context.principal_id,
                            notebook_entries.c.status == NotebookEntryStatus.ACTIVE.value,
                        )
                    )
                )
                .mappings()
                .first()
            )
            return None if row is None else await self._load_entry(session, row)

    async def get_revision_by_id(
        self, context: SecurityContext, revision_id: UUID
    ) -> NotebookRevision | None:
        """Resolve one active immutable revision inside its trusted Notebook scope."""
        if not isinstance(context, SecurityContext) or not isinstance(revision_id, UUID):
            raise TypeError("trusted context and revision UUID are required")
        async with self._database.authorized_transaction(context) as session:
            row = (
                (
                    await session.execute(
                        select(notebook_revisions)
                        .join(
                            notebook_entries,
                            and_(
                                notebook_entries.c.id == notebook_revisions.c.entry_id,
                                notebook_entries.c.notebook_id == notebook_revisions.c.notebook_id,
                                notebook_entries.c.tenant_id == notebook_revisions.c.tenant_id,
                                notebook_entries.c.owner_principal_id
                                == notebook_revisions.c.owner_principal_id,
                            ),
                        )
                        .where(
                            notebook_revisions.c.id == revision_id,
                            notebook_revisions.c.tenant_id == context.tenant_id,
                            notebook_revisions.c.owner_principal_id == context.principal_id,
                            notebook_entries.c.status == NotebookEntryStatus.ACTIVE.value,
                        )
                    )
                )
                .mappings()
                .first()
            )
            if row is None:
                return None
            refs = (
                (
                    await session.execute(
                        select(notebook_source_references).where(
                            notebook_source_references.c.revision_id == revision_id,
                            notebook_source_references.c.tenant_id == context.tenant_id,
                            notebook_source_references.c.owner_principal_id == context.principal_id,
                        )
                    )
                )
                .mappings()
                .all()
            )
            return NotebookRevision(
                revision_id=row["id"],
                entry_id=row["entry_id"],
                revision_number=row["revision_number"],
                kind=NotebookEntryKind(row["kind"]),
                title=row["title"],
                content=row["content"],
                source_references=tuple(
                    NotebookSourceReference(
                        source_system=item["source_system"],
                        source_id=item["source_id"],
                        locator=item["source_locator"],
                        source_recorded_at=item["source_recorded_at"],
                    )
                    for item in refs
                ),
                created_at=row["created_at"],
                observed_at=row["observed_at"],
                valid_from=row["valid_from"],
                valid_until=row["valid_until"],
                supersedes_revision_id=row["supersedes_revision_id"],
            )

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
        args: dict[str, object] = {
            "expected_notebook_version": expected_notebook_version,
            "kind": kind.value,
            "title": title,
            "content": content,
            "references": [self._reference_dict(item) for item in source_references],
            "observed_at": observed_at.isoformat() if observed_at else None,
            "valid_from": valid_from.isoformat() if valid_from else None,
            "valid_until": valid_until.isoformat() if valid_until else None,
        }
        return await self._write_entry(
            context,
            operation_id,
            expected_notebook_version,
            None,
            None,
            kind,
            title,
            content,
            source_references,
            observed_at,
            valid_from,
            valid_until,
            args,
        )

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
        args: dict[str, object] = {
            "entry_id": str(entry_id),
            "expected_notebook_version": expected_notebook_version,
            "expected_entry_version": expected_entry_version,
            "kind": kind.value,
            "title": title,
            "content": content,
            "references": [self._reference_dict(item) for item in source_references],
            "observed_at": observed_at.isoformat() if observed_at else None,
            "valid_from": valid_from.isoformat() if valid_from else None,
            "valid_until": valid_until.isoformat() if valid_until else None,
        }
        return await self._write_entry(
            context,
            operation_id,
            expected_notebook_version,
            entry_id,
            expected_entry_version,
            kind,
            title,
            content,
            source_references,
            observed_at,
            valid_from,
            valid_until,
            args,
        )

    async def _write_entry(
        self,
        context: SecurityContext,
        operation_id: UUID,
        expected_notebook_version: int,
        entry_id: UUID | None,
        expected_entry_version: int | None,
        kind: NotebookEntryKind,
        title: str,
        content: str,
        refs: tuple[NotebookSourceReference, ...],
        observed_at: datetime | None,
        valid_from: datetime | None,
        valid_until: datetime | None,
        request: dict[str, object],
    ) -> NotebookMutationResult:
        if not isinstance(context, SecurityContext) or not isinstance(operation_id, UUID):
            raise TypeError("trusted context and UUID operation_id are required")
        digest = self._digest(request)
        operation = NotebookOperation.CREATE if entry_id is None else NotebookOperation.REVISE
        async with self._database.authorized_transaction(context) as session:
            notebook = await self._get_or_create(session, context, for_update=True)
            replay = await self._replay(session, context, notebook, operation_id, digest)
            if replay is not None:
                return replay
            if notebook["version"] != expected_notebook_version:
                raise NotebookConflictError("Notebook changed since the proposal was prepared")
            revision_id = uuid4()
            if entry_id is None:
                entry_id = uuid4()
                revision_number = 1
                await session.execute(
                    insert(notebook_entries).values(
                        id=entry_id,
                        notebook_id=notebook["id"],
                        tenant_id=context.tenant_id,
                        owner_principal_id=context.principal_id,
                        version=1,
                        status=NotebookEntryStatus.ACTIVE.value,
                    )
                )
                previous_revision_id = None
            else:
                row = (
                    (
                        await session.execute(
                            select(notebook_entries)
                            .where(
                                notebook_entries.c.id == entry_id,
                                notebook_entries.c.notebook_id == notebook["id"],
                                notebook_entries.c.tenant_id == context.tenant_id,
                                notebook_entries.c.owner_principal_id == context.principal_id,
                                notebook_entries.c.status != NotebookEntryStatus.DELETED.value,
                            )
                            .with_for_update()
                        )
                    )
                    .mappings()
                    .first()
                )
                if row is None:
                    raise NotebookConflictError("Notebook entry is unavailable in this scope")
                if row["version"] != expected_entry_version:
                    raise NotebookConflictError("Notebook entry changed since it was read")
                revision_number = row["version"] + 1
                previous_revision_id = await session.scalar(
                    select(notebook_revisions.c.id).where(
                        notebook_revisions.c.entry_id == entry_id,
                        notebook_revisions.c.revision_number == row["version"],
                        notebook_revisions.c.tenant_id == context.tenant_id,
                        notebook_revisions.c.owner_principal_id == context.principal_id,
                    )
                )
                await session.execute(
                    update(notebook_entries)
                    .where(
                        notebook_entries.c.id == entry_id,
                        notebook_entries.c.version == expected_entry_version,
                        notebook_entries.c.tenant_id == context.tenant_id,
                        notebook_entries.c.owner_principal_id == context.principal_id,
                    )
                    .values(
                        version=revision_number,
                        status=NotebookEntryStatus.ACTIVE.value,
                        updated_at=func.now(),
                    )
                )
            await session.execute(
                insert(notebook_revisions).values(
                    id=revision_id,
                    entry_id=entry_id,
                    notebook_id=notebook["id"],
                    tenant_id=context.tenant_id,
                    owner_principal_id=context.principal_id,
                    revision_number=revision_number,
                    kind=kind.value,
                    title=title,
                    content=content,
                    observed_at=observed_at,
                    valid_from=valid_from,
                    valid_until=valid_until,
                    supersedes_revision_id=previous_revision_id,
                    operation_id=operation_id,
                )
            )
            if self._embedding_work_enabled:
                # The content-free durable handoff shares this transaction with the
                # revision. A crash can delay indexing but cannot lose the work item.
                await session.execute(
                    pg_insert(notebook_embedding_work)
                    .values(
                        id=uuid4(),
                        tenant_id=context.tenant_id,
                        owner_principal_id=context.principal_id,
                        notebook_id=notebook["id"],
                        entry_id=entry_id,
                        revision_id=revision_id,
                        status="pending",
                    )
                    .on_conflict_do_nothing(index_elements=["revision_id"])
                )
            for ref in refs:
                await session.execute(
                    insert(notebook_source_references).values(
                        id=uuid4(),
                        revision_id=revision_id,
                        entry_id=entry_id,
                        notebook_id=notebook["id"],
                        tenant_id=context.tenant_id,
                        owner_principal_id=context.principal_id,
                        source_system=ref.source_system,
                        source_id=ref.source_id,
                        source_locator=ref.locator,
                        source_recorded_at=ref.source_recorded_at,
                    )
                )
            next_version = expected_notebook_version + 1
            status = notebook["overview_status"]
            if status in {NotebookReadStatus.READY.value, NotebookReadStatus.EMPTY.value}:
                status = NotebookReadStatus.STALE.value
            await session.execute(
                update(notebooks)
                .where(
                    notebooks.c.id == notebook["id"],
                    notebooks.c.version == expected_notebook_version,
                    notebooks.c.tenant_id == context.tenant_id,
                    notebooks.c.owner_principal_id == context.principal_id,
                )
                .values(version=next_version, overview_status=status, updated_at=func.now())
            )
            await session.execute(
                insert(notebook_operations).values(
                    operation_id=operation_id,
                    notebook_id=notebook["id"],
                    tenant_id=context.tenant_id,
                    owner_principal_id=context.principal_id,
                    operation=operation.value,
                    entry_id=entry_id,
                    notebook_version=next_version,
                    request_hash=digest,
                )
            )
            entry_row = (
                (
                    await session.execute(
                        select(notebook_entries).where(
                            notebook_entries.c.id == entry_id,
                            notebook_entries.c.tenant_id == context.tenant_id,
                            notebook_entries.c.owner_principal_id == context.principal_id,
                        )
                    )
                )
                .mappings()
                .one()
            )
            entry = await self._load_entry(session, entry_row)
            return NotebookMutationResult(next_version, entry, operation)

    async def is_current_revision(self, context: SecurityContext, revision_id: UUID) -> bool:
        """Check that a queued revision is still the active entry projection."""
        if not isinstance(context, SecurityContext) or not isinstance(revision_id, UUID):
            raise TypeError("trusted context and revision UUID are required")
        async with self._database.authorized_transaction(context) as session:
            result = await session.scalar(
                select(notebook_entries.c.id)
                .join(
                    notebook_revisions,
                    and_(
                        notebook_revisions.c.entry_id == notebook_entries.c.id,
                        notebook_revisions.c.notebook_id == notebook_entries.c.notebook_id,
                        notebook_revisions.c.tenant_id == notebook_entries.c.tenant_id,
                        notebook_revisions.c.owner_principal_id
                        == notebook_entries.c.owner_principal_id,
                        notebook_revisions.c.revision_number == notebook_entries.c.version,
                    ),
                )
                .where(
                    notebook_revisions.c.id == revision_id,
                    notebook_entries.c.tenant_id == context.tenant_id,
                    notebook_entries.c.owner_principal_id == context.principal_id,
                    notebook_entries.c.status == NotebookEntryStatus.ACTIVE.value,
                )
            )
        return result is not None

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
        if status not in {NotebookEntryStatus.ARCHIVED, NotebookEntryStatus.DELETED}:
            raise ValueError("status change supports only archive or delete")
        operation = (
            NotebookOperation.ARCHIVE
            if status is NotebookEntryStatus.ARCHIVED
            else NotebookOperation.DELETE
        )
        digest = self._digest({
            "entry_id": str(entry_id),
            "status": status.value,
            "expected_notebook_version": expected_notebook_version,
            "expected_entry_version": expected_entry_version,
        })
        async with self._database.authorized_transaction(context) as session:
            notebook = await self._get_or_create(session, context, for_update=True)
            replay = await self._replay(session, context, notebook, operation_id, digest)
            if replay is not None:
                return replay
            if notebook["version"] != expected_notebook_version:
                raise NotebookConflictError("Notebook changed since the proposal was prepared")
            row = (
                (
                    await session.execute(
                        select(notebook_entries)
                        .where(
                            notebook_entries.c.id == entry_id,
                            notebook_entries.c.notebook_id == notebook["id"],
                            notebook_entries.c.tenant_id == context.tenant_id,
                            notebook_entries.c.owner_principal_id == context.principal_id,
                            notebook_entries.c.status != NotebookEntryStatus.DELETED.value,
                        )
                        .with_for_update()
                    )
                )
                .mappings()
                .first()
            )
            if row is None or row["version"] != expected_entry_version:
                raise NotebookConflictError("Notebook entry changed or is unavailable")
            if status is NotebookEntryStatus.DELETED:
                # Stage 36 claims are Notebook-derived too. Remove each relationship
                # touching an item anchored to this entry before its endpoint row goes.
                item_ids = select(knowledge_items.c.id).where(
                    knowledge_items.c.notebook_entry_id == entry_id,
                    knowledge_items.c.notebook_id == notebook["id"],
                    knowledge_items.c.tenant_id == context.tenant_id,
                    knowledge_items.c.owner_principal_id == context.principal_id,
                )
                deleted_claim_ids = select(knowledge_claims.c.id).where(
                    knowledge_claims.c.notebook_id == notebook["id"],
                    knowledge_claims.c.tenant_id == context.tenant_id,
                    knowledge_claims.c.owner_principal_id == context.principal_id,
                    or_(
                        knowledge_claims.c.subject_item_id.in_(item_ids),
                        knowledge_claims.c.object_item_id.in_(item_ids),
                    ),
                )
                # A surviving claim may retain a supersedes pointer to one of
                # the claims being removed. Clear only that historical pointer
                # before deletion to satisfy the self-FK without deleting an
                # unrelated claim from another active entry.
                await session.execute(
                    update(knowledge_claims)
                    .where(
                        knowledge_claims.c.notebook_id == notebook["id"],
                        knowledge_claims.c.tenant_id == context.tenant_id,
                        knowledge_claims.c.owner_principal_id == context.principal_id,
                        knowledge_claims.c.supersedes_claim_id.in_(deleted_claim_ids),
                    )
                    .values(supersedes_claim_id=None)
                )
                await session.execute(
                    delete(knowledge_claims).where(
                        knowledge_claims.c.id.in_(deleted_claim_ids),
                        knowledge_claims.c.notebook_id == notebook["id"],
                        knowledge_claims.c.tenant_id == context.tenant_id,
                        knowledge_claims.c.owner_principal_id == context.principal_id,
                    )
                )
                await session.execute(
                    delete(knowledge_items).where(
                        knowledge_items.c.notebook_entry_id == entry_id,
                        knowledge_items.c.notebook_id == notebook["id"],
                        knowledge_items.c.tenant_id == context.tenant_id,
                        knowledge_items.c.owner_principal_id == context.principal_id,
                    )
                )
                # Remove all note/revision/provenance content; retain only a content-free
                # tombstone preventing stale overview or retried work from resurrecting it.
                await session.execute(
                    update(notebook_entries)
                    .where(
                        notebook_entries.c.id == entry_id,
                        notebook_entries.c.tenant_id == context.tenant_id,
                        notebook_entries.c.owner_principal_id == context.principal_id,
                    )
                    .values(version=row["version"] + 1, status=status.value, updated_at=func.now())
                )
                deleted_revision_ids = select(sql_cast(notebook_revisions.c.id, String())).where(
                    notebook_revisions.c.entry_id == entry_id,
                    notebook_revisions.c.tenant_id == context.tenant_id,
                    notebook_revisions.c.owner_principal_id == context.principal_id,
                )
                await session.execute(
                    delete(semantic_embeddings).where(
                        semantic_embeddings.c.tenant_id == context.tenant_id,
                        semantic_embeddings.c.owner_principal_id == context.principal_id,
                        semantic_embeddings.c.source_system == "student_notebook_revision",
                        semantic_embeddings.c.source_id.in_(deleted_revision_ids),
                    )
                )
                await session.execute(
                    notebook_revisions.delete().where(
                        notebook_revisions.c.entry_id == entry_id,
                        notebook_revisions.c.tenant_id == context.tenant_id,
                        notebook_revisions.c.owner_principal_id == context.principal_id,
                    )
                )
                # A content-free tombstone remains to block stale replay, while all
                # overview copies and revisions that could resurrect deleted text go.
                await session.execute(
                    notebook_overview_revisions.delete().where(
                        notebook_overview_revisions.c.notebook_id == notebook["id"],
                        notebook_overview_revisions.c.tenant_id == context.tenant_id,
                        notebook_overview_revisions.c.owner_principal_id == context.principal_id,
                    )
                )
                await session.execute(
                    update(notebooks)
                    .where(
                        notebooks.c.id == notebook["id"],
                        notebooks.c.tenant_id == context.tenant_id,
                        notebooks.c.owner_principal_id == context.principal_id,
                    )
                    .values(
                        overview_content="",
                        overview_entry_ids=[],
                        overview_status=NotebookReadStatus.STALE.value,
                    )
                )
                entry = None
            else:
                updated = await session.execute(
                    update(notebook_entries)
                    .where(
                        notebook_entries.c.id == entry_id,
                        notebook_entries.c.version == expected_entry_version,
                        notebook_entries.c.tenant_id == context.tenant_id,
                        notebook_entries.c.owner_principal_id == context.principal_id,
                    )
                    .values(status=status.value, updated_at=func.now())
                    .returning(*notebook_entries.c)
                )
                entry = await self._load_entry(session, updated.mappings().one())
            next_version = expected_notebook_version + 1
            new_status = notebook["overview_status"]
            if new_status in {NotebookReadStatus.READY.value, NotebookReadStatus.EMPTY.value}:
                new_status = NotebookReadStatus.STALE.value
            await session.execute(
                update(notebooks)
                .where(
                    notebooks.c.id == notebook["id"],
                    notebooks.c.version == expected_notebook_version,
                    notebooks.c.tenant_id == context.tenant_id,
                    notebooks.c.owner_principal_id == context.principal_id,
                )
                .values(version=next_version, overview_status=new_status, updated_at=func.now())
            )
            await session.execute(
                insert(notebook_operations).values(
                    operation_id=operation_id,
                    notebook_id=notebook["id"],
                    tenant_id=context.tenant_id,
                    owner_principal_id=context.principal_id,
                    operation=operation.value,
                    entry_id=entry_id,
                    notebook_version=next_version,
                    request_hash=digest,
                )
            )
            return NotebookMutationResult(next_version, entry, operation)

    async def update_overview(
        self,
        context: SecurityContext,
        *,
        operation_id: UUID,
        expected_notebook_version: int,
        content: str,
        entry_ids: tuple[UUID, ...],
    ) -> NotebookMutationResult:
        if not isinstance(entry_ids, tuple) or len(set(entry_ids)) != len(entry_ids):
            raise ValueError("entry_ids must be a tuple of unique IDs")
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(content, str) or len(content) > 20_000:
            raise ValueError("overview content is invalid")
        if content.strip() and not entry_ids:
            raise ValueError("a non-empty overview must reference Notebook entries")
        digest = self._digest({
            "expected_notebook_version": expected_notebook_version,
            "content": content,
            "entry_ids": [str(x) for x in entry_ids],
        })
        async with self._database.authorized_transaction(context) as session:
            notebook = await self._get_or_create(session, context, for_update=True)
            replay = await self._replay(session, context, notebook, operation_id, digest)
            if replay is not None:
                return replay
            if notebook["version"] != expected_notebook_version:
                raise NotebookConflictError("Notebook changed since the overview was prepared")
            if entry_ids:
                found = await session.execute(
                    select(notebook_entries.c.id).where(
                        notebook_entries.c.id.in_(entry_ids),
                        notebook_entries.c.notebook_id == notebook["id"],
                        notebook_entries.c.tenant_id == context.tenant_id,
                        notebook_entries.c.owner_principal_id == context.principal_id,
                        notebook_entries.c.status == NotebookEntryStatus.ACTIVE.value,
                    )
                )
                if set(found.scalars().all()) != set(entry_ids):
                    raise NotebookConflictError(
                        "overview references an inactive or out-of-scope entry"
                    )
            next_version = expected_notebook_version + 1
            await session.execute(
                insert(notebook_overview_revisions).values(
                    id=uuid4(),
                    notebook_id=notebook["id"],
                    tenant_id=context.tenant_id,
                    owner_principal_id=context.principal_id,
                    revision_number=next_version,
                    content=content,
                    entry_ids=[str(x) for x in entry_ids],
                    operation_id=operation_id,
                )
            )
            await session.execute(
                update(notebooks)
                .where(
                    notebooks.c.id == notebook["id"],
                    notebooks.c.version == expected_notebook_version,
                    notebooks.c.tenant_id == context.tenant_id,
                    notebooks.c.owner_principal_id == context.principal_id,
                )
                .values(
                    version=next_version,
                    overview_content=content,
                    overview_entry_ids=[str(x) for x in entry_ids],
                    overview_status=NotebookReadStatus.READY.value
                    if content or entry_ids
                    else NotebookReadStatus.EMPTY.value,
                    updated_at=func.now(),
                )
            )
            await session.execute(
                insert(notebook_operations).values(
                    operation_id=operation_id,
                    notebook_id=notebook["id"],
                    tenant_id=context.tenant_id,
                    owner_principal_id=context.principal_id,
                    operation=NotebookOperation.OVERVIEW.value,
                    entry_id=None,
                    notebook_version=next_version,
                    request_hash=digest,
                )
            )
            return NotebookMutationResult(next_version, None, NotebookOperation.OVERVIEW)

    async def _get_or_create(
        self, session: Any, context: SecurityContext, *, for_update: bool = False
    ) -> RowMapping:
        await session.execute(
            pg_insert(notebooks)
            .values(
                id=uuid4(),
                tenant_id=context.tenant_id,
                owner_principal_id=context.principal_id,
            )
            .on_conflict_do_nothing(
                index_elements=[notebooks.c.tenant_id, notebooks.c.owner_principal_id]
            )
        )
        statement = select(notebooks).where(
            notebooks.c.tenant_id == context.tenant_id,
            notebooks.c.owner_principal_id == context.principal_id,
        )
        if for_update:
            statement = statement.with_for_update()
        row = (await session.execute(statement)).mappings().one()
        return cast(RowMapping, row)

    async def _load_entry(self, session: Any, row: RowMapping) -> NotebookEntry:
        revision_row = (
            (
                await session.execute(
                    select(notebook_revisions).where(
                        notebook_revisions.c.entry_id == row["id"],
                        notebook_revisions.c.revision_number == row["version"],
                        notebook_revisions.c.tenant_id == row["tenant_id"],
                        notebook_revisions.c.owner_principal_id == row["owner_principal_id"],
                    )
                )
            )
            .mappings()
            .first()
        )
        if revision_row is None:
            raise NotebookConflictError("current Notebook revision is unavailable")
        ref_rows = (
            (
                await session.execute(
                    select(notebook_source_references).where(
                        notebook_source_references.c.revision_id == revision_row["id"],
                        notebook_source_references.c.tenant_id == row["tenant_id"],
                        notebook_source_references.c.owner_principal_id
                        == row["owner_principal_id"],
                    )
                )
            )
            .mappings()
            .all()
        )
        refs = tuple(
            NotebookSourceReference(
                source_system=item["source_system"],
                source_id=item["source_id"],
                locator=item["source_locator"],
                source_recorded_at=item["source_recorded_at"],
            )
            for item in ref_rows
        )
        revision = NotebookRevision(
            revision_id=revision_row["id"],
            entry_id=row["id"],
            revision_number=revision_row["revision_number"],
            kind=NotebookEntryKind(revision_row["kind"]),
            title=revision_row["title"],
            content=revision_row["content"],
            source_references=refs,
            created_at=revision_row["created_at"],
            observed_at=revision_row["observed_at"],
            valid_from=revision_row["valid_from"],
            valid_until=revision_row["valid_until"],
            supersedes_revision_id=revision_row["supersedes_revision_id"],
        )
        return NotebookEntry(
            row["id"],
            revision,
            NotebookEntryStatus(row["status"]),
            row["version"],
            row["created_at"],
            row["updated_at"],
        )

    async def _replay(
        self,
        session: Any,
        context: SecurityContext,
        notebook: RowMapping,
        operation_id: UUID,
        digest: str,
    ) -> NotebookMutationResult | None:
        row = (
            (
                await session.execute(
                    select(notebook_operations).where(
                        notebook_operations.c.operation_id == operation_id,
                        notebook_operations.c.notebook_id == notebook["id"],
                        notebook_operations.c.tenant_id == context.tenant_id,
                        notebook_operations.c.owner_principal_id == context.principal_id,
                    )
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        if row["request_hash"] != digest:
            raise NotebookConflictError("idempotency key was reused with different input")
        entry = None
        if row["entry_id"] is not None:
            entry_row = (
                (
                    await session.execute(
                        select(notebook_entries).where(
                            notebook_entries.c.id == row["entry_id"],
                            notebook_entries.c.tenant_id == context.tenant_id,
                            notebook_entries.c.owner_principal_id == context.principal_id,
                            notebook_entries.c.status != NotebookEntryStatus.DELETED.value,
                        )
                    )
                )
                .mappings()
                .first()
            )
            if entry_row is not None:
                entry = await self._load_entry(session, entry_row)
        return NotebookMutationResult(
            row["notebook_version"], entry, NotebookOperation(row["operation"]), replayed=True
        )

    @staticmethod
    def _digest(value: dict[str, object]) -> str:
        encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    @staticmethod
    def _reference_dict(value: NotebookSourceReference) -> dict[str, object]:
        return {
            "source_system": value.source_system,
            "source_id": value.source_id,
            "locator": value.locator,
            "source_recorded_at": value.source_recorded_at.isoformat()
            if value.source_recorded_at
            else None,
        }

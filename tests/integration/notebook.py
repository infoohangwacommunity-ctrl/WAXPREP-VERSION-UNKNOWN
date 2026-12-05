"""Live PostgreSQL Stage 35 persistence, scope, CAS, idempotency and lifecycle checks."""

from __future__ import annotations

import asyncio
from datetime import datetime
from secrets import token_hex
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine

from waxprep.config import Settings
from waxprep.context.notebook_sources import ConversationHistoryNotebookVerifier
from waxprep.conversation_history import ConversationSpeaker
from waxprep.database.conversation_history import PostgresConversationHistoryRepository
from waxprep.database.notebook import PostgresNotebookRepository
from waxprep.database.postgres import PostgresDatabase
from waxprep.notebook import (
    NotebookConflictError,
    NotebookCurator,
    NotebookEntryKind,
    NotebookEntryStatus,
    NotebookEvidenceError,
    NotebookOperation,
    NotebookReadStatus,
    NotebookSourceReference,
)
from waxprep.security import SecurityContext


async def exercise_live_student_notebook(url: str) -> None:
    """Exercise real source resolution and Notebook mutations as a restricted role."""
    admin_engine = create_async_engine(url, connect_args={"ssl": "disable", "timeout": 5})
    role = f"w35_{uuid4().hex[:12]}"
    password = token_hex(32)
    database: PostgresDatabase | None = None
    owner, peer, other = uuid4(), uuid4(), uuid4()
    tenant, other_tenant = uuid4(), uuid4()
    owner_context = SecurityContext(owner, tenant)
    peer_context = SecurityContext(peer, tenant)
    other_context = SecurityContext(other, other_tenant)
    conversation_id = None
    entry_id = None
    try:
        async with admin_engine.begin() as connection:
            await connection.execute(
                text(
                    f'''CREATE ROLE "{role}" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                NOINHERIT NOBYPASSRLS PASSWORD '{password}' '''
                )
            )
            await connection.execute(text(f'GRANT USAGE ON SCHEMA waxprep TO "{role}"'))
            for table in (
                "student_notebooks",
                "student_notebook_entries",
                "student_notebook_revisions",
                "student_notebook_source_references",
                "student_notebook_overview_revisions",
                "student_notebook_operations",
            ):
                await connection.execute(
                    text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON waxprep.{table} TO "{role}"')
                )
            await connection.execute(
                text(f'GRANT SELECT, INSERT ON waxprep.conversations TO "{role}"')
            )
            await connection.execute(
                text(f'GRANT UPDATE (last_record_order) ON waxprep.conversations TO "{role}"')
            )
            await connection.execute(
                text(f'GRANT SELECT, INSERT ON waxprep.conversation_records TO "{role}"')
            )
            await connection.execute(
                text(f'GRANT SELECT (id, status) ON waxprep.principals TO "{role}"')
            )
            await connection.execute(
                text(
                    f'''GRANT SELECT (principal_id, tenant_id, status)
                ON waxprep.tenant_memberships TO "{role}"'''
                )
            )
            await connection.execute(
                text("INSERT INTO waxprep.principals (id, status) VALUES (:id, 'active')"),
                [{"id": owner}, {"id": peer}, {"id": other}],
            )
            await connection.execute(
                text("INSERT INTO waxprep.tenants (id) VALUES (:id)"),
                [{"id": tenant}, {"id": other_tenant}],
            )
            await connection.execute(
                text(
                    "INSERT INTO waxprep.tenant_memberships "
                    "(tenant_id, principal_id, role, status) "
                    "VALUES (:tenant, :principal, 'member', 'active')"
                ),
                [
                    {"tenant": tenant, "principal": owner},
                    {"tenant": tenant, "principal": peer},
                    {"tenant": other_tenant, "principal": other},
                ],
            )
            rls = await connection.execute(
                text(
                    "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                    "WHERE oid IN ('waxprep.student_notebooks'::regclass, "
                    "'waxprep.student_notebook_entries'::regclass, "
                    "'waxprep.student_notebook_revisions'::regclass, "
                    "'waxprep.student_notebook_source_references'::regclass, "
                    "'waxprep.student_notebook_overview_revisions'::regclass, "
                    "'waxprep.student_notebook_operations'::regclass) ORDER BY relname"
                )
            )
            assert all(enabled and forced for _, enabled, forced in rls.all())

        app_url = (
            make_url(url)
            .set(username=role, password=password)
            .render_as_string(hide_password=False)
        )
        database = PostgresDatabase(
            Settings(
                database_enabled=True,
                database_url=SecretStr(app_url),
                database_tls_mode="disable",
                database_pool_size=4,
                database_max_overflow=0,
            )
        )
        await database.start()
        history = PostgresConversationHistoryRepository(database)
        notebook = PostgresNotebookRepository(database)
        curator = NotebookCurator(notebook, ConversationHistoryNotebookVerifier(history))
        with pytest.raises(TypeError, match="SecurityContext"):
            await notebook.read_overview(object())  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="SecurityContext"):
            await notebook.list_active_entries(object())  # type: ignore[arg-type]
        for invalid_size, error in ((True, TypeError), (101, ValueError), (0, ValueError)):
            with pytest.raises(error):
                await notebook.list_active_entries(owner_context, page_size=invalid_size)
        with pytest.raises(ValueError, match="cursor fields"):
            await notebook.list_active_entries(owner_context, before_entry_id=uuid4())
        with pytest.raises(ValueError, match="timezone-aware"):
            await notebook.list_active_entries(
                owner_context, before_updated_at=datetime(2026, 1, 1), before_entry_id=uuid4()
            )
        with pytest.raises(TypeError, match="entry UUID"):
            await notebook.get_entry(owner_context, "not-a-uuid")  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="trusted context"):
            await notebook.create_entry(
                object(),
                operation_id=uuid4(),
                expected_notebook_version=0,
                kind=NotebookEntryKind.OBSERVATION,
                title="x",
                content="y",
                source_references=(),
            )  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="operation_id"):
            await notebook.create_entry(
                owner_context,
                operation_id=object(),
                expected_notebook_version=0,
                kind=NotebookEntryKind.OBSERVATION,
                title="x",
                content="y",
                source_references=(),
            )  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="archive or delete"):
            await notebook.change_entry_status(
                owner_context,
                operation_id=uuid4(),
                entry_id=uuid4(),
                expected_notebook_version=0,
                expected_entry_version=1,
                status=NotebookEntryStatus.ACTIVE,
            )
        with pytest.raises(ValueError, match="tuple of unique IDs"):
            await notebook.update_overview(
                owner_context,
                operation_id=uuid4(),
                expected_notebook_version=0,
                content="",
                entry_ids=[uuid4()],
            )  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="SecurityContext"):
            await notebook.update_overview(
                object(),
                operation_id=uuid4(),
                expected_notebook_version=0,
                content="",
                entry_ids=(),
            )  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="overview content"):
            await notebook.update_overview(
                owner_context,
                operation_id=uuid4(),
                expected_notebook_version=0,
                content="x" * 20_001,
                entry_ids=(),
            )
        with pytest.raises(ValueError, match="must reference"):
            await notebook.update_overview(
                owner_context,
                operation_id=uuid4(),
                expected_notebook_version=0,
                content="orphan overview",
                entry_ids=(),
            )
        conversation = await history.create_conversation(owner_context)
        conversation_id = conversation.conversation_id
        record = await history.append_record(
            owner_context,
            conversation_id,
            ConversationSpeaker.PARTICIPANT,
            "I understand difficult ideas better when I see a worked example first.",
        )
        reference = NotebookSourceReference(
            "conversation_history",
            str(record.record_id),
            f"conversation:{conversation_id}:order:{record.order_number}",
            record.recorded_at,
        )
        empty = await notebook.read_overview(owner_context)
        assert empty.status is NotebookReadStatus.EMPTY and empty.version == 0
        created = await curator.create_entry(
            owner_context,
            operation_id=uuid4(),
            expected_notebook_version=empty.version,
            kind=NotebookEntryKind.DIRECT_STATEMENT,
            title="Student's exact statement",
            content="I understand difficult ideas better when I see a worked example first.",
            source_references=(reference,),
            observed_at=record.recorded_at,
        )
        assert created.operation is NotebookOperation.CREATE
        assert created.entry is not None
        entry_id = created.entry.entry_id
        assert created.entry.revision.kind is NotebookEntryKind.DIRECT_STATEMENT
        assert created.entry.revision.source_references == (reference,)
        async with database.authorized_transaction(owner_context) as session:
            persisted = await notebook._get_or_create(session, owner_context)
            assert persisted["owner_principal_id"] == owner
        with pytest.raises(NotebookEvidenceError, match="student-authored"):
            await curator.create_entry(
                owner_context,
                operation_id=uuid4(),
                expected_notebook_version=created.notebook_version,
                kind=NotebookEntryKind.DIRECT_STATEMENT,
                title="Fabricated attribution",
                content="The student says they dislike mathematics, which is unsupported.",
                source_references=(reference,),
            )
        owner_page = await notebook.list_active_entries(owner_context)
        assert tuple(item.entry_id for item in owner_page.entries) == (entry_id,)
        assert await notebook.get_entry(peer_context, entry_id) is None
        assert await notebook.get_entry(other_context, entry_id) is None
        assert (await notebook.list_active_entries(peer_context)).entries == ()
        assert (await notebook.list_active_entries(other_context)).entries == ()

        # An overview referencing active notes becomes stale after archiving them.
        overview_before = await notebook.read_overview(owner_context)
        await curator.update_overview(
            owner_context,
            operation_id=uuid4(),
            expected_notebook_version=overview_before.version,
            content="Current note overview.",
            entry_ids=(entry_id,),
        )
        assert (await notebook.read_overview(owner_context)).status is NotebookReadStatus.READY
        current_version = (await notebook.read_overview(owner_context)).version
        archived_from_empty = await curator.change_entry_status(
            owner_context,
            operation_id=uuid4(),
            entry_id=entry_id,
            expected_notebook_version=current_version,
            expected_entry_version=created.entry.version,
            status=NotebookEntryStatus.ARCHIVED,
        )
        assert archived_from_empty.entry is not None
        assert (await notebook.read_overview(owner_context)).status is NotebookReadStatus.STALE
        reactivated_from_empty = await curator.revise_entry(
            owner_context,
            operation_id=uuid4(),
            entry_id=entry_id,
            expected_notebook_version=archived_from_empty.notebook_version,
            expected_entry_version=archived_from_empty.entry.version,
            kind=NotebookEntryKind.OBSERVATION,
            title="Reactivated evidence",
            content="The note is active again after a new revision.",
            source_references=(reference,),
        )
        assert reactivated_from_empty.entry is not None
        stale_archive = await curator.change_entry_status(
            owner_context,
            operation_id=uuid4(),
            entry_id=entry_id,
            expected_notebook_version=reactivated_from_empty.notebook_version,
            expected_entry_version=reactivated_from_empty.entry.version,
            status=NotebookEntryStatus.ARCHIVED,
        )
        assert stale_archive.entry is not None
        assert (await notebook.read_overview(owner_context)).status is NotebookReadStatus.STALE
        reactivated_after_stale_archive = await curator.revise_entry(
            owner_context,
            operation_id=uuid4(),
            entry_id=entry_id,
            expected_notebook_version=stale_archive.notebook_version,
            expected_entry_version=stale_archive.entry.version,
            kind=NotebookEntryKind.OBSERVATION,
            title="Reactivated after stale overview",
            content="A second revision reactivates the archived note.",
            source_references=(reference,),
        )
        assert reactivated_after_stale_archive.entry is not None
        current_version = reactivated_after_stale_archive.notebook_version
        with pytest.raises(NotebookConflictError, match="current Notebook"):
            async with database.authorized_transaction(owner_context) as session:
                await notebook._load_entry(
                    session,
                    {
                        "id": entry_id,
                        "version": 999,
                        "tenant_id": tenant,
                        "owner_principal_id": owner,
                    },
                )

        # Optimistic CAS rejects stale competing writes; a repeated operation ID
        # returns the original result, while reusing it with other inputs conflicts.
        op_id = uuid4()
        first_proposal = dict(
            operation_id=op_id,
            entry_id=entry_id,
            expected_notebook_version=current_version,
            expected_entry_version=reactivated_after_stale_archive.entry.version,
            kind=NotebookEntryKind.OBSERVATION,
            title="Revised evidence",
            content="A revised observation grounded in the same source.",
            source_references=(reference,),
        )
        revised = await curator.revise_entry(owner_context, **first_proposal)
        assert revised.entry is not None and revised.entry.revision.revision_number == 4
        replay = await curator.revise_entry(owner_context, **first_proposal)
        assert replay.replayed is True and replay.entry == revised.entry
        with pytest.raises(NotebookConflictError, match="entry changed"):
            await curator.revise_entry(
                owner_context,
                **(
                    first_proposal
                    | {
                        "operation_id": uuid4(),
                        "expected_notebook_version": revised.notebook_version,
                        "expected_entry_version": 1,
                    }
                ),
            )
        with pytest.raises(NotebookConflictError, match="unavailable in this scope"):
            await curator.revise_entry(
                owner_context,
                operation_id=uuid4(),
                entry_id=uuid4(),
                expected_notebook_version=revised.notebook_version,
                expected_entry_version=1,
                kind=NotebookEntryKind.OBSERVATION,
                title="Unknown entry",
                content="Cannot revise an unknown or out-of-scope entry.",
                source_references=(reference,),
            )
        with pytest.raises(NotebookConflictError, match="idempotency key"):
            await curator.revise_entry(
                owner_context, **(first_proposal | {"content": "different content"})
            )
        with pytest.raises(NotebookConflictError, match="changed since"):
            await curator.revise_entry(
                owner_context, **(first_proposal | {"operation_id": uuid4()})
            )

        # Two writers read the same notebook version. Row locking plus the CAS
        # allows one, rejects the stale contender and preserves the winner.
        current = await notebook.read_overview(owner_context)
        active = await notebook.get_entry(owner_context, entry_id)
        assert active is not None

        async def competing(content: str):
            return await curator.revise_entry(
                owner_context,
                operation_id=uuid4(),
                entry_id=entry_id,
                expected_notebook_version=current.version,
                expected_entry_version=active.version,
                kind=NotebookEntryKind.OBSERVATION,
                title="Concurrent update",
                content=content,
                source_references=(reference,),
            )

        outcomes = await asyncio.gather(
            competing("first concurrent version"),
            competing("second concurrent version"),
            return_exceptions=True,
        )
        assert sum(not isinstance(item, BaseException) for item in outcomes) == 1
        assert sum(isinstance(item, NotebookConflictError) for item in outcomes) == 1
        winner = await notebook.get_entry(owner_context, entry_id)
        assert winner is not None
        assert winner.revision.content in {"first concurrent version", "second concurrent version"}

        current = await notebook.read_overview(owner_context)
        active = await notebook.get_entry(owner_context, entry_id)
        assert active is not None
        await curator.update_overview(
            owner_context,
            operation_id=uuid4(),
            expected_notebook_version=current.version,
            content="Current note before archive.",
            entry_ids=(entry_id,),
        )
        current = await notebook.read_overview(owner_context)
        active = await notebook.get_entry(owner_context, entry_id)
        assert active is not None
        await curator.update_overview(
            owner_context,
            operation_id=uuid4(),
            expected_notebook_version=current.version,
            content="",
            entry_ids=(),
        )
        current = await notebook.read_overview(owner_context)
        active = await notebook.get_entry(owner_context, entry_id)
        assert active is not None and current.status is NotebookReadStatus.STALE
        with pytest.raises(NotebookConflictError, match="Notebook changed"):
            await notebook.change_entry_status(
                owner_context,
                operation_id=uuid4(),
                entry_id=entry_id,
                expected_notebook_version=current.version - 1,
                expected_entry_version=active.version,
                status=NotebookEntryStatus.ARCHIVED,
            )
        with pytest.raises(NotebookConflictError, match="unavailable"):
            await notebook.change_entry_status(
                owner_context,
                operation_id=uuid4(),
                entry_id=uuid4(),
                expected_notebook_version=current.version,
                expected_entry_version=1,
                status=NotebookEntryStatus.ARCHIVED,
            )
        archive_operation_id = uuid4()
        archived = await curator.change_entry_status(
            owner_context,
            operation_id=archive_operation_id,
            entry_id=entry_id,
            expected_notebook_version=current.version,
            expected_entry_version=active.version,
            status=NotebookEntryStatus.ARCHIVED,
        )
        assert archived.entry is not None
        assert archived.entry.status is NotebookEntryStatus.ARCHIVED
        archive_replay = await curator.change_entry_status(
            owner_context,
            operation_id=archive_operation_id,
            entry_id=entry_id,
            expected_notebook_version=current.version,
            expected_entry_version=active.version,
            status=NotebookEntryStatus.ARCHIVED,
        )
        assert archive_replay.replayed and archive_replay.entry == archived.entry
        assert (await notebook.list_active_entries(owner_context)).entries == ()
        assert (await notebook.read_overview(owner_context)).status is NotebookReadStatus.EMPTY

        # Re-activate by a new supported revision, then delete Notebook-only data.
        await curator.revise_entry(
            owner_context,
            operation_id=uuid4(),
            entry_id=entry_id,
            expected_notebook_version=archived.notebook_version,
            expected_entry_version=archived.entry.version,
            kind=NotebookEntryKind.RECOMMENDATION,
            title="Future suggestion",
            content="Consider offering a worked example before the abstract explanation.",
            source_references=(reference,),
        )
        overview = await notebook.read_overview(owner_context)
        refreshed_entry = await notebook.get_entry(owner_context, entry_id)
        assert refreshed_entry is not None
        with pytest.raises(NotebookConflictError, match="overview was prepared"):
            await notebook.update_overview(
                owner_context,
                operation_id=uuid4(),
                expected_notebook_version=overview.version - 1,
                content="stale overview",
                entry_ids=(entry_id,),
            )
        with pytest.raises(NotebookConflictError, match="inactive or out-of-scope"):
            await notebook.update_overview(
                owner_context,
                operation_id=uuid4(),
                expected_notebook_version=overview.version,
                content="wrong entry",
                entry_ids=(uuid4(),),
            )
        overview_operation_id = uuid4()
        await curator.update_overview(
            owner_context,
            operation_id=overview_operation_id,
            expected_notebook_version=overview.version,
            content="This learner benefits from examples.",
            entry_ids=(entry_id,),
        )
        replayed_overview = await curator.update_overview(
            owner_context,
            operation_id=overview_operation_id,
            expected_notebook_version=overview.version,
            content="This learner benefits from examples.",
            entry_ids=(entry_id,),
        )
        assert replayed_overview.replayed
        current = await notebook.read_overview(owner_context)
        refreshed_entry = await notebook.get_entry(owner_context, entry_id)
        assert refreshed_entry is not None
        removed = await curator.change_entry_status(
            owner_context,
            operation_id=uuid4(),
            entry_id=entry_id,
            expected_notebook_version=current.version,
            expected_entry_version=refreshed_entry.version,
            status=NotebookEntryStatus.DELETED,
        )
        assert removed.entry is None
        deleted_read = await notebook.read_overview(owner_context)
        assert deleted_read.status is NotebookReadStatus.EMPTY
        assert deleted_read.content == "" and deleted_read.entry_ids == ()
        assert await notebook.get_entry(owner_context, entry_id) is None
        assert (await notebook.list_active_entries(owner_context)).entries == ()
        async with database.authorized_transaction(owner_context) as session:
            revisions = await session.scalar(
                text("SELECT count(*) FROM waxprep.student_notebook_revisions WHERE entry_id=:id"),
                {"id": entry_id},
            )
            overviews = await session.scalar(
                text(
                    "SELECT count(*) FROM waxprep.student_notebook_overview_revisions WHERE notebook_id=:id"
                ),
                {"id": deleted_read.notebook_id},
            )
            assert revisions == 0 and overviews == 0
        with pytest.raises(NotebookConflictError):
            await curator.revise_entry(
                owner_context,
                operation_id=uuid4(),
                entry_id=entry_id,
                expected_notebook_version=deleted_read.version,
                expected_entry_version=refreshed_entry.version,
                kind=NotebookEntryKind.OBSERVATION,
                title="Resurrection",
                content="A stale revision must not recreate deleted content.",
                source_references=(reference,),
            )
        deleted_replay = await curator.revise_entry(owner_context, **first_proposal)
        assert deleted_replay.replayed and deleted_replay.entry is None
        async with database.authorized_transaction(owner_context) as session:
            with pytest.raises(NotebookConflictError, match="current Notebook revision"):
                await notebook._load_entry(
                    session,
                    {
                        "id": entry_id,
                        "version": refreshed_entry.version,
                        "tenant_id": tenant,
                        "owner_principal_id": owner,
                    },
                )
        page_version = deleted_read.version
        for title in ("Page one", "Page two"):
            created_page_entry = await curator.create_entry(
                owner_context,
                operation_id=uuid4(),
                expected_notebook_version=page_version,
                kind=NotebookEntryKind.OBSERVATION,
                title=title,
                content=f"Evidence text for {title}.",
                source_references=(reference,),
            )
            page_version = created_page_entry.notebook_version
        first_page = await notebook.list_active_entries(owner_context, page_size=1)
        assert len(first_page.entries) == 1 and first_page.next_before_entry_id is not None
        second_page = await notebook.list_active_entries(
            owner_context,
            page_size=1,
            before_updated_at=first_page.next_before_updated_at,
            before_entry_id=first_page.next_before_entry_id,
        )
        assert len(second_page.entries) == 1 and second_page.next_before_entry_id is None
    finally:
        if database is not None:
            await database.stop()
        async with admin_engine.begin() as connection:
            if conversation_id is not None:
                await connection.execute(
                    text("DELETE FROM waxprep.conversation_records WHERE conversation_id=:id"),
                    {"id": conversation_id},
                )
                await connection.execute(
                    text("DELETE FROM waxprep.conversations WHERE id=:id"), {"id": conversation_id}
                )
            await connection.execute(
                text(
                    "DELETE FROM waxprep.student_notebook_entries "
                    "WHERE owner_principal_id IN (:a,:b,:c)"
                ),
                {"a": owner, "b": peer, "c": other},
            )
            await connection.execute(
                text(
                    "DELETE FROM waxprep.student_notebooks WHERE owner_principal_id IN (:a,:b,:c)"
                ),
                {"a": owner, "b": peer, "c": other},
            )
            await connection.execute(
                text("DELETE FROM waxprep.tenant_memberships WHERE principal_id IN (:a,:b,:c)"),
                {"a": owner, "b": peer, "c": other},
            )
            await connection.execute(
                text("DELETE FROM waxprep.principals WHERE id IN (:a,:b,:c)"),
                {"a": owner, "b": peer, "c": other},
            )
            await connection.execute(
                text("DELETE FROM waxprep.tenants WHERE id IN (:a,:b)"),
                {"a": tenant, "b": other_tenant},
            )
            exists = await connection.scalar(
                text("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=:role)"), {"role": role}
            )
            if exists:
                await connection.execute(text(f'DROP OWNED BY "{role}"'))
                await connection.execute(text(f'DROP ROLE "{role}"'))
        await admin_engine.dispose()

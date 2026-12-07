"""Stage 35 open-vocabulary domain, provenance, and curation-boundary tests."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from waxprep.database.notebook import PostgresNotebookRepository
from waxprep.notebook import (
    NotebookCurator,
    NotebookEntry,
    NotebookEntryKind,
    NotebookEntryPage,
    NotebookEntryStatus,
    NotebookEvidenceError,
    NotebookOperation,
    NotebookOverview,
    NotebookReadStatus,
    NotebookRevision,
    NotebookSourceReference,
)
from waxprep.security import SecurityContext

NOW = datetime(2026, 12, 5, tzinfo=UTC)


class MemoryRepository:
    def __init__(self):
        self.created = []
        self.revised = []
        self.status_changes = []
        self.overviews = []

    async def read_overview(self, context):
        return NotebookOverview(uuid4(), 0, NotebookReadStatus.EMPTY, "", (), NOW)

    async def list_active_entries(
        self, context, *, page_size=50, before_updated_at=None, before_entry_id=None
    ):
        raise NotImplementedError

    async def get_entry(self, context, entry_id):
        raise NotImplementedError

    async def create_entry(self, context, **kwargs):
        self.created.append((context, kwargs))
        return type("Result", (), {"operation": NotebookOperation.CREATE})()

    async def revise_entry(self, context, **kwargs):
        self.revised.append((context, kwargs))
        return type("Result", (), {"operation": NotebookOperation.REVISE})()

    async def change_entry_status(self, context, **kwargs):
        self.status_changes.append((context, kwargs))
        return type("Result", (), {"operation": NotebookOperation.ARCHIVE})()

    async def update_overview(self, context, **kwargs):
        self.overviews.append((context, kwargs))
        return type("Result", (), {"operation": NotebookOperation.OVERVIEW})()


class Verifier:
    def __init__(self, approved=True, error=False, student_statement=True):
        self.approved = approved
        self.error = error
        self.student_statement = student_statement
        self.calls = []

    async def verify(self, context, reference):
        self.calls.append((context, reference))
        if self.error:
            raise RuntimeError("private backend detail")
        return self.approved

    async def verify_student_statement(self, context, reference, statement):
        return self.approved and self.student_statement


def test_postgres_notebook_revision_resolver_rejects_bad_scope_arguments() -> None:
    repository = PostgresNotebookRepository(object())  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="trusted context"):
        asyncio.run(repository.get_revision_by_id(object(), uuid4()))  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="revision UUID"):
        asyncio.run(repository.get_revision_by_id(SecurityContext(uuid4(), uuid4()), object()))  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="trusted context and revision UUID"):
        asyncio.run(repository.is_current_revision(object(), uuid4()))  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="trusted context and revision UUID"):
        asyncio.run(repository.is_current_revision(SecurityContext(uuid4(), uuid4()), object()))  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="embedding_work_enabled"):
        PostgresNotebookRepository(object(), embedding_work_enabled=1)  # type: ignore[arg-type]


def reference():
    return NotebookSourceReference(
        "conversation_history", str(uuid4()), "conversation:opaque:order:1", NOW
    )


def proposal(refs):
    return {
        "operation_id": uuid4(),
        "expected_notebook_version": 0,
        "kind": NotebookEntryKind.OBSERVATION,
        "title": "Open vocabulary note",
        "content": "Evidence-backed text with no fixed student-profile field.",
        "source_references": refs,
        "observed_at": NOW,
        "valid_from": NOW,
    }


def test_source_reference_and_revision_keep_time_and_origin_distinct():
    source = reference()
    note = NotebookRevision(
        uuid4(),
        uuid4(),
        1,
        NotebookEntryKind.DIRECT_STATEMENT,
        "Student wording",
        "I like examples before definitions.",
        (source,),
        NOW,
        observed_at=NOW,
        valid_from=NOW,
    )
    assert note.source_references == (source,)
    assert note.kind is NotebookEntryKind.DIRECT_STATEMENT
    with pytest.raises(NotebookEvidenceError):
        NotebookRevision(
            uuid4(),
            note.entry_id,
            1,
            NotebookEntryKind.OBSERVATION,
            "Unsupported",
            "No evidence",
            (),
            NOW,
        )
    with pytest.raises(ValueError, match="valid_until"):
        NotebookRevision(
            uuid4(),
            note.entry_id,
            1,
            NotebookEntryKind.OBSERVATION,
            "Bad dates",
            "Invalid interval",
            (source,),
            NOW,
            valid_from=NOW,
            valid_until=NOW,
        )


@pytest.mark.asyncio
async def test_curator_verifies_scope_references_before_create_and_revision():
    context = SecurityContext(uuid4(), uuid4())
    refs = (reference(),)
    repository, verifier = MemoryRepository(), Verifier()
    curator = NotebookCurator(repository, verifier)
    create = await curator.create_entry(context, **proposal(refs))
    assert create.operation is NotebookOperation.CREATE
    assert repository.created[0][0] == context
    assert verifier.calls == [(context, refs[0])]
    revise_args = proposal(refs)
    revise_args.update(entry_id=uuid4(), expected_entry_version=1)
    revise = await curator.revise_entry(context, **revise_args)
    assert revise.operation is NotebookOperation.REVISE
    assert len(repository.revised) == 1


@pytest.mark.asyncio
async def test_direct_statement_requires_a_verified_student_authored_source():
    context = SecurityContext(uuid4(), uuid4())
    refs = (reference(),)
    args = proposal(refs)
    args["kind"] = NotebookEntryKind.DIRECT_STATEMENT
    curator = NotebookCurator(MemoryRepository(), Verifier(student_statement=False))
    with pytest.raises(NotebookEvidenceError, match="student-authored"):
        await curator.create_entry(context, **args)
    valid = NotebookCurator(MemoryRepository(), Verifier(student_statement=True))
    assert (await valid.create_entry(context, **args)).operation is NotebookOperation.CREATE


@pytest.mark.asyncio
async def test_curator_fails_closed_on_missing_inaccessible_or_unverifiable_sources():
    context = SecurityContext(uuid4(), uuid4())
    repository = MemoryRepository()
    curator = NotebookCurator(repository, Verifier(approved=False))
    with pytest.raises(NotebookEvidenceError, match="not visible"):
        await curator.create_entry(context, **proposal((reference(),)))
    assert repository.created == []
    with pytest.raises(
        NotebookEvidenceError, match="every Notebook revision must have source references"
    ):
        await curator.create_entry(context, **proposal(()))
    backend = NotebookCurator(repository, Verifier(error=True))
    with pytest.raises(NotebookEvidenceError, match="could not be verified") as caught:
        await backend.create_entry(context, **proposal((reference(),)))
    assert "private backend detail" not in str(caught.value)
    with pytest.raises(TypeError, match="SecurityContext"):
        await curator.create_entry(object(), **proposal((reference(),)))  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_curator_dispatches_revision_work_after_commit_without_masking_write() -> None:
    context = SecurityContext(uuid4(), uuid4())
    repository = MemoryRepository()
    dispatched = []

    async def dispatch(owner_context):
        await asyncio.sleep(0)
        dispatched.append(owner_context)
        raise RuntimeError("broker unavailable")

    curator = NotebookCurator(repository, Verifier(), after_revision_commit=dispatch)
    result = await curator.create_entry(context, **proposal((reference(),)))
    assert result.operation is NotebookOperation.CREATE
    assert repository.created and dispatched == [context]
    await curator.revise_entry(
        context,
        entry_id=uuid4(),
        expected_entry_version=1,
        **proposal((reference(),)),
    )
    assert repository.revised and dispatched == [context, context]
    with pytest.raises(RuntimeError, match="broker unavailable"):
        await curator.dispatch_pending_embedding_work(context)
    with pytest.raises(TypeError, match="SecurityContext"):
        await curator.dispatch_pending_embedding_work(object())  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_curator_without_dispatch_hook_keeps_existing_in_process_contract() -> None:
    context = SecurityContext(uuid4(), uuid4())
    repository = MemoryRepository()
    curator = NotebookCurator(repository, Verifier())
    await curator.create_entry(context, **proposal((reference(),)))
    assert len(repository.created) == 1
    with pytest.raises(TypeError, match="after_revision_commit"):
        NotebookCurator(repository, Verifier(), after_revision_commit=object())  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_curator_limits_lifecycle_and_overview_to_notebook_domain_operations():
    context = SecurityContext(uuid4(), uuid4())
    repository = MemoryRepository()
    curator = NotebookCurator(repository, Verifier())
    entry_id = uuid4()
    archived = await curator.change_entry_status(
        context,
        operation_id=uuid4(),
        entry_id=entry_id,
        expected_notebook_version=0,
        expected_entry_version=1,
        status=NotebookEntryStatus.ARCHIVED,
    )
    assert archived.operation is NotebookOperation.ARCHIVE
    assert repository.status_changes[0][1]["entry_id"] == entry_id
    with pytest.raises(ValueError, match="archive and Notebook-specific delete"):
        await curator.change_entry_status(
            context,
            operation_id=uuid4(),
            entry_id=entry_id,
            expected_notebook_version=0,
            expected_entry_version=1,
            status=NotebookEntryStatus.ACTIVE,
        )
    await curator.update_overview(
        context,
        operation_id=uuid4(),
        expected_notebook_version=1,
        content="Current overview",
        entry_ids=(entry_id,),
    )
    assert len(repository.overviews) == 1
    with pytest.raises(ValueError, match="overview content"):
        await curator.update_overview(
            context,
            operation_id=uuid4(),
            expected_notebook_version=1,
            content="x" * 20_001,
            entry_ids=(),
        )


def _revision(**overrides):
    values = {
        "revision_id": uuid4(),
        "entry_id": uuid4(),
        "revision_number": 1,
        "kind": NotebookEntryKind.OBSERVATION,
        "title": "Open vocabulary note",
        "content": "Grounded note text",
        "source_references": (reference(),),
        "created_at": NOW,
    }
    return NotebookRevision(**(values | overrides))


def test_notebook_contracts_reject_invalid_references_revisions_and_entry_projections():
    with pytest.raises(ValueError, match="source_system"):
        NotebookSourceReference("  ", "id")
    with pytest.raises(ValueError, match="source_system is too long"):
        NotebookSourceReference("s" * 129, "id")
    with pytest.raises(ValueError, match="source_id"):
        NotebookSourceReference("source", " ")
    with pytest.raises(ValueError, match="source_id is too long"):
        NotebookSourceReference("source", "i" * 257)
    with pytest.raises(ValueError, match="locator"):
        NotebookSourceReference("source", "id", 7)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="locator"):
        NotebookSourceReference("source", "id", "x" * 1025)
    with pytest.raises(ValueError, match="source_recorded_at"):
        NotebookSourceReference("source", "id", source_recorded_at=datetime(2026, 1, 1))

    with pytest.raises(TypeError, match="IDs must be UUIDs"):
        _revision(revision_id="not-a-uuid")
    with pytest.raises(ValueError, match="revision_number"):
        _revision(revision_number=True)
    with pytest.raises(TypeError, match="kind must"):
        _revision(kind="observation")
    with pytest.raises(ValueError, match="title"):
        _revision(title=" ")
    with pytest.raises(ValueError, match="title"):
        _revision(title="t" * 501)
    with pytest.raises(ValueError, match="content"):
        _revision(content=" ")
    with pytest.raises(ValueError, match="content"):
        _revision(content="c" * 20_001)
    with pytest.raises(TypeError, match="source_references must contain"):
        _revision(source_references=(object(),))
    repeated_reference = reference()
    with pytest.raises(ValueError, match="source_references must be unique"):
        _revision(source_references=(repeated_reference, repeated_reference))
    for field in ("created_at", "observed_at", "valid_from", "valid_until"):
        with pytest.raises(ValueError, match=field):
            _revision(**{field: datetime(2026, 1, 1)})

    good = _revision()
    with pytest.raises(ValueError, match="entry ID must match"):
        NotebookEntry(uuid4(), good, NotebookEntryStatus.ACTIVE, 1, NOW, NOW)
    with pytest.raises(TypeError, match="status"):
        NotebookEntry(good.entry_id, good, "active", 1, NOW, NOW)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="version"):
        NotebookEntry(good.entry_id, good, NotebookEntryStatus.ACTIVE, True, NOW, NOW)
    with pytest.raises(ValueError, match="created_at"):
        NotebookEntry(good.entry_id, good, NotebookEntryStatus.ACTIVE, 1, datetime(2026, 1, 1), NOW)
    with pytest.raises(ValueError, match="updated_at"):
        NotebookEntry(good.entry_id, good, NotebookEntryStatus.ACTIVE, 1, NOW, datetime(2026, 1, 1))


def test_overview_and_entry_page_contracts_enforce_types_and_stable_cursor():
    entry_id = uuid4()
    revision = _revision(entry_id=entry_id)
    entry = NotebookEntry(entry_id, revision, NotebookEntryStatus.ACTIVE, 1, NOW, NOW)
    with pytest.raises(TypeError, match="notebook_id"):
        NotebookOverview("not-a-uuid", 0, NotebookReadStatus.EMPTY, "", (), NOW)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="version"):
        NotebookOverview(None, True, NotebookReadStatus.EMPTY, "", (), NOW)
    with pytest.raises(TypeError, match="status"):
        NotebookOverview(None, 0, "empty", "", (), NOW)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="overview content"):
        NotebookOverview(None, 0, NotebookReadStatus.EMPTY, "x" * 20_001, (), NOW)
    with pytest.raises(ValueError, match="entry_ids must be a tuple"):
        NotebookOverview(None, 0, NotebookReadStatus.EMPTY, "", [entry_id], NOW)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="entry_ids must contain"):
        NotebookOverview(None, 0, NotebookReadStatus.EMPTY, "", ("id",), NOW)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="updated_at"):
        NotebookOverview(None, 0, NotebookReadStatus.EMPTY, "", (), datetime(2026, 1, 1))
    with pytest.raises(TypeError, match="entries must contain"):
        NotebookEntryPage((object(),), None, None)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="cursor fields"):
        NotebookEntryPage((), entry_id, None)
    with pytest.raises(TypeError, match="next_before_entry_id must be a UUID"):
        NotebookEntryPage((entry,), "id", NOW)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="timezone-aware"):
        NotebookEntryPage((entry,), entry_id, datetime(2026, 1, 1))
    with pytest.raises(ValueError, match="non-empty page"):
        NotebookEntryPage((), entry_id, NOW)
    with pytest.raises(ValueError, match="last entry"):
        NotebookEntryPage((entry,), uuid4(), NOW)
    assert NotebookEntryPage((entry,), entry_id, NOW).next_before_entry_id == entry_id


@pytest.mark.asyncio
async def test_curator_rejects_incomplete_ports_and_invalid_lifecycle_context():
    with pytest.raises(TypeError, match="all Notebook mutations"):
        NotebookCurator(object(), Verifier())  # type: ignore[arg-type]

    class NoStatementVerifier:
        async def verify(self, context, reference):
            return True

    with pytest.raises(TypeError, match="source-reference verification"):
        NotebookCurator(MemoryRepository(), object())  # type: ignore[arg-type]
    curator = NotebookCurator(MemoryRepository(), NoStatementVerifier())  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="SecurityContext"):
        await curator.change_entry_status(
            object(),
            operation_id=uuid4(),
            entry_id=uuid4(),
            expected_notebook_version=0,
            expected_entry_version=1,
            status=NotebookEntryStatus.ARCHIVED,
        )  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Notebook-specific delete"):
        await curator.change_entry_status(
            SecurityContext(uuid4(), uuid4()),
            operation_id=uuid4(),
            entry_id=uuid4(),
            expected_notebook_version=0,
            expected_entry_version=1,
            status=NotebookEntryStatus.ACTIVE,
        )
    with pytest.raises(TypeError, match="SecurityContext"):
        await curator.update_overview(
            object(),
            operation_id=uuid4(),
            expected_notebook_version=0,
            content="",
            entry_ids=(),
        )  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="overview content"):
        await curator.update_overview(
            SecurityContext(uuid4(), uuid4()),
            operation_id=uuid4(),
            expected_notebook_version=0,
            content="x" * 20_001,
            entry_ids=(),
        )
    with pytest.raises(NotebookEvidenceError, match="must reference Notebook entries"):
        await curator.update_overview(
            SecurityContext(uuid4(), uuid4()),
            operation_id=uuid4(),
            expected_notebook_version=0,
            content="unsupported overview",
            entry_ids=(),
        )
    with pytest.raises(NotebookEvidenceError, match="source references"):
        await curator._verify_references(
            SecurityContext(uuid4(), uuid4()), (), "x", require_student_statement=False
        )


def test_notebook_enums_keep_direct_observation_recommendation_and_lifecycle_separate():
    assert {item.value for item in NotebookEntryKind} == {
        "direct_statement",
        "observation",
        "recommendation",
    }
    assert NotebookEntryStatus.DELETED is not NotebookEntryStatus.ARCHIVED
    assert NotebookReadStatus.EMPTY is not NotebookReadStatus.STALE

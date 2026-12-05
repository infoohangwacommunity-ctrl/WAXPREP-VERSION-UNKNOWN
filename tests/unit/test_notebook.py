"""Stage 35 open-vocabulary domain, provenance, and curation-boundary tests."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from waxprep.notebook import (
    NotebookCurator,
    NotebookEntryKind,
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


def test_notebook_enums_keep_direct_observation_recommendation_and_lifecycle_separate():
    assert {item.value for item in NotebookEntryKind} == {
        "direct_statement",
        "observation",
        "recommendation",
    }
    assert NotebookEntryStatus.DELETED is not NotebookEntryStatus.ARCHIVED
    assert NotebookReadStatus.EMPTY is not NotebookReadStatus.STALE

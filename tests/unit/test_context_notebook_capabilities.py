"""Notebook-first read capabilities, references, and continuation cursors."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from waxprep.context.intelligence import (
    Evidence,
    EvidenceKind,
    InvestigationRequest,
    PlanRejectedError,
)
from waxprep.context.source_capabilities import (
    NotebookEntriesCapability,
    NotebookEntryPageArguments,
    NotebookEntryReadArguments,
    NotebookEntryReadCapability,
)
from waxprep.notebook import (
    NotebookEntry,
    NotebookEntryKind,
    NotebookEntryPage,
    NotebookEntryStatus,
    NotebookRevision,
    NotebookSourceReference,
)
from waxprep.security import SecurityContext

NOW = datetime(2026, 12, 5, tzinfo=UTC)


def make_entry() -> NotebookEntry:
    entry_id = uuid4()
    revision = NotebookRevision(
        revision_id=uuid4(),
        entry_id=entry_id,
        revision_number=3,
        kind=NotebookEntryKind.OBSERVATION,
        title="Learning preference",
        content="Examples before definitions.",
        source_references=(
            NotebookSourceReference("conversation_history", "record-1", "order:1", NOW),
        ),
        created_at=NOW,
        observed_at=NOW,
        valid_from=NOW,
    )
    return NotebookEntry(entry_id, revision, NotebookEntryStatus.ACTIVE, 3, NOW, NOW)


class NotebookStore:
    def __init__(self, entry: NotebookEntry | None = None) -> None:
        self.entry = entry
        self.page = NotebookEntryPage((), None, None)
        self.list_calls = []
        self.get_calls = []

    async def list_active_entries(self, context, *, page_size, before_updated_at, before_entry_id):
        self.list_calls.append((context, page_size, before_updated_at, before_entry_id))
        return self.page

    async def get_entry(self, context, entry_id):
        self.get_calls.append((context, entry_id))
        return self.entry if self.entry and self.entry.entry_id == entry_id else None


def cursor_evidence(entry_id):
    return Evidence(
        evidence_id="cursor",
        source_system="student_notebook",
        source_id=str(entry_id),
        kind=EvidenceKind.METADATA,
        content="cursor",
        retrieved_at=NOW.isoformat(),
        metadata={
            "next_before_updated_at": NOW.isoformat(),
            "next_before_entry_id": str(entry_id),
        },
    )


@pytest.mark.asyncio
async def test_notebook_list_returns_provenance_and_continuation_cursor():
    context = SecurityContext(uuid4(), uuid4())
    entry = make_entry()
    store = NotebookStore(entry)
    store.page = NotebookEntryPage((entry,), entry.entry_id, NOW)
    capability = NotebookEntriesCapability(store)
    args = NotebookEntryPageArguments(page_size=1)

    result = await capability.execute(context, args)

    assert store.list_calls == [(context, 1, None, None)]
    item = result.evidence[0]
    assert item.kind is EvidenceKind.NOTEBOOK_ENTRY
    assert item.source_id == str(entry.entry_id)
    assert item.recorded_at == NOW.isoformat()
    assert item.metadata["title"] == "Learning preference"
    assert item.metadata["entry_kind"] == "observation"
    assert item.metadata["entry_version"] == "3"
    assert '"source_system":"conversation_history"' in item.metadata["source_references"]
    assert result.continuation_evidence_ids == (f"student-notebook-cursor:{entry.entry_id}",)
    assert "Older active Notebook entries" in result.notes[0]


@pytest.mark.asyncio
async def test_notebook_list_without_cursor_and_absent_entry_read_are_explicit():
    context = SecurityContext(uuid4(), uuid4())
    entry = make_entry()
    store = NotebookStore(entry)
    store.page = NotebookEntryPage((entry,), None, None)
    capability = NotebookEntriesCapability(store)
    result = await capability.execute(context, NotebookEntryPageArguments())
    assert result.notes == () and result.continuation_evidence_ids == ()

    read = NotebookEntryReadCapability(store)
    absent = await read.execute(context, NotebookEntryReadArguments(entry_id=uuid4()))
    assert absent.evidence == ()
    assert "no longer active" in absent.notes[0]
    found = await read.execute(context, NotebookEntryReadArguments(entry_id=entry.entry_id))
    assert found.evidence[0].kind is EvidenceKind.NOTEBOOK_ENTRY


def test_notebook_page_cursor_must_be_complete_and_returned_by_prior_evidence():
    entry_id = uuid4()
    capability = NotebookEntriesCapability(NotebookStore())
    request = InvestigationRequest(task="investigate")
    with pytest.raises(PlanRejectedError, match="arguments are invalid"):
        capability.validate_context(object(), request, ())  # type: ignore[arg-type]
    capability.validate_context(NotebookEntryPageArguments(), request, ())
    with pytest.raises(PlanRejectedError, match="cursor is incomplete"):
        capability.validate_context(
            NotebookEntryPageArguments(before_entry_id=entry_id), request, ()
        )
    with pytest.raises(PlanRejectedError, match="not returned"):
        capability.validate_context(
            NotebookEntryPageArguments(before_updated_at=NOW, before_entry_id=entry_id),
            request,
            (),
        )
    with pytest.raises(PlanRejectedError, match="cursor is required"):
        capability.validate_context(
            NotebookEntryPageArguments(), request, (cursor_evidence(entry_id),)
        )
    capability.validate_context(
        NotebookEntryPageArguments(before_updated_at=NOW, before_entry_id=entry_id),
        request,
        (cursor_evidence(entry_id),),
    )


def test_notebook_entry_read_requires_a_current_overview_or_entry_reference():
    entry = make_entry()
    capability = NotebookEntryReadCapability(NotebookStore(entry))
    request = InvestigationRequest(task="read entry")
    args = NotebookEntryReadArguments(entry_id=entry.entry_id)
    with pytest.raises(PlanRejectedError, match="not referenced"):
        capability.validate_context(args, request, ())
    overview = Evidence(
        evidence_id="overview",
        source_system="student_notebook",
        source_id="notebook",
        kind=EvidenceKind.NOTEBOOK_OVERVIEW,
        content="note ids",
        retrieved_at=NOW.isoformat(),
        metadata={"entry_ids": f"{entry.entry_id}"},
    )
    capability.validate_context(args, request, (overview,))
    referenced = Evidence(
        evidence_id="note",
        source_system="student_notebook",
        source_id=str(entry.entry_id),
        kind=EvidenceKind.NOTEBOOK_ENTRY,
        content="already read",
        retrieved_at=NOW.isoformat(),
    )
    capability.validate_context(args, request, (referenced,))
    with pytest.raises(PlanRejectedError, match="arguments are invalid"):
        capability.validate_context(object(), request, ())  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_notebook_capabilities_reject_untyped_execute_arguments():
    context = SecurityContext(uuid4(), uuid4())
    with pytest.raises(TypeError, match="NotebookEntryPageArguments"):
        await NotebookEntriesCapability(NotebookStore()).execute(context, object())  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="NotebookEntryReadArguments"):
        await NotebookEntryReadCapability(NotebookStore()).execute(context, object())  # type: ignore[arg-type]

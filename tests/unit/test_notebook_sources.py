"""Source-owner-backed Notebook reference verification tests."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from waxprep.context.notebook_sources import ConversationHistoryNotebookVerifier
from waxprep.conversation_history import (
    CONVERSATION_HISTORY_SOURCE_SYSTEM,
    ConversationRecord,
    ConversationSpeaker,
)
from waxprep.notebook import NotebookSourceReference
from waxprep.security import SecurityContext

NOW = datetime(2026, 12, 5, tzinfo=UTC)


class History:
    def __init__(self, record: ConversationRecord | None = None) -> None:
        self.record = record
        self.calls: list[tuple[SecurityContext, object]] = []

    async def get_record_by_id(self, context: SecurityContext, record_id: object):
        self.calls.append((context, record_id))
        return self.record


def make_record(speaker: ConversationSpeaker = ConversationSpeaker.PARTICIPANT):
    return ConversationRecord(
        record_id=uuid4(),
        conversation_id=uuid4(),
        order_number=3,
        speaker=speaker,
        content="I learn best with concrete examples.",
        recorded_at=NOW,
    )


def make_reference(record: ConversationRecord) -> NotebookSourceReference:
    return NotebookSourceReference(
        CONVERSATION_HISTORY_SOURCE_SYSTEM,
        str(record.record_id),
        f"conversation:{record.conversation_id}:order:{record.order_number}",
        record.recorded_at,
    )


@pytest.mark.asyncio
async def test_verifier_accepts_exact_scoped_record_and_statement():
    context = SecurityContext(uuid4(), uuid4())
    record = make_record()
    history = History(record)
    verifier = ConversationHistoryNotebookVerifier(history)
    reference = make_reference(record)

    assert await verifier.verify(context, reference)
    assert await verifier.verify_student_statement(
        context, reference, "I learn best with concrete examples."
    )
    assert not await verifier.verify_student_statement(context, reference, " ")
    assert not await verifier.verify_student_statement(context, reference, "invented text")
    assert len(history.calls) == 3


@pytest.mark.asyncio
async def test_verifier_rejects_other_speaker_and_unavailable_records():
    context = SecurityContext(uuid4(), uuid4())
    record = make_record(ConversationSpeaker.ASSISTANT)
    verifier = ConversationHistoryNotebookVerifier(History(record))
    reference = make_reference(record)
    assert await verifier.verify(context, reference)
    assert not await verifier.verify_student_statement(context, reference, record.content)
    assert not await ConversationHistoryNotebookVerifier(History()).verify(context, reference)


@pytest.mark.asyncio
async def test_verifier_fails_closed_on_mismatched_source_id_locator_and_timestamp():
    context = SecurityContext(uuid4(), uuid4())
    record = make_record()
    verifier = ConversationHistoryNotebookVerifier(History(record))
    good = make_reference(record)
    assert not await verifier.verify(
        context,
        NotebookSourceReference("another_source", good.source_id, good.locator, NOW),
    )
    assert not await verifier.verify(
        context,
        NotebookSourceReference(good.source_system, "not-a-uuid", good.locator, NOW),
    )
    assert not await verifier.verify(
        context,
        NotebookSourceReference(good.source_system, good.source_id, "conversation:wrong", NOW),
    )
    assert not await verifier.verify(
        context,
        NotebookSourceReference(
            good.source_system, good.source_id, None, NOW + timedelta(seconds=1)
        ),
    )
    assert await verifier.verify(
        context, NotebookSourceReference(good.source_system, good.source_id)
    )


def test_verifier_requires_lookup_port_and_typed_inputs():
    with pytest.raises(TypeError, match="resolve source record IDs"):
        ConversationHistoryNotebookVerifier(object())  # type: ignore[arg-type]
    verifier = ConversationHistoryNotebookVerifier(History())
    reference = make_reference(make_record())
    context = SecurityContext(uuid4(), uuid4())
    with pytest.raises(TypeError, match="SecurityContext"):
        asyncio.run(verifier.verify(object(), reference))  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="NotebookSourceReference"):
        asyncio.run(verifier.verify(context, object()))  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="SecurityContext"):
        asyncio.run(verifier.verify_student_statement(object(), reference, "text"))  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="NotebookSourceReference"):
        asyncio.run(verifier.verify_student_statement(context, object(), "text"))  # type: ignore[arg-type]

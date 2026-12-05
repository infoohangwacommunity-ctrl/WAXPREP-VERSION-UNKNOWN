"""Tests for provider-neutral conversation-history values and persistence."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from waxprep.conversation_history import (
    MAX_HISTORY_PAGE_SIZE,
    Conversation,
    ConversationNotFoundError,
    ConversationRecord,
    ConversationRecordPage,
    ConversationSpeaker,
)
from waxprep.database.conversation_history import PostgresConversationHistoryRepository
from waxprep.security import SecurityContext

NOW = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)


def _conversation(**overrides: object) -> Conversation:
    values: dict[str, object] = {
        "conversation_id": uuid4(),
        "tenant_id": uuid4(),
        "owner_principal_id": uuid4(),
        "created_at": NOW,
    }
    values.update(overrides)
    return Conversation(**values)  # type: ignore[arg-type]


def _record(
    *,
    order_number: int = 1,
    content: str = " exact text ",
    speaker: ConversationSpeaker = ConversationSpeaker.PARTICIPANT,
    **overrides: object,
) -> ConversationRecord:
    values: dict[str, object] = {
        "record_id": uuid4(),
        "conversation_id": uuid4(),
        "order_number": order_number,
        "speaker": speaker,
        "content": content,
        "recorded_at": NOW,
    }
    values.update(overrides)
    return ConversationRecord(**values)  # type: ignore[arg-type]


def test_conversation_value_requires_uuid_ownership_and_aware_time() -> None:
    owner, tenant, conversation_id = uuid4(), uuid4(), uuid4()
    conversation = Conversation(conversation_id, tenant, owner, NOW)
    assert conversation.conversation_id == conversation_id
    assert conversation.tenant_id == tenant
    assert conversation.owner_principal_id == owner
    with pytest.raises(TypeError, match="conversation_id"):
        _conversation(conversation_id="not-a-uuid")
    with pytest.raises(TypeError, match="tenant_id"):
        _conversation(tenant_id="not-a-uuid")
    with pytest.raises(TypeError, match="owner_principal_id"):
        _conversation(owner_principal_id="not-a-uuid")
    with pytest.raises(ValueError, match="timezone-aware"):
        _conversation(created_at=datetime(2026, 12, 5))


def test_record_value_preserves_exact_text_and_validates_domain_fields() -> None:
    conversation_id = uuid4()
    record = ConversationRecord(
        uuid4(), conversation_id, 1, ConversationSpeaker.PARTICIPANT, "  A?\n", NOW
    )
    assert record.content == "  A?\n"
    assert record.conversation_id == conversation_id
    with pytest.raises(TypeError, match="record_id"):
        _record(record_id="not-a-uuid")
    with pytest.raises(TypeError, match="conversation_id"):
        _record(conversation_id="not-a-uuid")
    with pytest.raises(TypeError, match="order_number"):
        _record(order_number=True)
    with pytest.raises(ValueError, match="positive"):
        _record(order_number=0)
    with pytest.raises(TypeError, match="speaker"):
        _record(speaker="participant")
    with pytest.raises(TypeError, match="content"):
        _record(content=42)
    with pytest.raises(ValueError, match="timezone-aware"):
        _record(recorded_at=datetime(2026, 12, 5))


def test_page_value_validates_tuple_and_continuation_order() -> None:
    row = _record()
    page = ConversationRecordPage((row,), 1)
    assert page.records == (row,)
    assert page.next_before_order == 1
    assert ConversationRecordPage((), None).next_before_order is None
    with pytest.raises(TypeError, match="tuple"):
        ConversationRecordPage([row], None)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="tuple"):
        ConversationRecordPage((object(),), None)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="integer"):
        ConversationRecordPage((), True)
    with pytest.raises(ValueError, match="positive"):
        ConversationRecordPage((), 0)


class _FakeResult:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self._rows = rows

    def mappings(self) -> _FakeResult:
        return self

    def one(self) -> dict[str, object]:
        return self._rows[0]

    def all(self) -> list[dict[str, object]]:
        return self._rows


class _FakeSession:
    def __init__(self, results: list[_FakeResult], scalars: list[int | None]) -> None:
        self.results = results
        self.scalars = scalars
        self.statements: list[object] = []

    async def execute(self, statement: object) -> _FakeResult:
        self.statements.append(statement)
        return self.results.pop(0)

    async def scalar(self, statement: object) -> int | None:
        self.statements.append(statement)
        return self.scalars.pop(0)


class _AuthorizedTransaction:
    def __init__(self, session: _FakeSession, exits: list[object]) -> None:
        self.session = session
        self.exits = exits

    async def __aenter__(self) -> _FakeSession:
        return self.session

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> bool:
        self.exits.append(exc_type)
        return False


class _FakeDatabase:
    def __init__(self, session: _FakeSession) -> None:
        self.session = session
        self.exits: list[object] = []
        self.contexts: list[SecurityContext] = []

    def authorized_transaction(self, context: SecurityContext) -> _AuthorizedTransaction:
        self.contexts.append(context)
        return _AuthorizedTransaction(self.session, self.exits)


def _conversation_row() -> dict[str, object]:
    return {
        "id": uuid4(),
        "tenant_id": uuid4(),
        "owner_principal_id": uuid4(),
        "created_at": NOW,
    }


def _record_row(order_number: int, content: str | None = None) -> dict[str, object]:
    return {
        "id": uuid4(),
        "conversation_id": uuid4(),
        "order_number": order_number,
        "speaker": "participant" if order_number % 2 else "assistant",
        "content": content if content is not None else f"record-{order_number}",
        "recorded_at": NOW,
    }


@pytest.mark.asyncio
async def test_postgres_repository_creates_private_conversation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("waxprep.database.conversation_history.generate_id", lambda: str(uuid4()))
    row = _conversation_row()
    session = _FakeSession([_FakeResult([row])], [])
    database = _FakeDatabase(session)
    context = SecurityContext(row["owner_principal_id"], row["tenant_id"])  # type: ignore[arg-type]
    result = await PostgresConversationHistoryRepository(database).create_conversation(context)
    assert result == Conversation(row["id"], row["tenant_id"], row["owner_principal_id"], NOW)  # type: ignore[arg-type]
    assert database.contexts == [context]
    assert database.exits == [None]
    assert len(session.statements) == 1


@pytest.mark.asyncio
async def test_append_updates_per_conversation_order_in_same_authorized_transaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("waxprep.database.conversation_history.generate_id", lambda: str(uuid4()))
    conversation_id = uuid4()
    context = SecurityContext(uuid4(), uuid4())
    row = _record_row(7, "original\ntext")
    row["speaker"] = "assistant"
    row["conversation_id"] = conversation_id
    session = _FakeSession([_FakeResult([row])], [7])
    database = _FakeDatabase(session)
    record = await PostgresConversationHistoryRepository(database).append_record(
        context, conversation_id, ConversationSpeaker.ASSISTANT, "original\ntext"
    )
    assert record.order_number == 7
    assert record.content == "original\ntext"
    assert record.speaker is ConversationSpeaker.ASSISTANT
    assert database.contexts == [context]
    assert database.exits == [None]
    assert len(session.statements) == 2
    order_update = session.statements[0]
    assert "UPDATE waxprep.conversations" in str(order_update)


@pytest.mark.asyncio
async def test_append_rejects_missing_or_unowned_conversation_without_inserting() -> None:
    context = SecurityContext(uuid4(), uuid4())
    session = _FakeSession([], [None])
    database = _FakeDatabase(session)
    with pytest.raises(ConversationNotFoundError, match="unavailable"):
        await PostgresConversationHistoryRepository(database).append_record(
            context, uuid4(), ConversationSpeaker.PARTICIPANT, "question"
        )
    assert len(session.statements) == 1
    assert database.exits == [ConversationNotFoundError]


@pytest.mark.asyncio
async def test_append_validates_content_speaker_and_conversation_before_database_use() -> None:
    session = _FakeSession([], [])
    repository = PostgresConversationHistoryRepository(_FakeDatabase(session))
    context = SecurityContext(uuid4(), uuid4())
    with pytest.raises(TypeError, match="conversation_id"):
        await repository.append_record(context, "bad-id", ConversationSpeaker.PARTICIPANT, "x")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="speaker"):
        await repository.append_record(context, uuid4(), "participant", "x")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="content"):
        await repository.append_record(context, uuid4(), ConversationSpeaker.PARTICIPANT, 42)  # type: ignore[arg-type]
    assert session.statements == []


@pytest.mark.asyncio
async def test_get_recent_records_returns_chronological_page_and_older_cursor() -> None:
    conversation_id = uuid4()
    context = SecurityContext(uuid4(), uuid4())
    rows = [_record_row(5), _record_row(4), _record_row(3)]
    for row in rows:
        row["conversation_id"] = conversation_id
    session = _FakeSession([_FakeResult(rows)], [])
    database = _FakeDatabase(session)
    page = await PostgresConversationHistoryRepository(database).get_recent_records(
        context, conversation_id, page_size=2
    )
    assert [record.order_number for record in page.records] == [4, 5]
    assert page.next_before_order == 4
    assert database.contexts == [context]
    assert database.exits == [None]


@pytest.mark.asyncio
async def test_get_recent_records_supports_older_page_without_newer_cursor() -> None:
    conversation_id = uuid4()
    rows = [_record_row(2), _record_row(1)]
    for row in rows:
        row["conversation_id"] = conversation_id
    session = _FakeSession([_FakeResult(rows)], [])
    page = await PostgresConversationHistoryRepository(_FakeDatabase(session)).get_recent_records(
        SecurityContext(uuid4(), uuid4()), conversation_id, page_size=2, before_order=3
    )
    assert [record.order_number for record in page.records] == [1, 2]
    assert page.next_before_order is None
    statement = str(session.statements[0])
    assert "order_number <" in statement


@pytest.mark.asyncio
async def test_get_recent_records_empty_page_is_valid() -> None:
    session = _FakeSession([_FakeResult([])], [])
    page = await PostgresConversationHistoryRepository(_FakeDatabase(session)).get_recent_records(
        SecurityContext(uuid4(), uuid4()), uuid4()
    )
    assert page == ConversationRecordPage((), None)


@pytest.mark.asyncio
async def test_get_recent_records_validates_page_size_and_cursor() -> None:
    session = _FakeSession([], [])
    repository = PostgresConversationHistoryRepository(_FakeDatabase(session))
    context, conversation_id = SecurityContext(uuid4(), uuid4()), uuid4()
    for invalid in (True, "5"):
        with pytest.raises(TypeError, match="page_size"):
            await repository.get_recent_records(context, conversation_id, page_size=invalid)  # type: ignore[arg-type]
    for invalid in (0, MAX_HISTORY_PAGE_SIZE + 1):
        with pytest.raises(ValueError, match="between"):
            await repository.get_recent_records(context, conversation_id, page_size=invalid)
    with pytest.raises(TypeError, match="before_order"):
        await repository.get_recent_records(context, conversation_id, before_order=True)
    with pytest.raises(ValueError, match="positive"):
        await repository.get_recent_records(context, conversation_id, before_order=0)
    with pytest.raises(TypeError, match="conversation_id"):
        await repository.get_recent_records(context, "bad-id")  # type: ignore[arg-type]
    assert session.statements == []

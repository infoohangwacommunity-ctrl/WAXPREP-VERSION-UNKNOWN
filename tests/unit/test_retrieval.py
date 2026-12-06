"""Contracts and PostgreSQL adapter tests for bounded lexical retrieval."""

from __future__ import annotations

import asyncio
import base64
import json
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from waxprep.database.retrieval import (
    PostgresConversationRetrievalSource,
)
from waxprep.retrieval import (
    InvalidRetrievalCursorError,
    RetrievalFilter,
    RetrievalFilterOperator,
    RetrievalHit,
    RetrievalMatchStrategy,
    RetrievalMode,
    RetrievalPage,
    RetrievalRequest,
    RetrievalSortOrder,
)
from waxprep.security import SecurityContext

NOW = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)


class _Result:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self._rows = rows

    def mappings(self) -> _Result:
        return self

    def all(self) -> list[dict[str, object]]:
        return self._rows


class _Session:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows
        self.statements: list[object] = []

    async def execute(self, statement: object) -> _Result:
        self.statements.append(statement)
        return _Result(self.rows)


class _Transaction:
    def __init__(self, session: _Session) -> None:
        self.session = session

    async def __aenter__(self) -> _Session:
        return self.session

    async def __aexit__(self, exc_type: object, exc: object, tb: object) -> bool:
        return False


class _Database:
    def __init__(self, session: _Session) -> None:
        self.session = session
        self.contexts: list[SecurityContext] = []

    def authorized_transaction(self, context: SecurityContext) -> _Transaction:
        self.contexts.append(context)
        return _Transaction(self.session)


def _row(record_id=None, *, score: float = 0.5, recorded_at=NOW) -> dict[str, object]:
    return {
        "id": record_id or uuid4(),
        "conversation_id": uuid4(),
        "order_number": 3,
        "speaker": "participant",
        "recorded_at": recorded_at,
        "retrieval_score": score,
    }


def _encoded_cursor(payload: dict[str, object]) -> str:
    raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _cursor_payload(request: RetrievalRequest) -> dict[str, object]:
    return {
        "version": 1,
        "source_system": "conversation_history",
        "fingerprint": request.fingerprint(),
        "score": 0.5,
        "recorded_at": NOW.isoformat(),
        "record_id": str(uuid4()),
    }


def test_retrieval_request_validates_and_fingerprints_canonical_times() -> None:
    request = RetrievalRequest(
        "  cellular respiration  ",
        recorded_after=NOW,
        recorded_before=NOW + timedelta(hours=1),
    )
    same_moment = RetrievalRequest(
        "  cellular respiration  ",
        recorded_after=NOW.astimezone(UTC),
        recorded_before=(NOW + timedelta(hours=1)).astimezone(UTC),
    )
    assert request.fingerprint() == same_moment.fingerprint()
    assert request.page_size == 20
    assert RetrievalRequest("phrase", page_size=100).page_size == 100
    lexical = RetrievalRequest("mitocondria")
    fuzzy = RetrievalRequest("mitocondria", mode=RetrievalMode.FUZZY_LEXICAL)
    assert lexical.fingerprint() != fuzzy.fingerprint()
    exact = RetrievalRequest("phrase", mode=RetrievalMode.EXACT)
    filtered = RetrievalRequest(
        "phrase",
        filters=(
            RetrievalFilter("conversation_history.speaker", RetrievalFilterOperator.EQ, "student"),
            RetrievalFilter(
                "conversation_history.conversation_id",
                RetrievalFilterOperator.EQ,
                str(uuid4()),
            ),
        ),
    )
    assert exact.fingerprint() != lexical.fingerprint()
    assert filtered.fingerprint() != lexical.fingerprint()
    observed_range = RetrievalRequest(
        "phrase",
        filters=(
            RetrievalFilter(
                "source.observed_at", RetrievalFilterOperator.GTE, "2026-01-01T00:00:00+00:00"
            ),
            RetrievalFilter(
                "source.observed_at", RetrievalFilterOperator.LTE, "2026-12-31T00:00:00+00:00"
            ),
        ),
    )
    assert observed_range.fingerprint() != lexical.fingerprint()
    chronological = RetrievalRequest("phrase", sort_order=RetrievalSortOrder.RECORDED_ASC)
    assert chronological.fingerprint() != lexical.fingerprint()


@pytest.mark.parametrize(
    ("kwargs", "error", "message"),
    [
        ({"query": 4}, TypeError, "query must be text"),
        ({"query": "   "}, ValueError, "searchable text"),
        ({"query": "x" * 2_001}, ValueError, "characters"),
        ({"query": "x", "page_size": True}, TypeError, "page_size"),
        ({"query": "x", "page_size": 1.5}, TypeError, "page_size"),
        ({"query": "x", "page_size": 0}, ValueError, "between"),
        ({"query": "x", "page_size": 101}, ValueError, "between"),
        ({"query": "x", "recorded_after": datetime(2026, 12, 6)}, ValueError, "timezone-aware"),
        (
            {"query": "x", "recorded_after": NOW + timedelta(days=1), "recorded_before": NOW},
            ValueError,
            "later",
        ),
        ({"query": "x", "cursor": 1}, TypeError, "cursor"),
        ({"query": "x", "cursor": ""}, ValueError, "cursor"),
        ({"query": "x", "cursor": "x" * 262_145}, ValueError, "cursor"),
        ({"query": "x", "mode": "unknown"}, TypeError, "mode"),
        ({"query": "x", "sort_order": "unknown"}, TypeError, "sort_order"),
        (
            {
                "query": "x",
                "filters": (
                    RetrievalFilter("s.x", RetrievalFilterOperator.EQ, "a"),
                    RetrievalFilter("s.x", RetrievalFilterOperator.EQ, "b"),
                ),
            },
            ValueError,
            "field/operator",
        ),
        ({"query": "x", "filters": ("bad",)}, TypeError, "filters"),
        (
            {
                "query": "x",
                "filters": (RetrievalFilter("s.x", RetrievalFilterOperator.EQ, "a"),) * 21,
            },
            ValueError,
            "20 unique",
        ),
        ({"query": "x", "source_systems": []}, ValueError, "source_systems"),
        ({"query": "x", "source_systems": ["conversation_history"]}, ValueError, "source_systems"),
        ({"query": "x", "source_systems": ("",)}, ValueError, "non-empty source"),
        ({"query": "x", "source_systems": ("same", "same")}, ValueError, "unique"),
        ({"query": "x", "source_systems": ("s" * 129,)}, ValueError, "128 characters"),
    ],
)
def test_retrieval_request_rejects_invalid_values(kwargs, error, message) -> None:
    with pytest.raises(error, match=message):
        RetrievalRequest(**kwargs)


def test_retrieval_filter_rejects_unbounded_or_unsafe_values() -> None:
    for field in ("bare", "a.", ".field", "a." + "x" * 160):
        with pytest.raises(ValueError):
            RetrievalFilter(field, RetrievalFilterOperator.EQ, "v")
    with pytest.raises(TypeError, match="operator"):
        RetrievalFilter("source.field", "eq", "v")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="eq filter"):
        RetrievalFilter("source.field", RetrievalFilterOperator.EQ, "")
    with pytest.raises(ValueError, match="tuple"):
        RetrievalFilter("source.field", RetrievalFilterOperator.IN, ())
    with pytest.raises(ValueError, match="tuple"):
        RetrievalFilter("source.field", RetrievalFilterOperator.IN, "string")
    with pytest.raises(ValueError, match="tuple"):
        RetrievalFilter("source.field", RetrievalFilterOperator.IN, ("x",) * 21)
    with pytest.raises(ValueError, match="bounded ISO"):
        RetrievalFilter("source.date", RetrievalFilterOperator.GTE, "x" * 65)
    with pytest.raises(ValueError, match="ISO timestamp"):
        RetrievalFilter("source.date", RetrievalFilterOperator.LTE, "not-a-date")
    with pytest.raises(ValueError, match="ISO timestamp"):
        RetrievalFilter("source.date", RetrievalFilterOperator.VALID_AT, "2026-12-06T10:00:00")


@pytest.mark.parametrize(
    ("kwargs", "error", "message"),
    [
        ({"source_system": " "}, ValueError, "source_system"),
        ({"source_system": "s" * 129}, ValueError, "source_system"),
        ({"source_id": ""}, ValueError, "source_id"),
        ({"source_id": "i" * 257}, ValueError, "source_id"),
        ({"source_locator": 3}, ValueError, "source_locator"),
        ({"source_locator": "l" * 1_025}, ValueError, "source_locator"),
        ({"recorded_at": datetime(2026, 12, 6)}, ValueError, "timezone-aware"),
        ({"strategy": "lexical"}, TypeError, "strategy"),
        ({"score": True}, TypeError, "score"),
        ({"score": "0.5"}, TypeError, "score"),
        ({"score": float("inf")}, ValueError, "finite"),
        ({"score": -0.1}, ValueError, "finite"),
        ({"source_rank": -1}, ValueError, "positive integer"),
        ({"source_rank": 1.5}, ValueError, "positive integer"),
        ({"fusion_score": True}, ValueError, "fusion_score"),
        ({"fusion_score": float("inf")}, ValueError, "fusion_score"),
        ({"fusion_score": -1}, ValueError, "fusion_score"),
    ],
)
def test_retrieval_hit_rejects_invalid_values(kwargs, error, message) -> None:
    values = {
        "source_system": "conversation_history",
        "source_id": str(uuid4()),
        "source_locator": None,
        "recorded_at": NOW,
        "strategy": RetrievalMatchStrategy.LEXICAL,
        "score": 0.5,
    }
    values.update(kwargs)
    with pytest.raises(error, match=message):
        RetrievalHit(**values)


def test_retrieval_hit_accepts_finite_nonnegative_source_local_scores() -> None:
    hit = RetrievalHit(
        "conversation_history", "record-id", None, None, RetrievalMatchStrategy.EXACT, 0
    )
    assert hit.score == 0


@pytest.mark.parametrize(
    ("hits", "cursor", "error", "message"),
    [
        ([], None, None, ""),
        (["not a hit"], None, TypeError, "tuple of RetrievalHit"),
        ((), 3, TypeError, "next_cursor"),
        ((), "", ValueError, "next_cursor"),
        ((), "x" * 262_145, ValueError, "next_cursor"),
        ((), "more", ValueError, "requires at least one hit"),
    ],
)
def test_retrieval_page_validation(hits, cursor, error, message) -> None:
    if error is None:
        assert RetrievalPage(tuple(hits), cursor).hits == ()
    else:
        with pytest.raises(error, match=message):
            RetrievalPage(tuple(hits), cursor)


def test_postgres_source_returns_source_references_and_owner_scoped_query() -> None:
    context = SecurityContext(uuid4(), uuid4())
    row = _row()
    session = _Session([row])
    database = _Database(session)
    request = RetrievalRequest("unanticipated Nigerian Pidgin phrase", recorded_after=NOW)

    page = asyncio.run(PostgresConversationRetrievalSource(database).search(context, request))

    assert len(page.hits) == 1
    hit = page.hits[0]
    assert hit.source_system == "conversation_history"
    assert hit.source_id == str(row["id"])
    assert hit.source_locator == f"conversation:{row['conversation_id']}:order:3"
    assert hit.recorded_at == NOW
    assert hit.strategy is RetrievalMatchStrategy.LEXICAL
    assert hit.score == 0.5
    assert database.contexts == [context]
    sql = str(session.statements[0].compile(dialect=postgresql.dialect()))
    assert "conversation_records.search_vector @@ websearch_to_tsquery" in sql
    assert "conversation_records.tenant_id" in sql
    assert "conversation_records.owner_principal_id" in sql
    assert "conversation_records.recorded_at >=" in sql
    assert "conversation_records.recorded_at <=" not in sql
    assert "ORDER BY" in sql


def test_postgres_source_uses_ranked_keyset_cursor_and_inclusive_time_bounds() -> None:
    context = SecurityContext(uuid4(), uuid4())
    first_rows = [_row(score=0.75), _row(score=0.75, recorded_at=NOW - timedelta(minutes=1))]
    first_session = _Session(first_rows)
    source = PostgresConversationRetrievalSource(_Database(first_session))
    request = RetrievalRequest(
        '"open vocabulary"',
        page_size=1,
        recorded_after=NOW - timedelta(days=1),
        recorded_before=NOW,
    )
    first = asyncio.run(source.search(context, request))
    assert len(first.hits) == 1
    assert first.next_cursor is not None

    second_session = _Session([_row(score=0.25, recorded_at=NOW - timedelta(minutes=2))])
    second_database = _Database(second_session)
    continued = asyncio.run(
        PostgresConversationRetrievalSource(second_database).search(
            context,
            RetrievalRequest(
                request.query,
                page_size=2,
                recorded_after=request.recorded_after,
                recorded_before=request.recorded_before,
                cursor=first.next_cursor,
            ),
        )
    )
    assert len(continued.hits) == 1
    assert continued.next_cursor is None
    sql = str(second_session.statements[0].compile(dialect=postgresql.dialect()))
    assert "conversation_records.recorded_at >=" in sql
    assert "conversation_records.recorded_at <=" in sql
    assert "conversation_records.search_vector" in sql


def test_postgres_source_uses_oldest_first_stable_keyset_order() -> None:
    context = SecurityContext(uuid4(), uuid4())
    rows = [_row(score=0.2), _row(score=0.9)]
    session = _Session(rows)
    source = PostgresConversationRetrievalSource(_Database(session))
    request = RetrievalRequest("history", sort_order=RetrievalSortOrder.RECORDED_ASC)
    asyncio.run(source.search(context, request))
    compiled = str(session.statements[-1].compile(dialect=postgresql.dialect()))
    assert "conversation_records.recorded_at ASC" in compiled
    assert "conversation_records.id ASC" in compiled


def test_postgres_source_continues_newest_first_from_timestamp_and_id() -> None:
    context = SecurityContext(uuid4(), uuid4())
    rows = [_row(score=0.2), _row(score=0.9)]
    first_session = _Session(rows)
    source = PostgresConversationRetrievalSource(_Database(first_session))
    first = asyncio.run(
        source.search(
            context,
            RetrievalRequest("history", page_size=1, sort_order=RetrievalSortOrder.RECORDED_DESC),
        )
    )
    assert first.next_cursor is not None
    session = _Session([rows[1]])
    continuation = PostgresConversationRetrievalSource(_Database(session))
    asyncio.run(
        continuation.search(
            context,
            RetrievalRequest(
                "history",
                page_size=1,
                sort_order=RetrievalSortOrder.RECORDED_DESC,
                cursor=first.next_cursor,
            ),
        )
    )
    sql = str(session.statements[-1].compile(dialect=postgresql.dialect()))
    assert "conversation_records.recorded_at <" in sql
    assert "conversation_records.id <" in sql


def test_postgres_source_uses_newest_first_ordering() -> None:
    context = SecurityContext(uuid4(), uuid4())
    session = _Session([_row(score=0.3)])
    source = PostgresConversationRetrievalSource(_Database(session))
    asyncio.run(
        source.search(
            context,
            RetrievalRequest("history", sort_order=RetrievalSortOrder.RECORDED_DESC),
        )
    )
    sql = str(session.statements[-1].compile(dialect=postgresql.dialect()))
    assert "conversation_records.recorded_at DESC" in sql
    assert "conversation_records.id DESC" in sql


def test_postgres_source_continues_oldest_first_from_timestamp_and_id() -> None:
    context = SecurityContext(uuid4(), uuid4())
    rows = [_row(score=0.2), _row(score=0.9)]
    first_session = _Session(rows)
    source = PostgresConversationRetrievalSource(_Database(first_session))
    request = RetrievalRequest("history", page_size=1, sort_order=RetrievalSortOrder.RECORDED_ASC)
    first = asyncio.run(source.search(context, request))
    assert first.next_cursor is not None
    second_session = _Session([rows[1]])
    second_source = PostgresConversationRetrievalSource(_Database(second_session))
    continued = asyncio.run(
        second_source.search(
            context,
            RetrievalRequest(
                "history",
                page_size=1,
                sort_order=RetrievalSortOrder.RECORDED_ASC,
                cursor=first.next_cursor,
            ),
        )
    )
    assert continued.hits
    sql = str(second_session.statements[0].compile(dialect=postgresql.dialect()))
    assert "conversation_records.recorded_at >" in sql
    assert "conversation_records.id >" in sql


def test_postgres_source_executes_exact_phrase_and_allowlisted_filters() -> None:
    context = SecurityContext(uuid4(), uuid4())
    session = _Session([_row(score=0.8)])
    source = PostgresConversationRetrievalSource(_Database(session))
    request = RetrievalRequest(
        '"worked example"',
        mode=RetrievalMode.EXACT,
        filters=(
            RetrievalFilter("conversation_history.speaker", RetrievalFilterOperator.EQ, "student"),
            RetrievalFilter(
                "conversation_history.conversation_id",
                RetrievalFilterOperator.EQ,
                str(uuid4()),
            ),
            RetrievalFilter(
                "student_notebook_knowledge.state", RetrievalFilterOperator.EQ, "candidate"
            ),
        ),
    )
    asyncio.run(source.search(context, request))
    sql = str(session.statements[-1].compile(dialect=postgresql.dialect()))
    assert "phraseto_tsquery" in sql
    assert "conversation_records.speaker =" in sql


def test_postgres_source_executes_safe_prefix_token_matching() -> None:
    context = SecurityContext(uuid4(), uuid4())
    session = _Session([_row(score=0.61)])
    source = PostgresConversationRetrievalSource(_Database(session))
    asyncio.run(
        source.search(
            context,
            RetrievalRequest("cellular resp!", mode=RetrievalMode.PREFIX),
        )
    )
    compiled = session.statements[-1].compile(dialect=postgresql.dialect())
    sql = str(compiled)
    assert "conversation_records.search_vector @@ to_tsquery" in sql
    assert "cellular:* & resp:*" in compiled.params.values()


def test_postgres_source_executes_indexed_fuzzy_search_with_fixed_threshold() -> None:
    context = SecurityContext(uuid4(), uuid4())
    session = _Session([_row(score=0.61)])
    source = PostgresConversationRetrievalSource(_Database(session))
    page = asyncio.run(
        source.search(
            context,
            RetrievalRequest("mitocondria", mode=RetrievalMode.FUZZY_LEXICAL),
        )
    )
    assert page.hits[0].strategy is RetrievalMatchStrategy.FUZZY_LEXICAL
    assert page.hits[0].score == 0.61
    assert len(session.statements) == 2
    query_sql = str(session.statements[-1].compile(dialect=postgresql.dialect()))
    assert "word_similarity" in query_sql
    assert "<%" in query_sql
    threshold_sql = str(session.statements[0].compile(dialect=postgresql.dialect()))
    assert "set_config" in threshold_sql


def test_retrieval_page_rejects_invalid_notes() -> None:
    with pytest.raises(TypeError, match="notes"):
        RetrievalPage((), notes=["bad"])  # type: ignore[arg-type]


def test_postgres_source_returns_empty_page_without_cursor() -> None:
    context = SecurityContext(uuid4(), uuid4())
    session = _Session([])
    page = asyncio.run(
        PostgresConversationRetrievalSource(_Database(session)).search(
            context, RetrievalRequest("no matching term")
        )
    )
    assert page == RetrievalPage(())


def test_postgres_source_rejects_non_request() -> None:
    source = PostgresConversationRetrievalSource(_Database(_Session([])))
    with pytest.raises(TypeError, match="RetrievalRequest"):
        asyncio.run(source.search(SecurityContext(uuid4(), uuid4()), object()))


@pytest.mark.parametrize(
    "encoded",
    ["%%%", _encoded_cursor({}), _encoded_cursor({"not": "a cursor"})],
)
def test_postgres_source_rejects_malformed_cursor_envelopes(encoded: str) -> None:
    source = PostgresConversationRetrievalSource(_Database(_Session([])))
    with pytest.raises(InvalidRetrievalCursorError, match="invalid"):
        asyncio.run(
            source.search(
                SecurityContext(uuid4(), uuid4()), RetrievalRequest("query", cursor=encoded)
            )
        )


def test_postgres_source_rejects_missing_cursor_value() -> None:
    source = PostgresConversationRetrievalSource(_Database(_Session([])))
    with pytest.raises(InvalidRetrievalCursorError, match="missing"):
        source._decode_cursor(None, RetrievalRequest("query"))


@pytest.mark.parametrize(
    "mutation",
    [
        lambda payload: payload.update(version=True),
        lambda payload: payload.update(version=2),
        lambda payload: payload.update(version=1.0),
        lambda payload: payload.update(source_system="other"),
        lambda payload: payload.update(fingerprint="0" * 64),
        lambda payload: payload.update(score=True),
        lambda payload: payload.update(score="bad"),
        lambda payload: payload.update(score=float("nan")),
        lambda payload: payload.update(score=-0.2),
        lambda payload: payload.update(recorded_at="not a timestamp"),
        lambda payload: payload.update(recorded_at="2026-12-06T15:00:00"),
        lambda payload: payload.update(record_id="not-a-uuid"),
    ],
)
def test_postgres_source_rejects_cursor_values_that_do_not_match_scope(mutation) -> None:
    source = PostgresConversationRetrievalSource(_Database(_Session([])))
    request = RetrievalRequest("query")
    payload = _cursor_payload(request)
    mutation(payload)
    with pytest.raises(InvalidRetrievalCursorError, match="invalid"):
        asyncio.run(
            source.search(
                SecurityContext(uuid4(), uuid4()),
                RetrievalRequest("query", cursor=_encoded_cursor(payload)),
            )
        )


def test_postgres_source_rejects_cursor_from_a_different_query() -> None:
    source = PostgresConversationRetrievalSource(_Database(_Session([])))
    request = RetrievalRequest("query")
    payload = _cursor_payload(request)
    with pytest.raises(InvalidRetrievalCursorError, match="invalid"):
        asyncio.run(
            source.search(
                SecurityContext(uuid4(), uuid4()),
                RetrievalRequest("different query", cursor=_encoded_cursor(payload)),
            )
        )

"""Source adapters stay on their owner's table and access boundary."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from waxprep.database.conversation_schema import conversation_records
from waxprep.database.notebook_knowledge_schema import knowledge_claims, knowledge_items
from waxprep.database.notebook_schema import notebook_revisions
from waxprep.database.relationship_discovery_schema import relationship_assertions
from waxprep.database.retrieval import (
    PostgresLexicalTableSource,
    postgres_notebook_knowledge_source,
    postgres_notebook_revision_source,
    postgres_relationship_assertion_source,
)
from waxprep.retrieval import (
    RetrievalFilter,
    RetrievalFilterOperator,
    RetrievalMatchStrategy,
    RetrievalMode,
    RetrievalPage,
    RetrievalRequest,
    RetrievalSortOrder,
)
from waxprep.security import SecurityContext

NOW = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)


class Result:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows

    def mappings(self) -> Result:
        return self

    def all(self) -> list[dict[str, object]]:
        return self.rows


class Session:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows
        self.statements: list[object] = []

    async def execute(self, statement: object) -> Result:
        self.statements.append(statement)
        return Result(self.rows)


class Transaction:
    def __init__(self, session: Session) -> None:
        self.session = session

    async def __aenter__(self) -> Session:
        return self.session

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        return False


class Database:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.contexts: list[SecurityContext] = []

    def authorized_transaction(self, context: SecurityContext) -> Transaction:
        self.contexts.append(context)
        return Transaction(self.session)


def row(source_id=None, *, score=0.5, recorded_at=NOW, locator="owned-source:record"):
    return {
        "source_id": source_id or uuid4(),
        "recorded_at": recorded_at,
        "source_locator": locator,
        "retrieval_score": score,
    }


def source_for(database: Database, name: str):
    if name == "relationship_discovery":
        return postgres_relationship_assertion_source(database)  # type: ignore[arg-type]
    if name == "student_notebook_revision":
        return postgres_notebook_revision_source(database)  # type: ignore[arg-type]
    return postgres_notebook_knowledge_source(database)  # type: ignore[arg-type]


def test_owner_full_text_vectors_encode_document_field_weights() -> None:
    assert "setweight" not in str(conversation_records.c.search_vector.computed.sqltext)
    relationship_vector = str(relationship_assertions.c.search_vector.computed.sqltext)
    assert "setweight" in relationship_vector and "evidence" in relationship_vector
    assert "'C'" in relationship_vector and "temporal_context" in relationship_vector
    revision_vector = str(notebook_revisions.c.search_vector.computed.sqltext)
    assert (
        "title" in revision_vector
        and "content" in revision_vector
        and "setweight" in revision_vector
    )
    item_vector = str(knowledge_items.c.search_vector.computed.sqltext)
    assert "label" in item_vector and "item_kind" in item_vector and "setweight" in item_vector
    assert "to_tsvector" in str(knowledge_claims.c.search_vector.computed.sqltext)


@pytest.mark.parametrize(
    ("source_name", "expected"),
    [
        ("relationship_discovery", "relationship_discovery"),
        ("student_notebook_revision", "student_notebook_revision"),
        ("student_notebook_knowledge", "student_notebook_knowledge"),
    ],
)
def test_stage_sources_search_owner_scoped_rows_without_returning_text(
    source_name, expected
) -> None:
    context = SecurityContext(uuid4(), uuid4())
    session = Session([row()])
    database = Database(session)
    source = source_for(database, source_name)
    page = asyncio.run(
        source.search(
            context,
            RetrievalRequest(
                "unanticipated words", page_size=3, recorded_after=NOW, recorded_before=NOW
            ),
        )
    )
    assert source.source_system == expected
    assert page.hits[0].source_system == expected
    assert page.hits[0].source_locator == "owned-source:record"
    assert page.hits[0].recorded_at == NOW
    assert page.hits[0].score == 0.5
    assert "content" not in page.hits[0].__dataclass_fields__
    assert database.contexts == [context]
    compiled = str(session.statements[0].compile(dialect=postgresql.dialect()))
    assert "owner_principal_id" in compiled
    assert "tenant_id" in compiled
    assert "search_vector" in compiled
    if source_name == "student_notebook_revision":
        assert "status" in compiled


def test_generic_source_continues_oldest_first_with_composite_keyset() -> None:
    context = SecurityContext(uuid4(), uuid4())
    source = postgres_notebook_knowledge_source(Database(Session([row(score=0.5), row(score=0.6)])))  # type: ignore[arg-type]
    request = RetrievalRequest("topic", page_size=1, sort_order=RetrievalSortOrder.RECORDED_ASC)
    first = asyncio.run(source.search(context, request))
    assert first.next_cursor is not None
    session = Session([row(score=0.5)])
    continuation = postgres_notebook_knowledge_source(Database(session))  # type: ignore[arg-type]
    asyncio.run(
        continuation.search(
            context,
            RetrievalRequest(
                "topic",
                page_size=1,
                sort_order=RetrievalSortOrder.RECORDED_ASC,
                cursor=first.next_cursor,
            ),
        )
    )
    sql = str(session.statements[-1].compile(dialect=postgresql.dialect()))
    assert "student_notebook_knowledge_claims.recorded_at >" in sql
    assert "student_notebook_knowledge_claims.id >" in sql


def test_generic_source_continues_newest_first_with_composite_keyset() -> None:
    context = SecurityContext(uuid4(), uuid4())
    source = postgres_notebook_knowledge_source(Database(Session([row(score=0.5), row(score=0.6)])))  # type: ignore[arg-type]
    request = RetrievalRequest("topic", page_size=1, sort_order=RetrievalSortOrder.RECORDED_DESC)
    first = asyncio.run(source.search(context, request))
    assert first.next_cursor is not None
    session = Session([row(score=0.5)])
    continuation = postgres_notebook_knowledge_source(Database(session))  # type: ignore[arg-type]
    asyncio.run(
        continuation.search(
            context,
            RetrievalRequest(
                "topic",
                page_size=1,
                sort_order=RetrievalSortOrder.RECORDED_DESC,
                cursor=first.next_cursor,
            ),
        )
    )
    sql = str(session.statements[-1].compile(dialect=postgresql.dialect()))
    assert "student_notebook_knowledge_claims.recorded_at <" in sql
    assert "student_notebook_knowledge_claims.id <" in sql


def test_generic_source_honors_historical_sort_order() -> None:
    context = SecurityContext(uuid4(), uuid4())
    session = Session([row(score=0.5)])
    source = postgres_notebook_knowledge_source(Database(session))  # type: ignore[arg-type]
    asyncio.run(
        source.search(
            context,
            RetrievalRequest("topic", sort_order=RetrievalSortOrder.RECORDED_DESC),
        )
    )
    sql = str(session.statements[-1].compile(dialect=postgresql.dialect()))
    assert "student_notebook_knowledge_claims.recorded_at DESC" in sql
    assert "student_notebook_knowledge_claims.id DESC" in sql


def test_generic_source_uses_source_qualified_structured_filters_only() -> None:
    context = SecurityContext(uuid4(), uuid4())
    session = Session([row(score=0.74)])
    source = postgres_notebook_knowledge_source(Database(session))  # type: ignore[arg-type]
    request = RetrievalRequest(
        "photosynthesis",
        filters=(
            RetrievalFilter(
                "student_notebook_knowledge.state", RetrievalFilterOperator.EQ, "candidate"
            ),
            RetrievalFilter(
                "student_notebook_knowledge.stance",
                RetrievalFilterOperator.IN,
                ("asserts", "uncertain"),
            ),
            RetrievalFilter("conversation_history.speaker", RetrievalFilterOperator.EQ, "student"),
        ),
    )
    asyncio.run(source.search(context, request))
    sql = str(session.statements[-1].compile(dialect=postgresql.dialect()))
    assert "student_notebook_knowledge_claims.state =" in sql
    assert "student_notebook_knowledge_claims.stance IN" in sql
    assert "conversation_records.speaker" not in sql


def test_notebook_claim_adapter_applies_valid_time_and_observation_filters() -> None:
    context = SecurityContext(uuid4(), uuid4())
    session = Session([])
    source = postgres_notebook_knowledge_source(Database(session))  # type: ignore[arg-type]
    filters = (
        RetrievalFilter(
            "student_notebook_knowledge.valid_at",
            RetrievalFilterOperator.VALID_AT,
            "2026-12-06T10:00:00+00:00",
        ),
        RetrievalFilter(
            "student_notebook_knowledge.observed_at",
            RetrievalFilterOperator.GTE,
            "2026-12-01T00:00:00+00:00",
        ),
        RetrievalFilter(
            "student_notebook_knowledge.valid_until",
            RetrievalFilterOperator.LTE,
            "2027-01-01T00:00:00+00:00",
        ),
    )
    asyncio.run(source.search(context, RetrievalRequest("claim", filters=filters)))
    sql = str(session.statements[-1].compile(dialect=postgresql.dialect()))
    assert "student_notebook_knowledge_claims.valid_from <=" in sql
    assert "student_notebook_knowledge_claims.valid_until >=" in sql
    assert "student_notebook_knowledge_claims.observed_at >=" in sql
    assert "student_notebook_knowledge_claims.valid_until <=" in sql


def test_generic_source_rejects_invalid_temporal_operator_for_a_non_temporal_field() -> None:
    context = SecurityContext(uuid4(), uuid4())
    source = postgres_notebook_knowledge_source(Database(Session([])))  # type: ignore[arg-type]
    request = RetrievalRequest(
        "claim",
        filters=(
            RetrievalFilter(
                "student_notebook_knowledge.state",
                RetrievalFilterOperator.GTE,
                "2026-12-06T00:00:00+00:00",
            ),
        ),
    )
    with pytest.raises(ValueError, match="timestamp field"):
        asyncio.run(source.search(context, request))


def test_generic_source_rejects_valid_at_on_a_scalar_metadata_field() -> None:
    context = SecurityContext(uuid4(), uuid4())
    source = postgres_notebook_knowledge_source(Database(Session([])))  # type: ignore[arg-type]
    request = RetrievalRequest(
        "claim",
        filters=(
            RetrievalFilter(
                "student_notebook_knowledge.state",
                RetrievalFilterOperator.VALID_AT,
                "2026-12-06T00:00:00+00:00",
            ),
        ),
    )
    with pytest.raises(ValueError, match="valid_at is not supported"):
        asyncio.run(source.search(context, request))


def test_generic_source_rejects_range_comparison_on_interval_tuple() -> None:
    context = SecurityContext(uuid4(), uuid4())
    source = postgres_notebook_knowledge_source(Database(Session([])))  # type: ignore[arg-type]
    request = RetrievalRequest(
        "claim",
        filters=(
            RetrievalFilter(
                "student_notebook_knowledge.valid_at",
                RetrievalFilterOperator.EQ,
                "2026-12-06T00:00:00+00:00",
            ),
        ),
    )
    with pytest.raises(ValueError, match="range comparisons"):
        asyncio.run(source.search(context, request))


def test_generic_source_rejects_unsupported_filter_in_its_namespace() -> None:
    context = SecurityContext(uuid4(), uuid4())
    source = postgres_notebook_knowledge_source(Database(Session([])))  # type: ignore[arg-type]
    request = RetrievalRequest(
        "photosynthesis",
        filters=(
            RetrievalFilter(
                "student_notebook_knowledge.internal_sql", RetrievalFilterOperator.EQ, "1 OR 1=1"
            ),
        ),
    )
    with pytest.raises(ValueError, match="unsupported structured filter"):
        asyncio.run(source.search(context, request))


def test_notebook_claim_adapter_supports_fuzzy_lexical_mode() -> None:
    context = SecurityContext(uuid4(), uuid4())
    session = Session([row(score=0.74)])
    source = postgres_notebook_knowledge_source(Database(session))  # type: ignore[arg-type]
    page = asyncio.run(
        source.search(
            context,
            RetrievalRequest("mitocondria", mode=RetrievalMode.FUZZY_LEXICAL),
        )
    )
    assert page.hits[0].strategy is RetrievalMatchStrategy.FUZZY_LEXICAL
    sql = str(session.statements[-1].compile(dialect=postgresql.dialect()))
    assert "<%" in sql
    assert "word_similarity" in sql
    assert "retrieval_subject_knowledge_item.search_text" in sql
    assert "retrieval_object_knowledge_item.search_text" in sql


def test_source_page_is_bounded_and_uses_a_source_owned_cursor() -> None:
    context = SecurityContext(uuid4(), uuid4())
    first, second = uuid4(), uuid4()
    session = Session([row(first, score=0.8), row(second, score=0.7)])
    source = postgres_notebook_knowledge_source(Database(session))  # type: ignore[arg-type]
    page = asyncio.run(source.search(context, RetrievalRequest("predicate", page_size=1)))
    assert len(page.hits) == 1
    assert page.hits[0].source_id == str(first)
    assert page.next_cursor is not None
    session.rows = [row(second, score=0.7)]
    continued = asyncio.run(
        source.search(context, RetrievalRequest("predicate", page_size=1, cursor=page.next_cursor))
    )
    assert continued.hits[0].source_id == str(second)
    assert continued.next_cursor is None


def test_generic_source_rejects_bad_scope_or_request_and_bad_source_name() -> None:
    database = Database(Session([]))
    with pytest.raises(ValueError, match="source_system"):
        PostgresLexicalTableSource(
            database,  # type: ignore[arg-type]
            source_system=" ",
            from_clause=None,
            id_column=None,
            recorded_at_column=None,
            search_vector_column=None,
            search_text_column=None,
            tenant_column=None,
            owner_column=None,
            locator_expression=None,
        )
    source = postgres_relationship_assertion_source(database)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="trusted context"):
        asyncio.run(source.search(object(), RetrievalRequest("query")))  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="trusted context"):
        asyncio.run(source.search(SecurityContext(uuid4(), uuid4()), object()))  # type: ignore[arg-type]
    assert asyncio.run(
        source.search(SecurityContext(uuid4(), uuid4()), RetrievalRequest("query"))
    ) == RetrievalPage(())

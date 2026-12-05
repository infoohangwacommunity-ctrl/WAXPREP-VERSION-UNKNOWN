"""Focused tests for scoped cross-source candidate pool and link reads."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from waxprep.database.relationship_discovery import PostgresRelationshipDiscoveryRepository
from waxprep.relationship_discovery import RelationshipSource
from waxprep.security import SecurityContext

NOW = datetime(2026, 12, 5, tzinfo=UTC)


class Result:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows


class Session:
    def __init__(self, results):
        self.results, self.statements = list(results), []

    async def execute(self, statement):
        self.statements.append(statement)
        return self.results.pop(0)


class Transaction:
    def __init__(self, session, exits):
        self.session, self.exits = session, exits

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, exc_type, exc, tb):
        self.exits.append(exc_type)
        return False


class Database:
    def __init__(self, session):
        self.session, self.exits = session, []

    def authorized_transaction(self, context):
        assert isinstance(context, SecurityContext)
        return Transaction(self.session, self.exits)


def assertion_row(assertion_id, discovery_id, context, source):
    return {
        "id": assertion_id,
        "discovery_id": discovery_id,
        "tenant_id": context.tenant_id,
        "owner_principal_id": context.principal_id,
        "subject": "mitochondria",
        "predicate": "produce",
        "object": "cellular ATP",
        "evidence": "Mitochondria produce ATP for cellular processes.",
        "model_confidence": 0.8,
        "temporal_context": None,
        "discovered_at": NOW,
        "source_system": source.source_system,
        "source_id": source.source_id,
        "source_locator": source.source_locator,
    }


def test_comparison_pool_scopes_owner_excludes_source_and_bounds_limit():
    context = SecurityContext(uuid4(), uuid4())
    source = RelationshipSource("conversation_history", uuid4(), "record:2")
    prior = RelationshipSource("knowledge_document", uuid4(), "page:4")
    session = Session([Result([assertion_row(uuid4(), uuid4(), context, prior)])])
    database = Database(session)
    repository = PostgresRelationshipDiscoveryRepository(database)

    async def check():
        page = await repository.find_comparison_pool(context, source, limit=10)
        assert page.assertions[0].source == prior
        params = session.statements[0].compile().params.values()
        assert source.source_id in params and context.tenant_id in params
        assert context.principal_id in params and database.exits == [None]
        with pytest.raises(ValueError, match="between"):
            await repository.find_comparison_pool(context, source, limit=21)
        with pytest.raises(TypeError, match="context"):
            await repository.find_comparison_pool(object(), source)  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="exclude_source"):
            await repository.find_comparison_pool(context, object())  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="integer"):
            await repository.find_comparison_pool(context, source, limit=True)

    asyncio.run(check())


def test_recent_candidate_and_comparison_reads_expose_stable_keyset_cursors():
    context = SecurityContext(uuid4(), uuid4())
    excluded = RelationshipSource("conversation_history", uuid4(), "current")
    old_source = RelationshipSource("knowledge_document", uuid4(), "old")
    newest, older = UUID(int=2), UUID(int=1)
    rows = [
        assertion_row(newest, uuid4(), context, old_source),
        assertion_row(older, uuid4(), context, old_source),
    ]
    first_db = Database(Session([Result(rows)]))
    repository = PostgresRelationshipDiscoveryRepository(first_db)

    async def check():
        page = await repository.find_comparison_pool(context, excluded, limit=1)
        assert tuple(item.assertion_id for item in page.assertions) == (newest,)
        assert (page.next_before_discovered_at, page.next_before_assertion_id) == (NOW, newest)
        statement = first_db.session.statements[0]
        assert statement._limit_clause.value == 2
        assert context.tenant_id in statement.compile().params.values()
        assert context.principal_id in statement.compile().params.values()

        older_db = Database(Session([Result([rows[1]])]))
        second = await PostgresRelationshipDiscoveryRepository(older_db).find_comparison_pool(
            context, excluded, limit=1,
            before_discovered_at=page.next_before_discovered_at,
            before_assertion_id=page.next_before_assertion_id,
        )
        assert tuple(item.assertion_id for item in second.assertions) == (older,)
        assert second.next_before_assertion_id is None
        cursor_params = older_db.session.statements[0].compile().params.values()
        assert newest in cursor_params and NOW in cursor_params
        with pytest.raises(ValueError, match="both be set"):
            await repository.find_comparison_pool(
                context, excluded, before_discovered_at=NOW
            )

    asyncio.run(check())


def test_recent_assertion_window_scopes_owner_and_bounds_the_candidate_pool():
    context = SecurityContext(uuid4(), uuid4())
    source = RelationshipSource("conversation_history", uuid4(), "record:8")
    row = assertion_row(uuid4(), uuid4(), context, source)
    session = Session([Result([row])])
    database = Database(session)
    repository = PostgresRelationshipDiscoveryRepository(database)

    async def check():
        page = await repository.find_recent_assertions(context, limit=4)
        assert len(page.assertions) == 1
        assert page.assertions[0].source == source
        statement = session.statements[0]
        params = statement.compile().params.values()
        assert context.tenant_id in params and context.principal_id in params
        assert statement._limit_clause.value == 5  # bounded page plus one lookahead row
        assert database.exits == [None]
        with pytest.raises(ValueError, match="between"):
            await repository.find_recent_assertions(context, limit=21)
        with pytest.raises(TypeError, match="integer"):
            await repository.find_recent_assertions(context, limit=True)
        with pytest.raises(TypeError, match="context"):
            await repository.find_recent_assertions(object())  # type: ignore[arg-type]
        empty = Database(Session([Result([])]))
        assert (
            await PostgresRelationshipDiscoveryRepository(empty).find_recent_assertions(context)
        ).assertions == ()

    asyncio.run(check())


def test_link_read_returns_both_source_assertions_with_scoped_queries():
    context = SecurityContext(uuid4(), uuid4())
    left_source = RelationshipSource("conversation_history", uuid4(), "record:1")
    right_source = RelationshipSource("knowledge_document", uuid4(), "page:4")
    left_id, right_id = uuid4(), uuid4()
    link = {
        "id": uuid4(),
        "left_assertion_id": left_id,
        "right_assertion_id": right_id,
        "tenant_id": context.tenant_id,
        "owner_principal_id": context.principal_id,
        "relationship": "describes a process in different wording",
        "model_confidence": 0.77,
        "discovered_at": NOW,
    }
    rows = [
        assertion_row(left_id, uuid4(), context, left_source),
        assertion_row(right_id, uuid4(), context, right_source),
    ]
    session = Session([Result([link]), Result(rows)])
    database = Database(session)
    repository = PostgresRelationshipDiscoveryRepository(database)

    async def check():
        page = await repository.find_cross_source_links(context, (left_id,))
        assert len(page.links) == 1
        value = page.links[0]
        assert value.left.source == left_source and value.right.source == right_source
        assert value.left.assertion_id == left_id and value.right.assertion_id == right_id
        assert value.relationship == link["relationship"] and value.model_confidence == 0.77
        assert len(session.statements) == 2 and database.exits == [None]
        empty = Database(Session([]))
        assert (
            await PostgresRelationshipDiscoveryRepository(empty).find_cross_source_links(
                context, ()
            )
        ).links == ()
        with pytest.raises(TypeError, match="UUID"):
            await repository.find_cross_source_links(context, ("bad",))
        with pytest.raises(ValueError, match="50"):
            await repository.find_cross_source_links(context, (uuid4(),) * 51)
        with pytest.raises(TypeError, match="context"):
            await repository.find_cross_source_links(object(), ())  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="integer"):
            await repository.find_cross_source_links(context, (left_id,), limit=True)
        with pytest.raises(ValueError, match="between"):
            await repository.find_cross_source_links(context, (left_id,), limit=0)
        no_links = Database(Session([Result([])]))
        assert (
            await PostgresRelationshipDiscoveryRepository(no_links).find_cross_source_links(
                context, (left_id,)
            )
        ).links == ()

    asyncio.run(check())

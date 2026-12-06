"""Live PostgreSQL checks for private Stage 33B relationship candidates."""

from __future__ import annotations

from secrets import token_hex
from uuid import uuid4

from pydantic import SecretStr
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine

from waxprep.config import Settings
from waxprep.database.postgres import PostgresDatabase
from waxprep.database.relationship_discovery import PostgresRelationshipDiscoveryRepository
from waxprep.database.retrieval import postgres_relationship_assertion_source
from waxprep.relationship_discovery import (
    CrossSourceRelationshipCandidate,
    RelationshipCandidate,
    RelationshipSource,
)
from waxprep.retrieval import RetrievalMode, RetrievalRequest
from waxprep.security import SecurityContext


async def exercise_live_relationship_discovery(url: str) -> None:
    """Check extraction persistence, exact cross-source lookup and owner isolation."""
    admin_engine = create_async_engine(url, connect_args={"ssl": "disable", "timeout": 5})
    role = f"w33b_{uuid4().hex[:12]}"
    password = token_hex(32)
    database: PostgresDatabase | None = None
    owner, peer, other = uuid4(), uuid4(), uuid4()
    shared_tenant, other_tenant = uuid4(), uuid4()
    context_owner = SecurityContext(owner, shared_tenant)
    context_peer = SecurityContext(peer, shared_tenant)
    context_other = SecurityContext(other, other_tenant)

    try:
        async with admin_engine.begin() as connection:
            await connection.execute(
                text(
                    f'''CREATE ROLE "{role}" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                    NOINHERIT NOBYPASSRLS PASSWORD '{password}' '''
                )
            )
            await connection.execute(text(f'GRANT USAGE ON SCHEMA waxprep TO "{role}"'))
            await connection.execute(
                text(f'GRANT SELECT, INSERT ON waxprep.relationship_discoveries TO "{role}"')
            )
            await connection.execute(
                text(f'GRANT SELECT, INSERT ON waxprep.relationship_assertions TO "{role}"')
            )
            await connection.execute(
                text(f'GRANT SELECT, INSERT ON waxprep.relationship_cross_source_links TO "{role}"')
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
            privileges = await connection.execute(
                text(
                    "SELECT rolsuper, rolbypassrls, "
                    "has_table_privilege(:role, 'waxprep.relationship_assertions', 'UPDATE'), "
                    "has_table_privilege(:role, 'waxprep.relationship_assertions', 'DELETE'), "
                    "has_table_privilege(:role, 'waxprep.relationship_discoveries', 'UPDATE'), "
                    "has_table_privilege(:role, 'waxprep.relationship_discoveries', 'DELETE'), "
                    "has_table_privilege(:role, 'waxprep.relationship_cross_source_links', 'UPDATE'), "
                    "has_table_privilege(:role, 'waxprep.relationship_cross_source_links', 'DELETE') "
                    "FROM pg_roles WHERE rolname=:role"
                ),
                {"role": role},
            )
            assert privileges.one() == (False, False, False, False, False, False, False, False)
            security = await connection.execute(
                text(
                    "SELECT relname, relrowsecurity, relforcerowsecurity "
                    "FROM pg_class WHERE oid IN "
                    "('waxprep.relationship_discoveries'::regclass, "
                    "'waxprep.relationship_assertions'::regclass, "
                    "'waxprep.relationship_cross_source_links'::regclass) ORDER BY relname"
                )
            )
            assert security.all() == [
                ("relationship_assertions", True, True),
                ("relationship_cross_source_links", True, True),
                ("relationship_discoveries", True, True),
            ]
            await connection.execute(
                text("INSERT INTO waxprep.principals (id, status) VALUES (:id, 'active')"),
                [{"id": owner}, {"id": peer}, {"id": other}],
            )
            await connection.execute(
                text("INSERT INTO waxprep.tenants (id) VALUES (:id)"),
                [{"id": shared_tenant}, {"id": other_tenant}],
            )
            await connection.execute(
                text(
                    "INSERT INTO waxprep.tenant_memberships "
                    "(tenant_id, principal_id, role, status) "
                    "VALUES (:tenant, :principal, 'member', 'active')"
                ),
                [
                    {"tenant": shared_tenant, "principal": owner},
                    {"tenant": shared_tenant, "principal": peer},
                    {"tenant": other_tenant, "principal": other},
                ],
            )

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
        repository = PostgresRelationshipDiscoveryRepository(database)
        source_a = RelationshipSource("conversation_history", uuid4(), "record:4")
        source_b = RelationshipSource("knowledge_document", uuid4(), "page:2")
        candidate_a = RelationshipCandidate(
            "neuron",
            "is a structural component of",
            "nervous system",
            "Neurons are components of the nervous system.",
            0.82,
            "in this source",
        )
        candidate_b = RelationshipCandidate(
            "Nervous System",
            "contains",
            "neurons",
            "The nervous system contains neurons.",
            0.77,
            None,
        )
        first = await repository.save_candidates(context_owner, source_a, (candidate_a,))
        search_source = postgres_relationship_assertion_source(database)
        lexical_hits = await search_source.search(
            context_owner, RetrievalRequest("structural component nervous system")
        )
        assert [hit.source_id for hit in lexical_hits.hits] == [
            str(first.assertions[0].assertion_id)
        ]
        assert (
            await repository.get_assertion_by_id(context_owner, first.assertions[0].assertion_id)
            == first.assertions[0]
        )
        assert (
            await repository.get_assertion_by_id(context_peer, first.assertions[0].assertion_id)
            is None
        )
        fuzzy_hits = await search_source.search(
            context_owner,
            RetrievalRequest("neuronn", mode=RetrievalMode.FUZZY_LEXICAL),
        )
        assert str(first.assertions[0].assertion_id) in {hit.source_id for hit in fuzzy_hits.hits}
        assert (
            await search_source.search(context_peer, RetrievalRequest("structural component"))
        ).hits == ()
        assert (
            await search_source.search(context_other, RetrievalRequest("structural component"))
        ).hits == ()
        recent = await repository.find_recent_assertions(context_owner)
        assert tuple(item.assertion_id for item in recent.assertions) == (
            first.assertions[0].assertion_id,
        )
        assert (await repository.find_recent_assertions(context_peer)).assertions == ()
        assert (await repository.find_recent_assertions(context_other)).assertions == ()
        comparison_pool = await repository.find_comparison_pool(context_owner, source_b)
        assert tuple(item.assertion_id for item in comparison_pool.assertions) == (
            first.assertions[0].assertion_id,
        )
        new_assertion_id = uuid4()
        second = await repository.save_discovery(
            context_owner,
            source_b,
            (candidate_b,),
            (new_assertion_id,),
            comparison_pool.assertions,
            (
                CrossSourceRelationshipCandidate(
                    new_assertion_id,
                    first.assertions[0].assertion_id,
                    "describes a related biological process",
                    0.76,
                ),
            ),
        )
        assert len(first.assertions) == len(second.assertions) == 1
        assert len(second.cross_source_links) == 1
        assert second.cross_source_links[0].left.assertion_id == new_assertion_id
        assert second.cross_source_links[0].right.assertion_id == first.assertions[0].assertion_id
        owner_links = await repository.find_cross_source_links(context_owner, (new_assertion_id,))
        assert len(owner_links.links) == 1
        assert owner_links.links[0].relationship == "describes a related biological process"
        assert (
            await repository.find_cross_source_links(context_peer, (new_assertion_id,))
        ).links == ()
        assert (
            await repository.find_cross_source_links(context_other, (new_assertion_id,))
        ).links == ()
        assert first.assertions[0].source == source_a
        assert first.assertions[0].candidate == candidate_a
        related = await repository.find_related(context_owner, ("NEURON", "NEURONS"), limit=10)
        assert len(related.assertions) == 2
        assert {item.source.source_id for item in related.assertions} == {
            source_a.source_id,
            source_b.source_id,
        }
        assert {item.candidate.subject for item in related.assertions} == {
            "neuron",
            "Nervous System",
        }
        # Same-tenant and cross-tenant peers see no evidence or source references.
        assert (await repository.find_related(context_peer, ("neuron",))).assertions == ()
        assert (await repository.find_related(context_other, ("neuron",))).assertions == ()

        # Seed enough separately sourced assertions to cross one complete recent
        # page. Older candidates remain addressable via keyset continuation.
        for index in range(22):
            await repository.save_candidates(
                context_owner,
                RelationshipSource("conversation_history", uuid4(), f"history:{index}"),
                (
                    RelationshipCandidate(
                        f"older-{index}",
                        "mentions",
                        "continuation test",
                        f"Synthetic history record {index}.",
                        0.5,
                        None,
                    ),
                ),
            )
        recent_page = await repository.find_recent_assertions(context_owner, limit=20)
        assert len(recent_page.assertions) == 20
        assert recent_page.next_before_discovered_at is not None
        assert recent_page.next_before_assertion_id is not None
        older_page = await repository.find_recent_assertions(
            context_owner,
            limit=20,
            before_discovered_at=recent_page.next_before_discovered_at,
            before_assertion_id=recent_page.next_before_assertion_id,
        )
        assert len(older_page.assertions) >= 1
        assert first.assertions[0].assertion_id in {
            item.assertion_id for item in (*recent_page.assertions, *older_page.assertions)
        }
        cross_source_first = await repository.find_comparison_pool(
            context_owner, RelationshipSource("knowledge_document", uuid4(), "new"), limit=20
        )
        assert len(cross_source_first.assertions) == 20
        assert cross_source_first.next_before_assertion_id is not None
        cross_source_older = await repository.find_comparison_pool(
            context_owner,
            RelationshipSource("knowledge_document", uuid4(), "new"),
            limit=20,
            before_discovered_at=cross_source_first.next_before_discovered_at,
            before_assertion_id=cross_source_first.next_before_assertion_id,
        )
        assert first.assertions[0].assertion_id in {
            item.assertion_id
            for item in (*cross_source_first.assertions, *cross_source_older.assertions)
        }
        assert (await repository.find_recent_assertions(context_peer, limit=20)).assertions == ()
        assert (await repository.find_recent_assertions(context_other, limit=20)).assertions == ()
    finally:
        if database is not None:
            await database.stop()
        async with admin_engine.begin() as connection:
            await connection.execute(
                text(
                    "DELETE FROM waxprep.relationship_cross_source_links WHERE owner_principal_id=:id"
                ),
                {"id": owner},
            )
            await connection.execute(
                text("DELETE FROM waxprep.relationship_assertions WHERE owner_principal_id=:id"),
                {"id": owner},
            )
            await connection.execute(
                text("DELETE FROM waxprep.relationship_discoveries WHERE owner_principal_id=:id"),
                {"id": owner},
            )
            await connection.execute(
                text("DELETE FROM waxprep.tenant_memberships WHERE principal_id IN (:a, :b, :c)"),
                {"a": owner, "b": peer, "c": other},
            )
            await connection.execute(
                text("DELETE FROM waxprep.principals WHERE id IN (:a, :b, :c)"),
                {"a": owner, "b": peer, "c": other},
            )
            await connection.execute(
                text("DELETE FROM waxprep.tenants WHERE id IN (:a, :b)"),
                {"a": shared_tenant, "b": other_tenant},
            )
            exists = await connection.scalar(
                text("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=:role)"),
                {"role": role},
            )
            if exists:
                await connection.execute(text(f'DROP OWNED BY "{role}"'))
                await connection.execute(text(f'DROP ROLE "{role}"'))
        await admin_engine.dispose()

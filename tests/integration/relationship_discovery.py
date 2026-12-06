"""Live PostgreSQL checks for private Stage 33B relationship candidates."""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256
from secrets import token_hex
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import create_async_engine

from waxprep.config import Settings
from waxprep.database.lifecycle_dependencies import PostgresLifecycleDependencyRepository
from waxprep.database.postgres import PostgresDatabase
from waxprep.database.relationship_discovery import PostgresRelationshipDiscoveryRepository
from waxprep.database.relationship_discovery_runs import PostgresDiscoveryRunRepository
from waxprep.database.relationship_graph import PostgresRelationshipGraphRepository
from waxprep.database.retrieval import postgres_relationship_assertion_source
from waxprep.relationship_discovery import (
    CrossSourceRelationshipCandidate,
    RelationshipCandidate,
    RelationshipSource,
)
from waxprep.relationship_discovery_events import (
    DiscoveryOutboxRepository,
    SourceAvailableEvent,
    insert_source_available_event,
)
from waxprep.relationship_discovery_infrastructure import (
    AssertionAssessment,
    BoundedRelationshipGraph,
    ComparisonBatch,
    DiscoveryRunKey,
    DiscoveryRunState,
    EvidenceSpan,
    EvidenceSupport,
    GraphDirection,
    GraphTraversalRequest,
    ModelExecutionProvenance,
    SourceRevision,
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
            for table in (
                "relationship_discovery_runs",
                "relationship_discovery_outbox",
            ):
                await connection.execute(
                    text(f'GRANT SELECT, INSERT, UPDATE ON waxprep.{table} TO "{role}"')
                )
            for table in (
                "relationship_discovery_run_batches",
                "relationship_entity_mentions",
                "relationship_entity_match_candidates",
                "student_notebook_knowledge_evidence",
            ):
                await connection.execute(
                    text(f'GRANT SELECT, INSERT ON waxprep.{table} TO "{role}"')
                )
            await connection.execute(
                text(
                    f'''GRANT SELECT (id, tenant_id, owner_principal_id, source_system,
                    source_id, source_locator, source_revision_id, source_content_digest,
                    source_type, source_occurred_at, source_created_at, source_modified_at,
                    status, checkpoint, staged_candidates, provenance, comparison_pages,
                    compared_candidates, staged_links, lease_expires_at, lease_token, error_code,
                    created_at, updated_at, published_at, idempotency_key)
                    ON waxprep.relationship_discovery_runs TO "{role}"'''
                )
            )
            await connection.execute(
                text(
                    f'''GRANT SELECT (event_id, tenant_id, owner_principal_id, source_system,
                    source_id, source_locator, source_revision_id, source_content_digest,
                    source_type, source_occurred_at, source_created_at, source_modified_at,
                    idempotency_key, status, attempts, available_at, lease_expires_at,
                    run_id, job_id, created_at)
                    ON waxprep.relationship_discovery_outbox TO "{role}"'''
                )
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
                    "'waxprep.relationship_cross_source_links'::regclass, "
                    "'waxprep.relationship_discovery_runs'::regclass, "
                    "'waxprep.relationship_discovery_run_batches'::regclass, "
                    "'waxprep.relationship_discovery_outbox'::regclass, "
                    "'waxprep.relationship_entity_mentions'::regclass, "
                    "'waxprep.relationship_entity_match_candidates'::regclass) ORDER BY relname"
                )
            )
            assert security.all() == [
                ("relationship_assertions", True, True),
                ("relationship_cross_source_links", True, True),
                ("relationship_discoveries", True, True),
                ("relationship_discovery_outbox", True, True),
                ("relationship_discovery_run_batches", True, True),
                ("relationship_discovery_runs", True, True),
                ("relationship_entity_match_candidates", True, True),
                ("relationship_entity_mentions", True, True),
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

        # Transactional source notification contains only a source reference/digest;
        # repeated dispatch remains safe through the run idempotency key.
        source_event_text = "I now understand how neurons transmit signals."
        event_revision = SourceRevision(
            RelationshipSource("conversation_history", uuid4(), "record:event"),
            "revision:event-1",
            sha256(source_event_text.encode()).hexdigest(),
            "conversation_record",
            occurred_at=datetime.now(UTC),
        )
        event = SourceAvailableEvent(
            uuid4(), context_owner, event_revision, "event:revision:event-1"
        )
        async with database.authorized_transaction(context_owner) as session:
            await insert_source_available_event(session, event)
        outbox = DiscoveryOutboxRepository(database)
        claimed_events = await outbox.claim(context_owner, limit=1)
        assert len(claimed_events) == 1
        assert claimed_events[0].revision == event_revision
        assert await outbox.claim(context_peer, limit=1) == ()
        # Simulate process death after claim and before submit: the expired leased
        # row must be claimable again without first being manually reset to pending.
        async with database.authorized_transaction(context_owner) as session:
            await session.execute(
                text(
                    "UPDATE waxprep.relationship_discovery_outbox SET lease_expires_at=now() - interval '1 second' WHERE event_id=:event_id"
                ),
                {"event_id": event.event_id},
            )
        reclaimed = await outbox.claim(context_owner, limit=1)
        assert tuple(item.event_id for item in reclaimed) == (event.event_id,)
        assert await outbox.release_for_retry(context_owner, event.event_id, delay_seconds=0)
        reclaimed = await outbox.claim(context_owner, limit=1)
        assert tuple(item.event_id for item in reclaimed) == (event.event_id,)
        assert await outbox.mark_enqueued(context_owner, event.event_id, "job:test-1")
        assert await outbox.claim(context_owner, limit=1) == ()

        # A complete run stages output, checkpoints one bounded batch and only
        # exposes the assertion and candidate edge after atomic publication.
        runs = PostgresDiscoveryRunRepository(database)
        run_key = DiscoveryRunKey(event_revision, "event:revision:event-1", "33b-v2")
        created_run = await runs.create_or_get_run(context_owner, run_key)
        assert await runs.create_or_get_run(context_owner, run_key) == created_run
        peer_run = await runs.create_or_get_run(context_peer, run_key)
        assert peer_run != created_run
        claimed_run = await runs.claim_run(context_owner, created_run.run_id, lease_seconds=30)
        assert claimed_run is not None
        assert claimed_run.lease_token is not None
        stale_lease_token = claimed_run.lease_token
        assert await runs.claim_run(context_owner, created_run.run_id, lease_seconds=30) is None
        async with database.authorized_transaction(context_owner) as session:
            await session.execute(
                text(
                    "UPDATE waxprep.relationship_discovery_runs SET lease_expires_at=now() - interval '1 second' WHERE id=:run_id"
                ),
                {"run_id": created_run.run_id},
            )
        claimed_run = await runs.claim_run(context_owner, created_run.run_id, lease_seconds=30)
        assert claimed_run is not None and claimed_run.lease_token is not None
        assert claimed_run.lease_token != stale_lease_token
        assert not await runs.renew_run_lease(
            context_owner, created_run.run_id, lease_token=stale_lease_token, lease_seconds=30
        )
        assert claimed_run.status is DiscoveryRunState.EXTRACTING
        new_candidate = RelationshipCandidate(
            "neurons",
            "transmit signals through",
            "electrical and chemical processes",
            "neurons transmit signals",
            0.72,
        )
        new_span = EvidenceSpan.from_quote(
            event_revision, source_event_text, new_candidate.evidence
        )
        execution = ModelExecutionProvenance(
            "33b-v2",
            "assertion-v2",
            "prompt-v3",
            "c" * 64,
            model_provider="test",
            model_profile="synthetic",
            model_version="v1",
        )
        with pytest.raises(Exception, match="lease"):
            await runs.save_extraction(
                context_owner,
                created_run.run_id,
                (new_candidate,),
                (new_span,),
                (AssertionAssessment(EvidenceSupport.SUPPORTED, "synthetic-test"),),
                execution,
                lease_token=stale_lease_token,
            )
        staged = await runs.save_extraction(
            context_owner,
            created_run.run_id,
            (new_candidate,),
            (new_span,),
            (AssertionAssessment(EvidenceSupport.SUPPORTED, "synthetic-test"),),
            execution,
            lease_token=claimed_run.lease_token,
        )
        assert len(staged.staged_assertion_ids) == 1
        staged_id = staged.staged_assertion_ids[0]
        edge_candidate = CrossSourceRelationshipCandidate(
            staged_id,
            first.assertions[0].assertion_id,
            "extends an earlier sourced observation",
            0.61,
            "temporal_development",
            "directed",
            "The new source describes subsequent understanding of the same concept.",
        )
        saved_batch = await runs.save_comparison_batch(
            context_owner,
            created_run.run_id,
            ComparisonBatch(
                0,
                (staged_id, first.assertions[0].assertion_id),
                (edge_candidate,),
                None,
                True,
            ),
            lease_token=claimed_run.lease_token,
        )
        assert saved_batch.status is DiscoveryRunState.READY_TO_PUBLISH
        published = await runs.publish_run(
            context_owner, created_run.run_id, lease_token=claimed_run.lease_token
        )
        assert published.complete
        discovered = await repository.get_assertion_by_id(context_owner, staged_id)
        assert discovered is not None
        assert discovered.source_revision_id == event_revision.revision_id
        assert discovered.source_content_digest == event_revision.content_digest
        assert discovered.evidence_start == source_event_text.index(new_candidate.evidence)
        assert discovered.verification_outcome == EvidenceSupport.SUPPORTED.value
        assert await repository.get_assertion_by_id(context_peer, staged_id) is None
        dependencies = await PostgresLifecycleDependencyRepository(database).find_dependencies(
            context_owner, event_revision
        )
        assert {item.dependent_kind for item in dependencies} >= {
            "source_event",
            "discovery_run",
            "discovery_record",
            "relationship_assertion",
            "relationship_link",
        }
        peer_dependencies = await PostgresLifecycleDependencyRepository(database).find_dependencies(
            context_peer, event_revision
        )
        assert tuple(item.dependent_id for item in peer_dependencies) == (peer_run.run_id,)
        assert {item.dependent_kind for item in peer_dependencies} == {"discovery_run"}
        assert all(item.owner_principal_id == peer for item in peer_dependencies)
        assert all(item.dependent_id != created_run.run_id for item in peer_dependencies)
        graph = BoundedRelationshipGraph(PostgresRelationshipGraphRepository(database))
        path_result = await graph.traverse(
            context_owner,
            GraphTraversalRequest((staged_id,), max_depth=2, direction=GraphDirection.BOTH),
        )
        assert any(
            path.links[0].rationale == edge_candidate.rationale for path in path_result.paths
        )
        assert (
            await BoundedRelationshipGraph(PostgresRelationshipGraphRepository(database)).traverse(
                context_peer,
                GraphTraversalRequest((staged_id,), max_depth=2, direction=GraphDirection.BOTH),
            )
        ).paths == ()

        # Empty extraction is a valid abstention and must publish a completed
        # discovery with no assertion or comparison-batch rows.
        empty_revision = SourceRevision(
            RelationshipSource("conversation_history", uuid4(), "record:empty"),
            "revision:empty-1",
            sha256(b"No supported relationship here.").hexdigest(),
            "conversation_record",
        )
        empty_run = await runs.create_or_get_run(
            context_owner, DiscoveryRunKey(empty_revision, "event:empty", "33b-v2")
        )
        empty_claim = await runs.claim_run(context_owner, empty_run.run_id, lease_seconds=30)
        assert empty_claim is not None and empty_claim.lease_token is not None
        empty_staged = await runs.save_extraction(
            context_owner,
            empty_run.run_id,
            (),
            (),
            (),
            execution,
            lease_token=empty_claim.lease_token,
        )
        assert empty_staged.status is DiscoveryRunState.READY_TO_PUBLISH
        empty_published = await runs.publish_run(
            context_owner, empty_run.run_id, lease_token=empty_claim.lease_token
        )
        assert empty_published.status is DiscoveryRunState.PUBLISHED
        assert empty_published.staged_assertion_ids == ()
        assert await runs.load_staged_candidates(context_owner, empty_run.run_id) == ()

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
                text(
                    "DELETE FROM waxprep.relationship_entity_match_candidates WHERE owner_principal_id=:id"
                ),
                {"id": owner},
            )
            await connection.execute(
                text(
                    "DELETE FROM waxprep.relationship_entity_mentions WHERE owner_principal_id=:id"
                ),
                {"id": owner},
            )
            await connection.execute(
                text(
                    "DELETE FROM waxprep.relationship_discovery_run_batches WHERE owner_principal_id=:id"
                ),
                {"id": owner},
            )
            await connection.execute(
                text(
                    "DELETE FROM waxprep.relationship_discovery_outbox WHERE owner_principal_id=:id"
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
                text(
                    "DELETE FROM waxprep.relationship_discovery_runs "
                    "WHERE owner_principal_id IN (:a, :b, :c)"
                ),
                {"a": owner, "b": peer, "c": other},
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

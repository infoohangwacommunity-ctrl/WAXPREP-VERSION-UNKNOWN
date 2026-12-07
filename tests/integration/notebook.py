"""Live PostgreSQL Stage 35 persistence, scope, CAS, idempotency and lifecycle checks."""

from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime
from secrets import token_hex
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import make_url, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

from waxprep.config import Settings
from waxprep.context.notebook_sources import (
    CompositeNotebookKnowledgeVerifier,
    ConversationHistoryNotebookVerifier,
    RelationshipDiscoveryNotebookVerifier,
)
from waxprep.conversation_history import ConversationSpeaker
from waxprep.database.conversation_history import PostgresConversationHistoryRepository
from waxprep.database.embeddings import PostgresEmbeddingRepository
from waxprep.database.notebook import PostgresNotebookRepository
from waxprep.database.notebook_knowledge import PostgresNotebookKnowledgeRepository
from waxprep.database.postgres import PostgresDatabase
from waxprep.database.relationship_discovery import PostgresRelationshipDiscoveryRepository
from waxprep.database.retrieval import (
    postgres_notebook_knowledge_source,
    postgres_notebook_revision_source,
)
from waxprep.embeddings import (
    EmbeddingContractError,
    EmbeddingProfile,
    EmbeddingPurpose,
    EmbeddingReference,
    EmbeddingVector,
    NotebookEmbeddingIndexer,
)
from waxprep.notebook import (
    NotebookConflictError,
    NotebookCurator,
    NotebookEntryKind,
    NotebookEntryStatus,
    NotebookEvidenceError,
    NotebookOperation,
    NotebookReadStatus,
    NotebookRevision,
    NotebookSourceReference,
)
from waxprep.notebook_knowledge import (
    KnowledgeClaimStance,
    KnowledgeClaimState,
    KnowledgeDecisionActor,
    KnowledgeEvidenceRole,
    NotebookKnowledgeClaim,
    NotebookKnowledgeConflictError,
    NotebookKnowledgeCurator,
    NotebookKnowledgeEvidence,
    NotebookKnowledgeEvidenceError,
)
from waxprep.relationship_discovery import RelationshipCandidate, RelationshipSource
from waxprep.retrieval import (
    RetrievalFilter,
    RetrievalFilterOperator,
    RetrievalMode,
    RetrievalRequest,
)
from waxprep.security import SecurityContext


async def exercise_live_student_notebook(url: str) -> None:
    """Exercise real source resolution and Notebook mutations as a restricted role."""
    admin_engine = create_async_engine(url, connect_args={"ssl": "disable", "timeout": 5})
    role = f"w35_{uuid4().hex[:12]}"
    password = token_hex(32)
    database: PostgresDatabase | None = None
    owner, peer, other = uuid4(), uuid4(), uuid4()
    tenant, other_tenant = uuid4(), uuid4()
    owner_context = SecurityContext(owner, tenant)
    peer_context = SecurityContext(peer, tenant)
    other_context = SecurityContext(other, other_tenant)
    conversation_id = None
    entry_id = None
    try:
        async with admin_engine.begin() as connection:
            await connection.execute(
                text(
                    f'''CREATE ROLE "{role}" LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
                NOINHERIT NOBYPASSRLS PASSWORD '{password}' '''
                )
            )
            await connection.execute(text(f'GRANT USAGE ON SCHEMA waxprep TO "{role}"'))
            for table in (
                "student_notebooks",
                "student_notebook_entries",
                "student_notebook_revisions",
                "student_notebook_source_references",
                "student_notebook_overview_revisions",
                "student_notebook_operations",
                "notebook_embedding_work",
                "semantic_embeddings",
                "embedding_profiles",
                "student_notebook_knowledge_items",
                "student_notebook_knowledge_claims",
                "student_notebook_knowledge_evidence",
                "student_notebook_knowledge_decisions",
            ):
                await connection.execute(
                    text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON waxprep.{table} TO "{role}"')
                )
            for table in ("relationship_discoveries", "relationship_assertions"):
                await connection.execute(
                    text(f'GRANT SELECT, INSERT ON waxprep.{table} TO "{role}"')
                )
            await connection.execute(
                text(f'GRANT SELECT, INSERT ON waxprep.conversations TO "{role}"')
            )
            await connection.execute(
                text(f'GRANT UPDATE (last_record_order) ON waxprep.conversations TO "{role}"')
            )
            await connection.execute(
                text(f'GRANT SELECT, INSERT ON waxprep.conversation_records TO "{role}"')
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
            await connection.execute(
                text("INSERT INTO waxprep.principals (id, status) VALUES (:id, 'active')"),
                [{"id": owner}, {"id": peer}, {"id": other}],
            )
            await connection.execute(
                text("INSERT INTO waxprep.tenants (id) VALUES (:id)"),
                [{"id": tenant}, {"id": other_tenant}],
            )
            await connection.execute(
                text(
                    "INSERT INTO waxprep.tenant_memberships "
                    "(tenant_id, principal_id, role, status) "
                    "VALUES (:tenant, :principal, 'member', 'active')"
                ),
                [
                    {"tenant": tenant, "principal": owner},
                    {"tenant": tenant, "principal": peer},
                    {"tenant": other_tenant, "principal": other},
                ],
            )
            rls = await connection.execute(
                text(
                    "SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class "
                    "WHERE oid IN ('waxprep.student_notebooks'::regclass, "
                    "'waxprep.student_notebook_entries'::regclass, "
                    "'waxprep.student_notebook_revisions'::regclass, "
                    "'waxprep.student_notebook_source_references'::regclass, "
                    "'waxprep.student_notebook_overview_revisions'::regclass, "
                    "'waxprep.student_notebook_operations'::regclass, "
                    "'waxprep.notebook_embedding_work'::regclass, "
                    "'waxprep.student_notebook_knowledge_items'::regclass, "
                    "'waxprep.student_notebook_knowledge_claims'::regclass, "
                    "'waxprep.student_notebook_knowledge_evidence'::regclass, "
                    "'waxprep.student_notebook_knowledge_decisions'::regclass) ORDER BY relname"
                )
            )
            assert all(enabled and forced for _, enabled, forced in rls.all())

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
        history = PostgresConversationHistoryRepository(database)
        notebook = PostgresNotebookRepository(database, embedding_work_enabled=True)
        embedding_repository = PostgresEmbeddingRepository(database)
        test_profile = EmbeddingProfile("pg-test-v1", "fixture", "fixture-model", "1", 3)

        async def persist_test_vector(revision_value):
            content = f"{revision_value.title}\n{revision_value.content}"
            digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
            await embedding_repository.upsert(
                owner_context,
                EmbeddingReference(
                    "student_notebook_revision",
                    str(revision_value.revision_id),
                    str(revision_value.revision_id),
                    f"entry:{revision_value.entry_id}:revision:{revision_value.revision_number}:chars:0-{len(content)}",
                    revision_value.created_at,
                    digest,
                    0,
                    len(content),
                ),
                test_profile,
                EmbeddingVector((1.0, 0.0, 0.0)),
            )

        with pytest.raises(TypeError, match="revision UUID"):
            await notebook.get_revision_by_id(owner_context, object())  # type: ignore[arg-type]
        curator = NotebookCurator(notebook, ConversationHistoryNotebookVerifier(history))
        knowledge_repository = PostgresNotebookKnowledgeRepository(database)
        with pytest.raises(TypeError, match="claim UUID"):
            await knowledge_repository.get_claim_by_id(owner_context, object())  # type: ignore[arg-type]
        async with database.authorized_transaction(owner_context) as session:
            with pytest.raises(NotebookKnowledgeConflictError, match="unavailable in this scope"):
                await knowledge_repository._load_claim(session, owner_context, uuid4())
        relationship_repository = PostgresRelationshipDiscoveryRepository(database)
        knowledge_curator = NotebookKnowledgeCurator(
            knowledge_repository,
            CompositeNotebookKnowledgeVerifier((
                ConversationHistoryNotebookVerifier(history),
                RelationshipDiscoveryNotebookVerifier(relationship_repository),
            )),
        )
        with pytest.raises(NotebookKnowledgeConflictError, match="initialized scoped Notebook"):
            await knowledge_curator.create_item(
                peer_context, notebook_entry_id=uuid4(), label="no Notebook", item_kind="item"
            )
        with pytest.raises(TypeError, match="claim must be"):
            await knowledge_repository.propose_claim(owner_context, claim=object())  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="SecurityContext"):
            await knowledge_repository.propose_claim(object(), claim=object())  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="SecurityContext"):
            await knowledge_repository.decide_claim(
                object(),
                claim_id=uuid4(),
                expected_revision=1,
                new_state=KnowledgeClaimState.RETAINED,
                actor=KnowledgeDecisionActor.CURATOR,
                rationale="review",
                operation_id=uuid4(),
            )  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="SecurityContext"):
            await notebook.read_overview(object())  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="SecurityContext"):
            await notebook.list_active_entries(object())  # type: ignore[arg-type]
        for invalid_size, error in ((True, TypeError), (101, ValueError), (0, ValueError)):
            with pytest.raises(error):
                await notebook.list_active_entries(owner_context, page_size=invalid_size)
        with pytest.raises(ValueError, match="cursor fields"):
            await notebook.list_active_entries(owner_context, before_entry_id=uuid4())
        with pytest.raises(ValueError, match="timezone-aware"):
            await notebook.list_active_entries(
                owner_context, before_updated_at=datetime(2026, 1, 1), before_entry_id=uuid4()
            )
        with pytest.raises(TypeError, match="entry UUID"):
            await notebook.get_entry(owner_context, "not-a-uuid")  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="trusted context"):
            await notebook.create_entry(
                object(),
                operation_id=uuid4(),
                expected_notebook_version=0,
                kind=NotebookEntryKind.OBSERVATION,
                title="x",
                content="y",
                source_references=(),
            )  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="operation_id"):
            await notebook.create_entry(
                owner_context,
                operation_id=object(),
                expected_notebook_version=0,
                kind=NotebookEntryKind.OBSERVATION,
                title="x",
                content="y",
                source_references=(),
            )  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="archive or delete"):
            await notebook.change_entry_status(
                owner_context,
                operation_id=uuid4(),
                entry_id=uuid4(),
                expected_notebook_version=0,
                expected_entry_version=1,
                status=NotebookEntryStatus.ACTIVE,
            )
        with pytest.raises(ValueError, match="tuple of unique IDs"):
            await notebook.update_overview(
                owner_context,
                operation_id=uuid4(),
                expected_notebook_version=0,
                content="",
                entry_ids=[uuid4()],
            )  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="SecurityContext"):
            await notebook.update_overview(
                object(),
                operation_id=uuid4(),
                expected_notebook_version=0,
                content="",
                entry_ids=(),
            )  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="overview content"):
            await notebook.update_overview(
                owner_context,
                operation_id=uuid4(),
                expected_notebook_version=0,
                content="x" * 20_001,
                entry_ids=(),
            )
        with pytest.raises(ValueError, match="must reference"):
            await notebook.update_overview(
                owner_context,
                operation_id=uuid4(),
                expected_notebook_version=0,
                content="orphan overview",
                entry_ids=(),
            )
        conversation = await history.create_conversation(owner_context)
        conversation_id = conversation.conversation_id
        record = await history.append_record(
            owner_context,
            conversation_id,
            ConversationSpeaker.PARTICIPANT,
            "I understand difficult ideas better when I see a worked example first.",
        )
        relationship_repository = PostgresRelationshipDiscoveryRepository(database)
        stage33b_result = await relationship_repository.save_candidates(
            owner_context,
            RelationshipSource(
                "conversation_history",
                conversation_id,
                f"conversation:{conversation_id}:order:{record.order_number}",
            ),
            (
                RelationshipCandidate(
                    subject="worked examples",
                    predicate="help explain",
                    object="difficult ideas",
                    evidence=record.content,
                    model_confidence=0.55,
                ),
            ),
        )
        stage33b_assertion = stage33b_result.assertions[0]
        assert (
            await relationship_repository.get_assertion_by_id(
                owner_context, stage33b_assertion.assertion_id
            )
            == stage33b_assertion
        )
        assert (
            await relationship_repository.get_assertion_by_id(
                peer_context, stage33b_assertion.assertion_id
            )
            is None
        )
        with pytest.raises(TypeError, match="context"):
            await relationship_repository.get_assertion_by_id(
                object(), stage33b_assertion.assertion_id
            )  # type: ignore[arg-type]
        with pytest.raises(TypeError, match="assertion_id"):
            await relationship_repository.get_assertion_by_id(
                owner_context,
                "bad",  # type: ignore[arg-type]
            )
        stage33b_reference = NotebookSourceReference(
            "relationship_discovery",
            str(stage33b_assertion.assertion_id),
            f"assertion:{stage33b_assertion.assertion_id}",
            stage33b_assertion.discovered_at,
        )
        reference = NotebookSourceReference(
            "conversation_history",
            str(record.record_id),
            f"conversation:{conversation_id}:order:{record.order_number}",
            record.recorded_at,
        )
        # The legacy/default owner path remains available when the durable
        # embedding handoff is not opted into its repository composition.
        handoff_disabled = PostgresNotebookRepository(database)
        prior = await handoff_disabled.read_overview(owner_context)
        disabled_entry = await handoff_disabled.create_entry(
            owner_context,
            operation_id=uuid4(),
            expected_notebook_version=prior.version,
            kind=NotebookEntryKind.OBSERVATION,
            title="No embedding handoff",
            content="The default repository does not enqueue indexing work.",
            source_references=(reference,),
        )
        assert disabled_entry.entry is not None
        async with database.authorized_transaction(owner_context) as session:
            disabled_work = await session.scalar(
                text("SELECT count(*) FROM waxprep.notebook_embedding_work WHERE revision_id=:id"),
                {"id": disabled_entry.entry.revision.revision_id},
            )
            assert disabled_work == 0
        await handoff_disabled.change_entry_status(
            owner_context,
            operation_id=uuid4(),
            entry_id=disabled_entry.entry.entry_id,
            expected_notebook_version=disabled_entry.notebook_version,
            expected_entry_version=disabled_entry.entry.version,
            status=NotebookEntryStatus.DELETED,
        )
        empty = await notebook.read_overview(owner_context)
        assert empty.status is NotebookReadStatus.EMPTY
        created = await curator.create_entry(
            owner_context,
            operation_id=uuid4(),
            expected_notebook_version=empty.version,
            kind=NotebookEntryKind.DIRECT_STATEMENT,
            title="Student's exact statement",
            content="I understand difficult ideas better when I see a worked example first.",
            source_references=(reference,),
            observed_at=record.recorded_at,
        )
        assert created.operation is NotebookOperation.CREATE
        assert created.entry is not None
        await persist_test_vector(created.entry.revision)
        incompatible_profile = EmbeddingProfile(
            test_profile.profile_id,
            test_profile.provider,
            "different-model-same-dimensions",
            test_profile.model_version,
            test_profile.dimensions,
            max_input_characters=test_profile.max_input_characters,
            chunk_overlap_characters=test_profile.chunk_overlap_characters,
            batch_size=test_profile.batch_size,
            query_prefix=test_profile.query_prefix,
            passage_prefix=test_profile.passage_prefix,
            output_dimensions_parameter=test_profile.output_dimensions_parameter,
        )
        with pytest.raises(EmbeddingContractError, match="already bound"):
            await embedding_repository.upsert(
                owner_context,
                EmbeddingReference(
                    "student_notebook_revision",
                    str(created.entry.revision.revision_id),
                    str(created.entry.revision.revision_id),
                    "entry:profile-conflict:revision:1:chars:0-1",
                    created.entry.revision.created_at,
                    hashlib.sha256(
                        f"{created.entry.revision.title}\n{created.entry.revision.content}".encode()
                    ).hexdigest(),
                    0,
                    1,
                ),
                incompatible_profile,
                EmbeddingVector((1.0, 0.0, 0.0)),
            )
        with pytest.raises(DBAPIError, match="embedding profile manifests are immutable"):
            async with database.authorized_transaction(owner_context) as session:
                await session.execute(
                    text(
                        "UPDATE waxprep.embedding_profiles SET model=:model "
                        "WHERE profile_id=:profile_id"
                    ),
                    {"model": "attempted-mutation", "profile_id": test_profile.profile_id},
                )
        first_semantic = await embedding_repository.search(
            owner_context,
            test_profile,
            EmbeddingVector((1.0, 0.0, 0.0)),
            source_systems=("student_notebook_revision",),
            limit=10,
            request=RetrievalRequest("query", mode=RetrievalMode.SEMANTIC),
        )
        assert any(
            hit.source_id == str(created.entry.revision.revision_id) for hit in first_semantic.hits
        )
        peer_semantic = await embedding_repository.search(
            peer_context,
            test_profile,
            EmbeddingVector((1.0, 0.0, 0.0)),
            source_systems=("student_notebook_revision",),
            limit=10,
            request=RetrievalRequest("query", mode=RetrievalMode.SEMANTIC),
        )
        assert peer_semantic.hits == ()
        async with database.authorized_transaction(owner_context) as session:
            pending_index = await session.scalar(
                text(
                    "SELECT count(*) FROM waxprep.notebook_embedding_work "
                    "WHERE revision_id=:id AND status='pending'"
                ),
                {"id": created.entry.revision.revision_id},
            )
            assert pending_index == 1
        entry_id = created.entry.entry_id
        assert created.entry.revision.kind is NotebookEntryKind.DIRECT_STATEMENT
        assert created.entry.revision.source_references == (reference,)
        assert await notebook.is_current_revision(owner_context, created.entry.revision.revision_id)
        assert not await notebook.is_current_revision(
            peer_context, created.entry.revision.revision_id
        )
        revision_search = postgres_notebook_revision_source(database)
        revision_hits = await revision_search.search(
            owner_context,
            RetrievalRequest("worked example first", mode=RetrievalMode.EXACT),
        )
        revision_hit = next(
            hit
            for hit in revision_hits.hits
            if hit.source_id == str(created.entry.revision.revision_id)
        )
        assert revision_hit.source_locator == f"entry:{entry_id}:revision:1"
        assert (
            await notebook.get_revision_by_id(owner_context, created.entry.revision.revision_id)
            == created.entry.revision
        )
        assert (
            await notebook.get_revision_by_id(peer_context, created.entry.revision.revision_id)
            is None
        )
        assert (
            await revision_search.search(peer_context, RetrievalRequest("worked example first"))
        ).hits == ()
        concept_item = await knowledge_curator.create_item(
            owner_context,
            notebook_entry_id=entry_id,
            label="worked examples",
            item_kind="learning strategy",
        )
        idea_item = await knowledge_curator.create_item(
            owner_context,
            notebook_entry_id=entry_id,
            label="difficult ideas",
            item_kind="learning topic",
        )
        claim_evidence = NotebookKnowledgeEvidence(
            stage33b_reference,
            record.content,
            KnowledgeEvidenceRole.CONTEXTUALIZES_RELATIONSHIP,
        )
        claim = await knowledge_curator.propose_claim(
            owner_context,
            subject_item_id=concept_item.item_id,
            predicate="helps the learner understand",
            object_item_id=idea_item.item_id,
            stance=KnowledgeClaimStance.ASSERTS,
            evidence=(claim_evidence,),
            observed_at=record.recorded_at,
        )
        assert claim.state is KnowledgeClaimState.CANDIDATE
        assert claim.subject_label == "worked examples"
        assert claim.object_label == "difficult ideas"
        claim_search = postgres_notebook_knowledge_source(database)
        claim_hits = await claim_search.search(
            owner_context,
            RetrievalRequest(
                "helps the learner understand",
                filters=(
                    RetrievalFilter(
                        "student_notebook_knowledge.state",
                        RetrievalFilterOperator.EQ,
                        "candidate",
                    ),
                    RetrievalFilter(
                        "student_notebook_knowledge.valid_at",
                        RetrievalFilterOperator.VALID_AT,
                        record.recorded_at.isoformat(),
                    ),
                ),
            ),
        )
        assert str(claim.claim_id) in {hit.source_id for hit in claim_hits.hits}
        endpoint_label_hits = await claim_search.search(
            owner_context, RetrievalRequest("worked examples")
        )
        assert str(claim.claim_id) in {hit.source_id for hit in endpoint_label_hits.hits}
        assert await knowledge_repository.get_claim_by_id(owner_context, claim.claim_id) == claim
        assert await knowledge_repository.get_claim_by_id(peer_context, claim.claim_id) is None
        assert (
            await claim_search.search(
                peer_context, RetrievalRequest("helps the learner understand")
            )
        ).hits == ()
        with pytest.raises(NotebookKnowledgeEvidenceError, match="not verified"):
            await knowledge_curator.propose_claim(
                owner_context,
                subject_item_id=concept_item.item_id,
                predicate="unsupported relation",
                object_item_id=idea_item.item_id,
                stance=KnowledgeClaimStance.ASSERTS,
                evidence=(NotebookKnowledgeEvidence(reference, "not in source"),),
            )
        with pytest.raises(NotebookKnowledgeConflictError, match="same scoped Notebook"):
            await knowledge_curator.propose_claim(
                owner_context,
                subject_item_id=uuid4(),
                predicate="unknown endpoint",
                object_item_id=idea_item.item_id,
                stance=KnowledgeClaimStance.ASSERTS,
                evidence=(claim_evidence,),
            )
        with pytest.raises(NotebookKnowledgeConflictError, match="active in-scope"):
            await knowledge_curator.create_item(
                owner_context, notebook_entry_id=uuid4(), label="out of scope", item_kind="unknown"
            )
        with pytest.raises(NotebookKnowledgeConflictError, match="unavailable in this scope"):
            await knowledge_curator.decide_claim(
                owner_context,
                claim_id=uuid4(),
                expected_revision=1,
                new_state=KnowledgeClaimState.RETAINED,
                rationale="Unknown claim must fail closed.",
                operation_id=uuid4(),
            )
        second_claim = await knowledge_curator.propose_claim(
            owner_context,
            subject_item_id=concept_item.item_id,
            predicate="may illustrate",
            object_item_id=idea_item.item_id,
            stance=KnowledgeClaimStance.UNCERTAIN,
            evidence=(claim_evidence,),
        )
        page = await knowledge_repository.find_neighborhood(owner_context, (entry_id,), limit=1)
        assert len(page.claims) == 1 and page.next_before_claim_id is not None
        older_page = await knowledge_repository.find_neighborhood(
            owner_context,
            (entry_id,),
            limit=1,
            before_recorded_at=page.next_before_recorded_at,
            before_claim_id=page.next_before_claim_id,
        )
        assert len(older_page.claims) == 1 and older_page.next_before_claim_id is None
        assert {page.claims[0].claim_id, older_page.claims[0].claim_id} == {
            claim.claim_id,
            second_claim.claim_id,
        }
        peer_page = await knowledge_repository.find_neighborhood(peer_context, (entry_id,))
        assert peer_page.claims == ()
        other_page = await knowledge_repository.find_neighborhood(other_context, (entry_id,))
        assert other_page.claims == ()
        with pytest.raises(TypeError, match="SecurityContext"):
            await knowledge_repository.find_neighborhood(object(), (entry_id,))  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="non-empty tuple"):
            await knowledge_repository.find_neighborhood(owner_context, ())
        with pytest.raises(TypeError, match="must contain UUIDs"):
            await knowledge_repository.find_neighborhood(owner_context, ("bad",))  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="unique"):
            await knowledge_repository.find_neighborhood(owner_context, (entry_id, entry_id))
        with pytest.raises(TypeError, match="integer"):
            await knowledge_repository.find_neighborhood(owner_context, (entry_id,), limit=True)
        with pytest.raises(ValueError, match="between"):
            await knowledge_repository.find_neighborhood(owner_context, (entry_id,), limit=21)
        with pytest.raises(ValueError, match="cursor fields"):
            await knowledge_repository.find_neighborhood(
                owner_context, (entry_id,), before_claim_id=uuid4()
            )
        with pytest.raises(ValueError, match="timezone-aware"):
            await knowledge_repository.find_neighborhood(
                owner_context,
                (entry_id,),
                before_recorded_at=datetime(2026, 1, 1),
                before_claim_id=uuid4(),
            )
        with pytest.raises(TypeError, match="before_claim_id"):
            await knowledge_repository.find_neighborhood(
                owner_context,
                (entry_id,),
                before_recorded_at=record.recorded_at,
                before_claim_id="bad",  # type: ignore[arg-type]
            )
        decision_operation_id = uuid4()
        retained, decision = await knowledge_curator.decide_claim(
            owner_context,
            claim_id=claim.claim_id,
            expected_revision=claim.revision,
            new_state=KnowledgeClaimState.RETAINED,
            rationale="Retained as a useful, source-backed relationship claim; not a truth finding.",
            operation_id=decision_operation_id,
            actor=KnowledgeDecisionActor.CURATOR,
        )
        assert retained.state is KnowledgeClaimState.RETAINED
        assert decision.previous_state is KnowledgeClaimState.CANDIDATE
        replayed, replayed_decision = await knowledge_curator.decide_claim(
            owner_context,
            claim_id=claim.claim_id,
            expected_revision=claim.revision,
            new_state=KnowledgeClaimState.RETAINED,
            rationale="Retained as a useful, source-backed relationship claim; not a truth finding.",
            operation_id=decision_operation_id,
            actor=KnowledgeDecisionActor.CURATOR,
        )
        assert replayed_decision == decision and replayed.state is KnowledgeClaimState.RETAINED
        with pytest.raises(NotebookKnowledgeConflictError, match="different knowledge decision"):
            await knowledge_curator.decide_claim(
                owner_context,
                claim_id=claim.claim_id,
                expected_revision=claim.revision,
                new_state=KnowledgeClaimState.RETAINED,
                rationale="Same operation token but altered request.",
                operation_id=decision_operation_id,
                actor=KnowledgeDecisionActor.CURATOR,
            )
        superseded, superseded_decision = await knowledge_curator.decide_claim(
            owner_context,
            claim_id=claim.claim_id,
            expected_revision=retained.revision,
            new_state=KnowledgeClaimState.SUPERSEDED,
            rationale="A later claim will replace this relationship candidate.",
            operation_id=uuid4(),
            actor=KnowledgeDecisionActor.SYSTEM,
        )
        assert superseded.state is KnowledgeClaimState.SUPERSEDED
        assert superseded_decision.actor is KnowledgeDecisionActor.SYSTEM
        with pytest.raises(NotebookKnowledgeConflictError, match="transition"):
            await knowledge_curator.decide_claim(
                owner_context,
                claim_id=claim.claim_id,
                expected_revision=superseded.revision,
                new_state=KnowledgeClaimState.RETAINED,
                rationale="A terminal superseded claim cannot become retained again.",
                operation_id=uuid4(),
            )
        with pytest.raises(NotebookKnowledgeConflictError, match="changed since it was read"):
            await knowledge_curator.decide_claim(
                owner_context,
                claim_id=claim.claim_id,
                expected_revision=claim.revision,
                new_state=KnowledgeClaimState.DISPUTED,
                rationale="Stale revision must not overwrite the retained decision.",
                operation_id=uuid4(),
            )
        async with database.authorized_transaction(owner_context) as session:
            persisted = await notebook._get_or_create(session, owner_context)
            assert persisted["owner_principal_id"] == owner
        current_notebook = await notebook.read_overview(owner_context)
        with pytest.raises(NotebookEvidenceError, match="student-authored"):
            await curator.create_entry(
                owner_context,
                operation_id=uuid4(),
                expected_notebook_version=current_notebook.version,
                kind=NotebookEntryKind.DIRECT_STATEMENT,
                title="Fabricated attribution",
                content="The student says they dislike mathematics, which is unsupported.",
                source_references=(reference,),
            )
        owner_page = await notebook.list_active_entries(owner_context)
        assert tuple(item.entry_id for item in owner_page.entries) == (entry_id,)
        assert await notebook.get_entry(peer_context, entry_id) is None
        assert await notebook.get_entry(other_context, entry_id) is None
        assert (await notebook.list_active_entries(peer_context)).entries == ()
        assert (await notebook.list_active_entries(other_context)).entries == ()

        # An overview referencing active notes becomes stale after archiving them.
        overview_before = await notebook.read_overview(owner_context)
        await curator.update_overview(
            owner_context,
            operation_id=uuid4(),
            expected_notebook_version=overview_before.version,
            content="Current note overview.",
            entry_ids=(entry_id,),
        )
        assert (await notebook.read_overview(owner_context)).status is NotebookReadStatus.READY
        current_version = (await notebook.read_overview(owner_context)).version
        archived_from_empty = await curator.change_entry_status(
            owner_context,
            operation_id=uuid4(),
            entry_id=entry_id,
            expected_notebook_version=current_version,
            expected_entry_version=created.entry.version,
            status=NotebookEntryStatus.ARCHIVED,
        )
        assert archived_from_empty.entry is not None
        assert (await notebook.read_overview(owner_context)).status is NotebookReadStatus.STALE
        reactivated_from_empty = await curator.revise_entry(
            owner_context,
            operation_id=uuid4(),
            entry_id=entry_id,
            expected_notebook_version=archived_from_empty.notebook_version,
            expected_entry_version=archived_from_empty.entry.version,
            kind=NotebookEntryKind.OBSERVATION,
            title="Reactivated evidence",
            content="The note is active again after a new revision.",
            source_references=(reference,),
        )
        assert reactivated_from_empty.entry is not None
        stale_archive = await curator.change_entry_status(
            owner_context,
            operation_id=uuid4(),
            entry_id=entry_id,
            expected_notebook_version=reactivated_from_empty.notebook_version,
            expected_entry_version=reactivated_from_empty.entry.version,
            status=NotebookEntryStatus.ARCHIVED,
        )
        assert stale_archive.entry is not None
        assert (await notebook.read_overview(owner_context)).status is NotebookReadStatus.STALE
        reactivated_after_stale_archive = await curator.revise_entry(
            owner_context,
            operation_id=uuid4(),
            entry_id=entry_id,
            expected_notebook_version=stale_archive.notebook_version,
            expected_entry_version=stale_archive.entry.version,
            kind=NotebookEntryKind.OBSERVATION,
            title="Reactivated after stale overview",
            content="A second revision reactivates the archived note.",
            source_references=(reference,),
        )
        assert reactivated_after_stale_archive.entry is not None
        current_version = reactivated_after_stale_archive.notebook_version
        with pytest.raises(NotebookConflictError, match="current Notebook"):
            async with database.authorized_transaction(owner_context) as session:
                await notebook._load_entry(
                    session,
                    {
                        "id": entry_id,
                        "version": 999,
                        "tenant_id": tenant,
                        "owner_principal_id": owner,
                    },
                )

        # Optimistic CAS rejects stale competing writes; a repeated operation ID
        # returns the original result, while reusing it with other inputs conflicts.
        op_id = uuid4()
        first_proposal = dict(
            operation_id=op_id,
            entry_id=entry_id,
            expected_notebook_version=current_version,
            expected_entry_version=reactivated_after_stale_archive.entry.version,
            kind=NotebookEntryKind.OBSERVATION,
            title="Revised evidence",
            content="A revised observation grounded in the same source.",
            source_references=(reference,),
        )
        revised = await curator.revise_entry(owner_context, **first_proposal)
        assert revised.entry is not None and revised.entry.revision.revision_number == 4
        stale_only = await embedding_repository.search(
            owner_context,
            test_profile,
            EmbeddingVector((1.0, 0.0, 0.0)),
            source_systems=("student_notebook_revision",),
            limit=10,
            request=RetrievalRequest("query", mode=RetrievalMode.SEMANTIC),
        )
        assert all(
            hit.source_id != str(created.entry.revision.revision_id) for hit in stale_only.hits
        )
        await persist_test_vector(revised.entry.revision)
        current_semantic = await embedding_repository.search(
            owner_context,
            test_profile,
            EmbeddingVector((1.0, 0.0, 0.0)),
            source_systems=("student_notebook_revision",),
            limit=10,
            request=RetrievalRequest("query", mode=RetrievalMode.SEMANTIC),
        )
        assert any(
            hit.source_id == str(revised.entry.revision.revision_id)
            for hit in current_semantic.hits
        )
        assert not await notebook.is_current_revision(
            owner_context, reactivated_after_stale_archive.entry.revision.revision_id
        )
        assert await notebook.is_current_revision(owner_context, revised.entry.revision.revision_id)
        replay = await curator.revise_entry(owner_context, **first_proposal)
        assert replay.replayed is True and replay.entry == revised.entry
        with pytest.raises(NotebookConflictError, match="entry changed"):
            await curator.revise_entry(
                owner_context,
                **(
                    first_proposal
                    | {
                        "operation_id": uuid4(),
                        "expected_notebook_version": revised.notebook_version,
                        "expected_entry_version": 1,
                    }
                ),
            )
        with pytest.raises(NotebookConflictError, match="unavailable in this scope"):
            await curator.revise_entry(
                owner_context,
                operation_id=uuid4(),
                entry_id=uuid4(),
                expected_notebook_version=revised.notebook_version,
                expected_entry_version=1,
                kind=NotebookEntryKind.OBSERVATION,
                title="Unknown entry",
                content="Cannot revise an unknown or out-of-scope entry.",
                source_references=(reference,),
            )
        with pytest.raises(NotebookConflictError, match="idempotency key"):
            await curator.revise_entry(
                owner_context, **(first_proposal | {"content": "different content"})
            )
        with pytest.raises(NotebookConflictError, match="changed since"):
            await curator.revise_entry(
                owner_context, **(first_proposal | {"operation_id": uuid4()})
            )

        # Two writers read the same notebook version. Row locking plus the CAS
        # allows one, rejects the stale contender and preserves the winner.
        current = await notebook.read_overview(owner_context)
        active = await notebook.get_entry(owner_context, entry_id)
        assert active is not None

        async def competing(content: str):
            return await curator.revise_entry(
                owner_context,
                operation_id=uuid4(),
                entry_id=entry_id,
                expected_notebook_version=current.version,
                expected_entry_version=active.version,
                kind=NotebookEntryKind.OBSERVATION,
                title="Concurrent update",
                content=content,
                source_references=(reference,),
            )

        outcomes = await asyncio.gather(
            competing("first concurrent version"),
            competing("second concurrent version"),
            return_exceptions=True,
        )
        assert sum(not isinstance(item, BaseException) for item in outcomes) == 1
        assert sum(isinstance(item, NotebookConflictError) for item in outcomes) == 1
        winner = await notebook.get_entry(owner_context, entry_id)
        assert winner is not None
        assert winner.revision.content in {"first concurrent version", "second concurrent version"}

        current = await notebook.read_overview(owner_context)
        active = await notebook.get_entry(owner_context, entry_id)
        assert active is not None
        await curator.update_overview(
            owner_context,
            operation_id=uuid4(),
            expected_notebook_version=current.version,
            content="Current note before archive.",
            entry_ids=(entry_id,),
        )
        current = await notebook.read_overview(owner_context)
        active = await notebook.get_entry(owner_context, entry_id)
        assert active is not None
        await curator.update_overview(
            owner_context,
            operation_id=uuid4(),
            expected_notebook_version=current.version,
            content="",
            entry_ids=(),
        )
        current = await notebook.read_overview(owner_context)
        active = await notebook.get_entry(owner_context, entry_id)
        assert active is not None and current.status is NotebookReadStatus.STALE
        with pytest.raises(NotebookConflictError, match="Notebook changed"):
            await notebook.change_entry_status(
                owner_context,
                operation_id=uuid4(),
                entry_id=entry_id,
                expected_notebook_version=current.version - 1,
                expected_entry_version=active.version,
                status=NotebookEntryStatus.ARCHIVED,
            )
        with pytest.raises(NotebookConflictError, match="unavailable"):
            await notebook.change_entry_status(
                owner_context,
                operation_id=uuid4(),
                entry_id=uuid4(),
                expected_notebook_version=current.version,
                expected_entry_version=1,
                status=NotebookEntryStatus.ARCHIVED,
            )
        archive_operation_id = uuid4()
        archived = await curator.change_entry_status(
            owner_context,
            operation_id=archive_operation_id,
            entry_id=entry_id,
            expected_notebook_version=current.version,
            expected_entry_version=active.version,
            status=NotebookEntryStatus.ARCHIVED,
        )
        assert archived.entry is not None
        assert archived.entry.status is NotebookEntryStatus.ARCHIVED
        # A previously resolved claim reference must not bypass the same active
        # endpoint predicate used by the CI neighborhood read after archive.
        assert await knowledge_repository.get_claim_by_id(owner_context, claim.claim_id) is None
        with pytest.raises(NotebookKnowledgeConflictError, match="active Notebook entries"):
            await knowledge_curator.propose_claim(
                owner_context,
                subject_item_id=concept_item.item_id,
                predicate="cannot be promoted while archived",
                object_item_id=idea_item.item_id,
                stance=KnowledgeClaimStance.ASSERTS,
                evidence=(claim_evidence,),
            )
        archive_replay = await curator.change_entry_status(
            owner_context,
            operation_id=archive_operation_id,
            entry_id=entry_id,
            expected_notebook_version=current.version,
            expected_entry_version=active.version,
            status=NotebookEntryStatus.ARCHIVED,
        )
        assert archive_replay.replayed and archive_replay.entry == archived.entry
        assert (await notebook.list_active_entries(owner_context)).entries == ()
        assert (await notebook.read_overview(owner_context)).status is NotebookReadStatus.EMPTY

        # Re-activate by a new supported revision, then delete Notebook-only data.
        await curator.revise_entry(
            owner_context,
            operation_id=uuid4(),
            entry_id=entry_id,
            expected_notebook_version=archived.notebook_version,
            expected_entry_version=archived.entry.version,
            kind=NotebookEntryKind.RECOMMENDATION,
            title="Future suggestion",
            content="Consider offering a worked example before the abstract explanation.",
            source_references=(reference,),
        )
        overview = await notebook.read_overview(owner_context)
        refreshed_entry = await notebook.get_entry(owner_context, entry_id)
        assert refreshed_entry is not None
        with pytest.raises(NotebookConflictError, match="overview was prepared"):
            await notebook.update_overview(
                owner_context,
                operation_id=uuid4(),
                expected_notebook_version=overview.version - 1,
                content="stale overview",
                entry_ids=(entry_id,),
            )
        with pytest.raises(NotebookConflictError, match="inactive or out-of-scope"):
            await notebook.update_overview(
                owner_context,
                operation_id=uuid4(),
                expected_notebook_version=overview.version,
                content="wrong entry",
                entry_ids=(uuid4(),),
            )
        overview_operation_id = uuid4()
        await curator.update_overview(
            owner_context,
            operation_id=overview_operation_id,
            expected_notebook_version=overview.version,
            content="This learner benefits from examples.",
            entry_ids=(entry_id,),
        )
        replayed_overview = await curator.update_overview(
            owner_context,
            operation_id=overview_operation_id,
            expected_notebook_version=overview.version,
            content="This learner benefits from examples.",
            entry_ids=(entry_id,),
        )
        assert replayed_overview.replayed
        current = await notebook.read_overview(owner_context)
        refreshed_entry = await notebook.get_entry(owner_context, entry_id)
        assert refreshed_entry is not None

        # A surviving claim on another active entry may supersede the claim being
        # removed. Deletion should clear that historical pointer, not fail its FK.
        second_entry_result = await curator.create_entry(
            owner_context,
            operation_id=uuid4(),
            expected_notebook_version=current.version,
            kind=NotebookEntryKind.RECOMMENDATION,
            title="Another note",
            content="The learner also likes a second example.",
            source_references=(reference,),
        )
        assert second_entry_result.entry is not None
        surviving_subject = await knowledge_curator.create_item(
            owner_context,
            notebook_entry_id=second_entry_result.entry.entry_id,
            label="second example",
            item_kind="learning strategy",
        )
        surviving_object = await knowledge_curator.create_item(
            owner_context,
            notebook_entry_id=second_entry_result.entry.entry_id,
            label="learner",
            item_kind="person reference",
        )
        surviving_claim = NotebookKnowledgeClaim(
            claim_id=uuid4(),
            subject_item_id=surviving_subject.item_id,
            predicate="may help",
            object_item_id=surviving_object.item_id,
            stance=KnowledgeClaimStance.ASSERTS,
            state=KnowledgeClaimState.CANDIDATE,
            evidence=(claim_evidence,),
            recorded_at=datetime.now(UTC),
            supersedes_claim_id=claim.claim_id,
        )
        await knowledge_repository.propose_claim(owner_context, claim=surviving_claim)
        current = await notebook.read_overview(owner_context)
        refreshed_entry = await notebook.get_entry(owner_context, entry_id)
        assert refreshed_entry is not None

        # A surviving claim on another active entry may supersede the claim being
        # removed. Entry deletion should clear that historical pointer rather than
        # fail its self-referential FK or delete the unrelated surviving claim.
        second_entry_result = await curator.create_entry(
            owner_context,
            operation_id=uuid4(),
            expected_notebook_version=current.version,
            kind=NotebookEntryKind.RECOMMENDATION,
            title="Another note",
            content="The learner also likes a second example.",
            source_references=(reference,),
        )
        assert second_entry_result.entry is not None
        surviving_subject = await knowledge_curator.create_item(
            owner_context,
            notebook_entry_id=second_entry_result.entry.entry_id,
            label="second example",
            item_kind="learning strategy",
        )
        surviving_object = await knowledge_curator.create_item(
            owner_context,
            notebook_entry_id=second_entry_result.entry.entry_id,
            label="learner",
            item_kind="person reference",
        )
        surviving_claim = NotebookKnowledgeClaim(
            claim_id=uuid4(),
            subject_item_id=surviving_subject.item_id,
            predicate="may help",
            object_item_id=surviving_object.item_id,
            stance=KnowledgeClaimStance.ASSERTS,
            state=KnowledgeClaimState.CANDIDATE,
            evidence=(claim_evidence,),
            recorded_at=datetime.now(UTC),
            supersedes_claim_id=claim.claim_id,
        )
        await knowledge_repository.propose_claim(owner_context, claim=surviving_claim)
        current = await notebook.read_overview(owner_context)
        refreshed_entry = await notebook.get_entry(owner_context, entry_id)
        assert refreshed_entry is not None

        # Pause an index operation after owner resolution but before the provider
        # returns. Deleting the source revision while the vector is in flight must
        # make the eventual FK-backed upsert fail rather than leave an orphan.
        provider_entered = asyncio.Event()
        release_provider = asyncio.Event()

        class BlockingEmbeddingProvider:
            async def embed(self, texts, *, purpose: EmbeddingPurpose):
                provider_entered.set()
                await release_provider.wait()
                return tuple(EmbeddingVector((1.0, 0.0, 0.0)) for _ in texts)

        indexer = NotebookEmbeddingIndexer(
            notebook, embedding_repository, BlockingEmbeddingProvider(), test_profile
        )
        inflight_index = asyncio.create_task(
            indexer.index_revision(owner_context, refreshed_entry.revision.revision_id)
        )
        await provider_entered.wait()
        removed = await curator.change_entry_status(
            owner_context,
            operation_id=uuid4(),
            entry_id=entry_id,
            expected_notebook_version=current.version,
            expected_entry_version=refreshed_entry.version,
            status=NotebookEntryStatus.DELETED,
        )
        assert removed.entry is None
        release_provider.set()
        with pytest.raises(DBAPIError):
            await inflight_index
        async with database.authorized_transaction(owner_context) as session:
            assert (
                await session.scalar(
                    text(
                        "SELECT count(*) FROM waxprep.semantic_embeddings "
                        "WHERE notebook_revision_id=:revision"
                    ),
                    {"revision": refreshed_entry.revision.revision_id},
                )
                == 0
            )
        deleted_read = await notebook.read_overview(owner_context)
        assert deleted_read.status is NotebookReadStatus.EMPTY
        assert deleted_read.content == "" and deleted_read.entry_ids == ()
        assert await notebook.get_entry(owner_context, entry_id) is None
        assert (await notebook.list_active_entries(owner_context)).entries == ()
        deleted_knowledge = await knowledge_repository.find_neighborhood(owner_context, (entry_id,))
        assert deleted_knowledge.claims == ()
        surviving_after_delete = await knowledge_repository.get_claim_by_id(
            owner_context, surviving_claim.claim_id
        )
        assert surviving_after_delete is not None
        assert surviving_after_delete.supersedes_claim_id is None
        surviving_after_delete = await knowledge_repository.get_claim_by_id(
            owner_context, surviving_claim.claim_id
        )
        assert surviving_after_delete is not None
        assert surviving_after_delete.supersedes_claim_id is None
        async with database.authorized_transaction(owner_context) as session:
            remaining_claims = await session.scalar(
                text("SELECT count(*) FROM waxprep.student_notebook_knowledge_claims WHERE id=:id"),
                {"id": claim.claim_id},
            )
            remaining_items = await session.scalar(
                text(
                    "SELECT count(*) FROM waxprep.student_notebook_knowledge_items "
                    "WHERE notebook_entry_id=:id"
                ),
                {"id": entry_id},
            )
            assert remaining_claims == 0 and remaining_items == 0
        async with database.authorized_transaction(owner_context) as session:
            revisions = await session.scalar(
                text("SELECT count(*) FROM waxprep.student_notebook_revisions WHERE entry_id=:id"),
                {"id": entry_id},
            )
            overviews = await session.scalar(
                text(
                    "SELECT count(*) FROM waxprep.student_notebook_overview_revisions WHERE notebook_id=:id"
                ),
                {"id": deleted_read.notebook_id},
            )
            pending_work = await session.scalar(
                text("SELECT count(*) FROM waxprep.notebook_embedding_work WHERE entry_id=:id"),
                {"id": entry_id},
            )
            vectors = await session.scalar(
                text(
                    "SELECT count(*) FROM waxprep.semantic_embeddings "
                    "WHERE source_system='student_notebook_revision' "
                    "AND source_id IN (:first_revision, :current_revision)"
                ),
                {
                    "first_revision": str(created.entry.revision.revision_id),
                    "current_revision": str(revised.entry.revision.revision_id),
                },
            )
            assert revisions == 0 and overviews == 0
            assert pending_work == 0 and vectors == 0
        with pytest.raises(NotebookConflictError):
            await curator.revise_entry(
                owner_context,
                operation_id=uuid4(),
                entry_id=entry_id,
                expected_notebook_version=deleted_read.version,
                expected_entry_version=refreshed_entry.version,
                kind=NotebookEntryKind.OBSERVATION,
                title="Resurrection",
                content="A stale revision must not recreate deleted content.",
                source_references=(reference,),
            )
        deleted_replay = await curator.revise_entry(owner_context, **first_proposal)
        assert deleted_replay.replayed and deleted_replay.entry is None
        async with database.authorized_transaction(owner_context) as session:
            with pytest.raises(NotebookConflictError, match="current Notebook revision"):
                await notebook._load_entry(
                    session,
                    {
                        "id": entry_id,
                        "version": refreshed_entry.version,
                        "tenant_id": tenant,
                        "owner_principal_id": owner,
                    },
                )
        page_version = deleted_read.version
        page_revisions: list[NotebookRevision] = []
        for title in ("Page one", "Page two"):
            created_page_entry = await curator.create_entry(
                owner_context,
                operation_id=uuid4(),
                expected_notebook_version=page_version,
                kind=NotebookEntryKind.OBSERVATION,
                title=title,
                content=f"Evidence text for {title}.",
                source_references=(reference,),
            )
            page_version = created_page_entry.notebook_version
            assert created_page_entry.entry is not None
            page_revisions.append(created_page_entry.entry.revision)
        first_page = await notebook.list_active_entries(owner_context, page_size=1)
        assert len(first_page.entries) == 1 and first_page.next_before_entry_id is not None
        second_page = await notebook.list_active_entries(
            owner_context,
            page_size=1,
            before_updated_at=first_page.next_before_updated_at,
            before_entry_id=first_page.next_before_entry_id,
        )
        assert len(second_page.entries) == 1 and second_page.next_before_entry_id is None
        assert len(page_revisions) == 2
        await persist_test_vector(page_revisions[0])
        await persist_test_vector(page_revisions[1])
        first_page_content = f"{page_revisions[0].title}\n{page_revisions[0].content}"
        first_page_digest = hashlib.sha256(first_page_content.encode("utf-8")).hexdigest()
        for chunk_start in range(12):
            await embedding_repository.upsert(
                owner_context,
                EmbeddingReference(
                    "student_notebook_revision",
                    str(page_revisions[0].revision_id),
                    str(page_revisions[0].revision_id),
                    f"entry:{page_revisions[0].entry_id}:revision:1:chars:{chunk_start}-{chunk_start + 1}",
                    page_revisions[0].created_at,
                    first_page_digest,
                    chunk_start,
                    chunk_start + 1,
                ),
                test_profile,
                EmbeddingVector((1.0, 0.0, 0.0)),
            )
        distinct_page = await embedding_repository.search(
            owner_context,
            test_profile,
            EmbeddingVector((1.0, 0.0, 0.0)),
            source_systems=("student_notebook_revision",),
            limit=2,
            request=RetrievalRequest("query", mode=RetrievalMode.SEMANTIC, page_size=2),
        )
        assert len(distinct_page.hits) == 2
        assert {hit.source_id for hit in distinct_page.hits} == {
            str(page_revisions[0].revision_id),
            str(page_revisions[1].revision_id),
        }
    finally:
        if database is not None:
            await database.stop()
        async with admin_engine.begin() as connection:
            if conversation_id is not None:
                await connection.execute(
                    text("DELETE FROM waxprep.conversation_records WHERE conversation_id=:id"),
                    {"id": conversation_id},
                )
                await connection.execute(
                    text("DELETE FROM waxprep.conversations WHERE id=:id"), {"id": conversation_id}
                )
            await connection.execute(
                text(
                    "DELETE FROM waxprep.semantic_embeddings WHERE owner_principal_id IN (:a,:b,:c)"
                ),
                {"a": owner, "b": peer, "c": other},
            )
            # Remove Stage 36 claims/items before their RESTRICT-linked Notebook
            # endpoints so teardown remains reliable even after an earlier test
            # assertion aborts a scenario with surviving supersession pointers.
            await connection.execute(
                text(
                    "UPDATE waxprep.student_notebook_knowledge_claims "
                    "SET supersedes_claim_id=NULL WHERE owner_principal_id IN (:a,:b,:c)"
                ),
                {"a": owner, "b": peer, "c": other},
            )
            await connection.execute(
                text(
                    "DELETE FROM waxprep.student_notebook_knowledge_claims "
                    "WHERE owner_principal_id IN (:a,:b,:c)"
                ),
                {"a": owner, "b": peer, "c": other},
            )
            await connection.execute(
                text(
                    "DELETE FROM waxprep.student_notebook_knowledge_items "
                    "WHERE owner_principal_id IN (:a,:b,:c)"
                ),
                {"a": owner, "b": peer, "c": other},
            )
            await connection.execute(
                text(
                    "DELETE FROM waxprep.student_notebook_entries "
                    "WHERE owner_principal_id IN (:a,:b,:c)"
                ),
                {"a": owner, "b": peer, "c": other},
            )
            await connection.execute(
                text(
                    "DELETE FROM waxprep.student_notebooks WHERE owner_principal_id IN (:a,:b,:c)"
                ),
                {"a": owner, "b": peer, "c": other},
            )
            await connection.execute(
                text(
                    "DELETE FROM waxprep.relationship_assertions WHERE tenant_id=:tenant "
                    "AND owner_principal_id=:owner"
                ),
                {"tenant": tenant, "owner": owner},
            )
            await connection.execute(
                text(
                    "DELETE FROM waxprep.relationship_discoveries WHERE tenant_id=:tenant "
                    "AND owner_principal_id=:owner"
                ),
                {"tenant": tenant, "owner": owner},
            )
            await connection.execute(
                text("DELETE FROM waxprep.tenant_memberships WHERE principal_id IN (:a,:b,:c)"),
                {"a": owner, "b": peer, "c": other},
            )
            await connection.execute(
                text("DELETE FROM waxprep.principals WHERE id IN (:a,:b,:c)"),
                {"a": owner, "b": peer, "c": other},
            )
            await connection.execute(
                text("DELETE FROM waxprep.tenants WHERE id IN (:a,:b)"),
                {"a": tenant, "b": other_tenant},
            )
            exists = await connection.scalar(
                text("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=:role)"), {"role": role}
            )
            if exists:
                await connection.execute(text(f'DROP OWNED BY "{role}"'))
                await connection.execute(text(f'DROP ROLE "{role}"'))
        await admin_engine.dispose()

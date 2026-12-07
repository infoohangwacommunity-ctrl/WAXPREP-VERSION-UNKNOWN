"""Boundary tests for Stage 33B value objects and adapter error paths."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from waxprep.contracts.envelopes import MessageEnvelope, MessageKind
from waxprep.database.relationship_discovery_runs import (
    _assert_current_lease,
    _bounded_text,
    _validate_context,
    _validate_lease_token,
    _validate_run_id,
)
from waxprep.database.relationship_graph import PostgresRelationshipGraphRepository
from waxprep.relationship_discovery import (
    CrossSourceRelationshipCandidate,
    RelationshipAssertion,
    RelationshipCandidate,
    RelationshipSource,
)
from waxprep.relationship_discovery_events import (
    DiscoveryOutboxDispatcher,
    DiscoveryOutboxRepository,
    RelationshipDiscoveryJobContributor,
    SourceAvailableEvent,
    SourceDiscoveryPayload,
    insert_source_available_event,
)
from waxprep.relationship_discovery_infrastructure import (
    AdjacentLinkPage,
    AssertionAssessment,
    BoundedRelationshipGraph,
    CandidateReference,
    CandidateSet,
    ComparisonBatch,
    ConfidenceLabel,
    DiscoveryCheckpoint,
    DiscoveryInfrastructureError,
    DiscoveryRun,
    DiscoveryRunKey,
    DiscoveryRunState,
    DiscoveryWorkBudget,
    EntityMatchCandidate,
    EntityMention,
    EvidenceSpan,
    EvidenceSupport,
    GraphDirection,
    GraphPath,
    GraphTraversalRequest,
    GraphTraversalResult,
    LifecycleDependency,
    ModelExecutionProvenance,
    MultiStageCandidateGenerator,
    ResolvedSourceSnapshot,
    SourceOwnerResolverRegistry,
    SourceRevision,
    expected_calibration_error,
    precision_recall_at_threshold,
)
from waxprep.security import SecurityContext

NOW = datetime.now(UTC)
OWNER, TENANT = uuid4(), uuid4()
CTX = SecurityContext(OWNER, TENANT)
TEXT = "The cells divide by mitosis."
REV = SourceRevision(
    RelationshipSource("conversation", uuid4()),
    "rev-1",
    sha256(TEXT.encode()).hexdigest(),
    "conversation_record",
)
KEY = DiscoveryRunKey(REV, "event-1", "pipeline-1")
CAND = RelationshipCandidate("cells", "divide by", "mitosis", "cells divide", 0.6)


def test_source_and_snapshot_contract_errors() -> None:
    with pytest.raises(TypeError, match="source"):
        SourceRevision("bad", "r", "a" * 64, "text")
    with pytest.raises(TypeError, match="source_text"):
        REV.verify_text(None)
    with pytest.raises(TypeError, match="revision"):
        ResolvedSourceSnapshot("bad", TENANT, OWNER, TEXT)
    with pytest.raises(TypeError, match="UUID scope"):
        ResolvedSourceSnapshot(REV, "tenant", OWNER, TEXT)
    with pytest.raises(ValueError, match="non-empty"):
        ResolvedSourceSnapshot(REV, TENANT, OWNER, "")
    with pytest.raises(DiscoveryInfrastructureError, match="different source revision"):

        class WrongRevision:
            async def resolve(self, context, revision):
                return ResolvedSourceSnapshot(
                    replace(REV, revision_id="other"), TENANT, OWNER, TEXT
                )

        asyncio.run(
            SourceOwnerResolverRegistry({"conversation": WrongRevision()}).resolve(CTX, REV)
        )


def test_registry_and_evidence_boundaries() -> None:
    with pytest.raises(ValueError, match="non-empty"):
        SourceOwnerResolverRegistry({})
    with pytest.raises(TypeError, match="provide resolve"):
        SourceOwnerResolverRegistry({"conversation": object()})
    with pytest.raises(ValueError, match="resolvers"):
        SourceOwnerResolverRegistry([])
    with pytest.raises(DiscoveryInfrastructureError, match="not present"):
        EvidenceSpan.from_quote(REV, TEXT, "absent quote")
    with pytest.raises(DiscoveryInfrastructureError, match="start offset"):
        EvidenceSpan.from_quote(REV, TEXT, "cells divide", start_offset=True)
    with pytest.raises(DiscoveryInfrastructureError, match="exactly"):
        EvidenceSpan.from_quote(REV, TEXT, "cells divide", start_offset=1)
    with pytest.raises(ValueError, match="segment_id"):
        EvidenceSpan(REV.revision_id, REV.content_digest, "quote", 0, 5, segment_id=" ")


def test_provenance_assessment_run_and_checkpoint_validation() -> None:
    with pytest.raises(ValueError, match="prompt_digest"):
        ModelExecutionProvenance("p", "s", "v", "Z" * 64)
    with pytest.raises(TypeError, match="correlation_id"):
        ModelExecutionProvenance("p", "s", "v", "a" * 64, correlation_id="id")
    with pytest.raises(ValueError, match="output_tokens"):
        ModelExecutionProvenance("p", "s", "v", "a" * 64, output_tokens=True)
    with pytest.raises(TypeError, match="outcome"):
        AssertionAssessment("supported", "v")
    with pytest.raises(ValueError, match="score"):
        AssertionAssessment(EvidenceSupport.SUPPORTED, "v", score=1.1)
    with pytest.raises(TypeError, match="revision"):
        DiscoveryRunKey("bad", "id", "pipeline")
    with pytest.raises(TypeError, match="stage"):
        DiscoveryCheckpoint("queued")
    with pytest.raises(ValueError, match="comparison_cursor"):
        DiscoveryCheckpoint(DiscoveryRunState.PARTIAL, "x" * 100000)
    with pytest.raises(ValueError, match="completed_batches"):
        DiscoveryCheckpoint(DiscoveryRunState.PARTIAL, completed_batches=-1)


def test_run_key_candidate_and_comparison_value_boundaries() -> None:
    with pytest.raises(ValueError, match="pipeline_version"):
        DiscoveryRunKey(REV, "event", " ")
    with pytest.raises(TypeError, match="assertion_id"):
        CandidateReference("bad", "provider", "lexical", 1)
    with pytest.raises(ValueError, match="provider"):
        CandidateReference(uuid4(), " ", "lexical", 1)
    with pytest.raises(ValueError, match="rank"):
        CandidateReference(uuid4(), "p", "lexical", 0)
    with pytest.raises(ValueError, match="score"):
        CandidateReference(uuid4(), "p", "lexical", 1, float("nan"))
    with pytest.raises(ValueError, match="provenance"):
        CandidateSet(((uuid4(), ()),), True)
    ref = CandidateReference(uuid4(), "provider", "lexical", 1)
    with pytest.raises(ValueError, match="deduplicated"):
        CandidateSet(((ref.assertion_id, (ref,)), (ref.assertion_id, (ref,))), True)
    with pytest.raises(ValueError, match="partial reasons"):
        CandidateSet((), True, ("reason",))
    with pytest.raises(ValueError, match="explicit reasons"):
        CandidateSet((), False, ())
    a, b = uuid4(), uuid4()
    link = CrossSourceRelationshipCandidate(
        a, b, "related", 0.3, rationale="synthetic relationship rationale"
    )
    with pytest.raises(ValueError, match="batch_index"):
        ComparisonBatch(True, (a,), (), None, True)
    with pytest.raises(ValueError, match="unique"):
        ComparisonBatch(0, (a, a), (), None, True)
    with pytest.raises(ValueError, match="exact input batch"):
        ComparisonBatch(0, (uuid4(),), (link,), None, True)
    with pytest.raises(ValueError, match="cursor"):
        ComparisonBatch(0, (a,), (), "x" * 100000, False)
    with pytest.raises(ValueError, match="complete"):
        ComparisonBatch(0, (a,), (), "cursor", True)


def test_entity_graph_and_lifecycle_value_boundaries() -> None:
    source_id = uuid4()
    with pytest.raises(ValueError, match="non-empty text"):
        EntityMention(uuid4(), source_id, "r", " ", 0, 1)
    mention_a = EntityMention(uuid4(), source_id, "r1", "Cells", 0, 5)
    mention_b = EntityMention(uuid4(), uuid4(), "r2", "cell", 0, 4)
    with pytest.raises(ValueError, match="signals"):
        EntityMatchCandidate(mention_a.mention_id, mention_b.mention_id, "same", (), 0.5)
    with pytest.raises(ValueError, match="distinct"):
        EntityMatchCandidate(mention_a.mention_id, mention_a.mention_id, "same", ("lexical",), 0.5)
    with pytest.raises(ValueError, match="score"):
        EntityMatchCandidate(mention_a.mention_id, mention_b.mention_id, "same", ("lexical",), 2)
    with pytest.raises(ValueError, match="bounded UUID"):
        GraphTraversalRequest(("bad",), max_depth=1)
    with pytest.raises(ValueError, match="max_fanout"):
        GraphTraversalRequest((uuid4(),), max_fanout=0)
    with pytest.raises(ValueError, match="max_work"):
        GraphTraversalRequest((uuid4(),), max_work=0)
    with pytest.raises(ValueError, match="edge count"):
        GraphPath((), (), True)
    with pytest.raises(ValueError, match="at least one edge"):
        GraphPath((uuid4(),), (), False)
    with pytest.raises(TypeError, match="contains_cycle"):
        GraphPath((uuid4(), uuid4()), (None,), "no")
    with pytest.raises(TypeError, match="has_more"):
        AdjacentLinkPage((), 1)
    with pytest.raises(ValueError, match="complete traversal"):
        GraphTraversalResult((), 0, 0, True, ("partial",))
    with pytest.raises(TypeError, match="source_revision"):
        LifecycleDependency("bad", "notebook_claim", uuid4(), None, OWNER, TENANT)
    with pytest.raises(ValueError, match="dependent_kind"):
        LifecycleDependency(REV, " ", uuid4(), None, OWNER, TENANT)


def test_calibration_and_database_helper_errors() -> None:
    with pytest.raises(ValueError, match="bins"):
        expected_calibration_error((ConfidenceLabel(0.5, True),), bins=0)
    with pytest.raises(ValueError, match="threshold"):
        precision_recall_at_threshold((ConfidenceLabel(0.5, True),), threshold=1.1)
    with pytest.raises(TypeError, match="lease_token"):
        _validate_lease_token("bad")
    with pytest.raises(TypeError, match="context"):
        _validate_context(None)
    with pytest.raises(TypeError, match="run_id"):
        _validate_run_id("bad")
    with pytest.raises(ValueError, match="non-empty"):
        _bounded_text(" ", "x", 2)
    with pytest.raises(ValueError, match="characters"):
        _bounded_text("long", "x", 2)
    token = uuid4()
    with pytest.raises(DiscoveryInfrastructureError, match="lease was lost"):
        _assert_current_lease(
            {"lease_token": uuid4(), "lease_expires_at": NOW + timedelta(minutes=1)}, token
        )
    with pytest.raises(DiscoveryInfrastructureError, match="lease was lost"):
        _assert_current_lease({"lease_token": token, "lease_expires_at": None}, token)
    with pytest.raises(DiscoveryInfrastructureError, match="expired"):
        _assert_current_lease(
            {"lease_token": token, "lease_expires_at": NOW - timedelta(seconds=1)}, token
        )
    with pytest.raises(DiscoveryInfrastructureError, match="expired"):
        _assert_current_lease({"lease_token": token, "lease_expires_at": datetime.now()}, token)


@pytest.mark.asyncio
async def test_graph_repository_rejects_invalid_request_before_database_access() -> None:
    repo = PostgresRelationshipGraphRepository(object())

    async def call(**kwargs):
        return await repo.find_adjacent_links(**kwargs)

    args = dict(
        context=CTX,
        assertion_id=uuid4(),
        direction=GraphDirection.BOTH,
        relationship_types=None,
        source_systems=None,
        limit=3,
    )
    with pytest.raises(TypeError, match="context"):
        await call(**{**args, "context": None})
    with pytest.raises(TypeError, match="assertion_id"):
        await call(**{**args, "assertion_id": "id"})
    with pytest.raises(TypeError, match="direction"):
        await call(**{**args, "direction": "both"})
    with pytest.raises(ValueError, match="limit"):
        await call(**{**args, "limit": True})


def event() -> SourceAvailableEvent:
    return SourceAvailableEvent(uuid4(), CTX, REV, "event-key")


class _Rows:
    def __init__(self, rows=(), rowcount=1):
        self._rows = rows
        self.rowcount = rowcount

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _Session:
    def __init__(self, rows=(), rowcount=1):
        self.rows = rows
        self.rowcount = rowcount
        self.calls = []

    async def execute(self, statement):
        self.calls.append(statement)
        return _Rows(self.rows, self.rowcount)


class _FakeDatabase:
    def __init__(self, session):
        self.session = session
        self.contexts = []

    @asynccontextmanager
    async def authorized_transaction(self, context):
        self.contexts.append(context)
        yield self.session


def _event_row(value: SourceAvailableEvent):
    return {
        "event_id": value.event_id,
        "source_system": value.revision.source.source_system,
        "source_id": value.revision.source.source_id,
        "source_locator": value.revision.source.source_locator,
        "source_revision_id": value.revision.revision_id,
        "source_content_digest": value.revision.content_digest,
        "source_type": value.revision.source_type,
        "source_occurred_at": value.revision.occurred_at,
        "source_created_at": value.revision.source_created_at,
        "source_modified_at": value.revision.source_modified_at,
        "idempotency_key": value.idempotency_key,
    }


@pytest.mark.asyncio
async def test_outbox_insert_claim_and_owner_scoped_status_updates() -> None:
    value = event()
    session = _Session([_event_row(value)])
    await insert_source_available_event(session, value)
    assert len(session.calls) == 1
    with pytest.raises(TypeError, match="SourceAvailableEvent"):
        await insert_source_available_event(session, object())
    with pytest.raises(TypeError, match="active SQLAlchemy"):
        await insert_source_available_event(object(), value)
    repository = DiscoveryOutboxRepository(_FakeDatabase(session))
    assert await repository.claim(CTX) == (value,)
    assert session.calls[-1] is not None
    with pytest.raises(TypeError, match="SecurityContext"):
        await repository.claim(None)
    for bad in (True, 0, 101):
        with pytest.raises(ValueError, match="limit"):
            await repository.claim(CTX, limit=bad)
    for bad in (True, 0, 3601):
        with pytest.raises(ValueError, match="lease_seconds"):
            await repository.claim(CTX, lease_seconds=bad)
    assert await repository.mark_enqueued(CTX, value.event_id, "job-1")
    assert not await DiscoveryOutboxRepository(_FakeDatabase(_Session(rowcount=0))).mark_enqueued(
        CTX, value.event_id, "job-1"
    )
    assert await repository.release_for_retry(CTX, value.event_id, delay_seconds=30)
    assert not await DiscoveryOutboxRepository(
        _FakeDatabase(_Session(rowcount=0))
    ).release_for_retry(CTX, value.event_id, delay_seconds=30)
    with pytest.raises(TypeError, match="SecurityContext"):
        await repository.mark_enqueued(None, value.event_id, "job")
    with pytest.raises(TypeError, match="UUID"):
        await repository.mark_enqueued(CTX, "bad", "job")
    with pytest.raises(ValueError, match="job_id"):
        await repository.mark_enqueued(CTX, value.event_id, " ")
    with pytest.raises(ValueError, match="delay_seconds"):
        await repository.release_for_retry(CTX, value.event_id, delay_seconds=True)
    with pytest.raises(TypeError, match="authorized_transaction"):
        DiscoveryOutboxRepository(object())


def test_source_event_value_and_job_constructor_validation() -> None:
    with pytest.raises(TypeError, match="event_id"):
        SourceAvailableEvent("bad", CTX, REV, "key")
    with pytest.raises(TypeError, match="context"):
        SourceAvailableEvent(uuid4(), None, REV, "key")
    with pytest.raises(TypeError, match="revision"):
        SourceAvailableEvent(uuid4(), CTX, None, "key")
    with pytest.raises(ValueError, match="idempotency_key"):
        SourceAvailableEvent(uuid4(), CTX, REV, " ")
    with pytest.raises(TypeError, match="worker"):
        RelationshipDiscoveryJobContributor(object(), lambda payload: None)
    with pytest.raises(TypeError, match="provenance_factory"):
        RelationshipDiscoveryJobContributor(SimpleNamespace(process=lambda: None), None)
    with pytest.raises(TypeError, match="continuation_submitter"):
        RelationshipDiscoveryJobContributor(
            SimpleNamespace(process=lambda: None),
            lambda payload: None,
            continuation_submitter=object(),
        )


def _payload(value: SourceAvailableEvent) -> SourceDiscoveryPayload:
    return SourceDiscoveryPayload(
        event_id=value.event_id,
        source_system=value.revision.source.source_system,
        source_id=value.revision.source.source_id,
        source_locator=value.revision.source.source_locator,
        source_revision_id=value.revision.revision_id,
        source_content_digest=value.revision.content_digest,
        source_type=value.revision.source_type,
        occurred_at=value.revision.occurred_at,
        source_created_at=value.revision.source_created_at,
        source_modified_at=value.revision.source_modified_at,
        idempotency_key=value.idempotency_key,
        principal_id=OWNER,
        tenant_id=TENANT,
    )


def _envelope(payload):
    return MessageEnvelope[SourceDiscoveryPayload](
        message_id=uuid4(),
        message_kind=MessageKind.EVENT,
        message_type="relationship.discovery.source.available",
        contract_version="1.0.0",
        correlation_id=uuid4(),
        causation_id=payload.event_id,
        created_at=NOW,
        producer="unit-test",
        payload=payload,
    )


@pytest.mark.asyncio
async def test_job_contributor_success_deferred_and_continuation_paths() -> None:
    value = event()

    class Worker:
        def __init__(self, complete):
            self.complete = complete
            self.calls = []

        async def process(self, context, key, provenance, *, budget):
            self.calls.append((context, key, provenance, budget))
            return SimpleNamespace(run=SimpleNamespace(complete=self.complete))

    class Submitter:
        def __init__(self):
            self.envelopes = []

        async def submit(self, envelope):
            self.envelopes.append(envelope)
            return "queued"

    execution = ModelExecutionProvenance("33b", "1", "prompt", "a" * 64)
    worker = Worker(True)
    contributor = RelationshipDiscoveryJobContributor(worker, lambda payload: execution)

    class Registry:
        handler = None

        def register(self, handler):
            self.handler = handler

    registry = Registry()
    contributor.register_jobs(registry)
    assert registry.handler.task_name == contributor.task_name
    result = await contributor._handle(_envelope(_payload(value)))
    assert result.model_dump()["status"] == "success"
    assert worker.calls[0][0] == CTX
    submitter = Submitter()
    deferred_worker = Worker(False)
    deferred = RelationshipDiscoveryJobContributor(
        deferred_worker, lambda payload: execution, continuation_submitter=submitter
    )
    queued = await deferred._handle(_envelope(_payload(value)))
    assert queued.model_dump()["status"] == "success"
    assert submitter.envelopes[0].payload == _payload(value)
    from waxprep.relationship_discovery_events import ContinuationUnavailableError

    with pytest.raises(ContinuationUnavailableError, match="no continuation submitter"):
        await RelationshipDiscoveryJobContributor(Worker(False), lambda payload: execution)._handle(
            _envelope(_payload(value))
        )


@pytest.mark.asyncio
async def test_outbox_dispatcher_retries_failed_submit_and_marks_success() -> None:
    value = event()

    class Repo:
        def __init__(self):
            self.released = []
            self.marked = []

        async def claim(self, context, *, limit):
            return (value,)

        async def release_for_retry(self, context, event_id, *, delay_seconds):
            self.released.append((event_id, delay_seconds))
            return True

        async def mark_enqueued(self, context, event_id, job_id):
            self.marked.append((event_id, job_id))
            return True

    class Background:
        def __init__(self, fail):
            self.fail = fail
            self.envelopes = []

        async def submit(self, envelope):
            self.envelopes.append(envelope)
            if self.fail:
                raise RuntimeError("broker down")
            return "job-1"

    repo = Repo()
    failed = Background(True)
    assert await DiscoveryOutboxDispatcher(repo, failed).dispatch(CTX) == 0
    assert repo.released == [(value.event_id, 30)]
    repo2 = Repo()
    success = Background(False)
    assert await DiscoveryOutboxDispatcher(repo2, success).dispatch(CTX) == 1
    assert repo2.marked == [(value.event_id, "job-1")]
    assert success.envelopes[0].payload.source_content_digest == REV.content_digest


@pytest.mark.asyncio
async def test_graph_postgres_adapter_maps_scoped_rows_and_filters() -> None:
    from contextlib import asynccontextmanager

    from waxprep.database.relationship_graph import PostgresRelationshipGraphRepository
    from waxprep.relationship_discovery_infrastructure import GraphDirection

    left_id, right_id = uuid4(), uuid4()

    def row():
        return {
            "id": uuid4(),
            "left_assertion_id": left_id,
            "right_assertion_id": right_id,
            "tenant_id": TENANT,
            "owner_principal_id": OWNER,
            "relationship": "extends",
            "relationship_kind": "development",
            "direction": "directed",
            "rationale": "synthetic rationale",
            "verification_outcome": "unassessed",
            "model_confidence": 0.7,
            "discovered_at": NOW,
            "left_discovery_id": uuid4(),
            "left_subject": "cells",
            "left_predicate": "divide",
            "left_object": "mitosis",
            "left_evidence": "cells divide",
            "left_confidence": 0.8,
            "left_temporal_context": None,
            "left_discovered_at": NOW,
            "left_source_system": "conversation",
            "left_source_id": uuid4(),
            "left_source_locator": "record:a",
            "right_discovery_id": uuid4(),
            "right_subject": "mitosis",
            "right_predicate": "supports",
            "right_object": "division",
            "right_evidence": "mitosis supports",
            "right_confidence": 0.6,
            "right_temporal_context": "later",
            "right_discovered_at": NOW,
            "right_source_system": "notebook",
            "right_source_id": uuid4(),
            "right_source_locator": None,
        }

    class Result:
        def __init__(self, rows):
            self._rows = rows

        def mappings(self):
            return self

        def all(self):
            return self._rows

    class Session:
        async def execute(self, statement):
            self.statement = statement
            return Result([row(), row()])

    class Db:
        def __init__(self):
            self.session = Session()

        @asynccontextmanager
        async def authorized_transaction(self, context):
            yield self.session

    db = Db()
    repo = PostgresRelationshipGraphRepository(db)
    page = await repo.find_adjacent_links(
        CTX,
        left_id,
        GraphDirection.OUTGOING,
        relationship_types=("development",),
        source_systems=("conversation",),
        limit=1,
    )
    assert page.has_more and len(page.links) == 1
    assert page.links[0].left.assertion_id == left_id
    assert page.links[0].right.source.source_system == "notebook"
    for direction in (GraphDirection.INCOMING, GraphDirection.BOTH):
        result = await repo.find_adjacent_links(
            CTX, right_id, direction, relationship_types=None, source_systems=None, limit=5
        )
        assert len(result.links) == 2 and not result.has_more


def test_relationship_value_object_error_branches() -> None:
    with pytest.raises(ValueError, match="model_confidence"):
        RelationshipCandidate("s", "p", "o", "evidence text", True)
    with pytest.raises(ValueError, match="evidence_start_offset"):
        RelationshipCandidate("s", "p", "o", "evidence text", 0.5, evidence_start_offset=True)
    good = RelationshipCandidate("s", "p", "o", "evidence text", 0.5)
    kwargs = dict(
        assertion_id=uuid4(),
        discovery_id=uuid4(),
        tenant_id=TENANT,
        owner_principal_id=OWNER,
        source=RelationshipSource("conversation", uuid4()),
        candidate=good,
        discovered_at=NOW,
    )
    with pytest.raises(ValueError, match="source_content_digest"):
        RelationshipAssertion(**kwargs, source_content_digest="invalid")
    with pytest.raises(ValueError, match="both be present"):
        RelationshipAssertion(**kwargs, evidence_start=0)
    with pytest.raises(ValueError, match="exact evidence span"):
        RelationshipAssertion(**kwargs, evidence_start=0, evidence_end=3)
    with pytest.raises(ValueError, match="verification_outcome"):
        RelationshipAssertion(**kwargs, verification_outcome="maybe")
    assert (
        RelationshipAssertion(**kwargs, verification_method="reviewed_method").verification_method
        == "reviewed_method"
    )
    with pytest.raises(ValueError, match="verification_score"):
        RelationshipAssertion(**kwargs, verification_score=2)
    with pytest.raises(ValueError, match="valid_from"):
        RelationshipAssertion(**kwargs, valid_from=datetime(2026, 1, 1))
    with pytest.raises(ValueError, match="valid_to"):
        RelationshipAssertion(**kwargs, valid_from=NOW, valid_to=NOW - timedelta(days=1))
    with pytest.raises(ValueError, match="temporal_origin"):
        RelationshipAssertion(**kwargs, temporal_origin="guess")


def test_remaining_run_and_batch_value_object_branches() -> None:
    from waxprep.relationship_discovery_infrastructure import DiscoveryRun

    base = dict(
        run_id=uuid4(),
        key=KEY,
        tenant_id=TENANT,
        owner_principal_id=OWNER,
        status=DiscoveryRunState.QUEUED,
        checkpoint=DiscoveryCheckpoint(DiscoveryRunState.QUEUED),
        created_at=NOW,
        updated_at=NOW,
    )
    for kwargs, error in [
        ({"run_id": "bad"}, "run_id"),
        ({"key": None}, "key"),
        ({"tenant_id": "bad"}, "tenant_id"),
        ({"status": "queued"}, "status"),
        ({"checkpoint": None}, "checkpoint"),
        ({"lease_token": "bad"}, "lease_token"),
    ]:
        with pytest.raises(TypeError, match=error):
            DiscoveryRun(**(base | kwargs))
    with pytest.raises(ValueError, match="requires a non-sensitive"):
        DiscoveryRun(**(base | {"status": DiscoveryRunState.FAILED}))
    with pytest.raises(TypeError, match="tuple of UUIDs"):
        DiscoveryRun(**(base | {"staged_assertion_ids": [uuid4()]}))
    repeated = uuid4()
    with pytest.raises(ValueError, match="unique"):
        DiscoveryRun(**(base | {"staged_assertion_ids": (repeated, repeated)}))
    with pytest.raises(TypeError, match="candidates must be a tuple"):
        CandidateSet([], True)
    a, b = uuid4(), uuid4()
    valid = CrossSourceRelationshipCandidate(
        a, b, "related", 0.5, rationale="a sufficiently clear rationale"
    )
    with pytest.raises(TypeError, match="input_assertion_ids"):
        ComparisonBatch(0, ("bad",), (), None, True)
    with pytest.raises(ValueError, match="work bound"):
        ComparisonBatch(0, tuple(uuid4() for _ in range(2000)), (), None, True)
    with pytest.raises(TypeError, match="links must"):
        ComparisonBatch(0, (a, b), [valid], None, True)
    links = tuple(
        CrossSourceRelationshipCandidate(
            a, b, f"r{i}", 0.5, rationale="a sufficiently clear rationale"
        )
        for i in range(501)
    )
    with pytest.raises(ValueError, match="link batch bound"):
        ComparisonBatch(0, (a, b), links, None, True)
    with pytest.raises(ValueError, match="input_cursor"):
        ComparisonBatch(0, (a,), (), None, True, input_cursor="x" * 100000)
    with pytest.raises(TypeError, match="complete"):
        ComparisonBatch(0, (a,), (), None, "yes")
    with pytest.raises(ValueError, match="continuation cursor"):
        ComparisonBatch(0, (a,), (), "next", True)
    with pytest.raises(ValueError, match="advance its cursor"):
        ComparisonBatch(0, (a,), (), "same", False, "same")


def test_remaining_graph_entity_lifecycle_and_calibration_branches() -> None:
    with pytest.raises(TypeError, match="UUIDs"):
        EntityMention("bad", uuid4(), "r", "cells", 0, 5)
    with pytest.raises(ValueError, match="half-open span"):
        EntityMention(uuid4(), uuid4(), "r", "cells", 0, 0)
    with pytest.raises(TypeError, match="mention IDs"):
        EntityMatchCandidate("bad", uuid4(), "match", ("lexical",))
    with pytest.raises(TypeError, match="GraphDirection"):
        GraphTraversalRequest((uuid4(),), direction="both")
    with pytest.raises(ValueError, match="relationship_types"):
        GraphTraversalRequest((uuid4(),), relationship_types=())
    with pytest.raises(TypeError, match="tuple of scoped link"):
        AdjacentLinkPage((None,), False)
    with pytest.raises(ValueError, match="explicit reason"):
        GraphTraversalResult((), 0, 0, False, ())
    with pytest.raises(TypeError, match="repository must provide"):
        BoundedRelationshipGraph(object())

    class EmptyGraphRepository:
        async def find_adjacent_links(self, *args, **kwargs):
            return AdjacentLinkPage((), False)

    graph = BoundedRelationshipGraph(EmptyGraphRepository())
    with pytest.raises(TypeError, match="context"):
        asyncio.run(graph.traverse(None, GraphTraversalRequest((uuid4(),))))
    with pytest.raises(TypeError, match="request"):
        asyncio.run(graph.traverse(CTX, None))
    with pytest.raises(TypeError, match="dependent_id"):
        LifecycleDependency(REV, "kind", "bad", None, OWNER, TENANT)
    with pytest.raises(TypeError, match="derivation_run_id"):
        LifecycleDependency(REV, "kind", uuid4(), "bad", OWNER, TENANT)
    with pytest.raises(ValueError, match="score"):
        ConfidenceLabel(float("nan"), True)
    with pytest.raises(TypeError, match="is_correct"):
        ConfidenceLabel(0.5, 1)
    with pytest.raises(ValueError, match="bins"):
        expected_calibration_error((ConfidenceLabel(0.5, True),), bins=True)
    with pytest.raises(ValueError, match="threshold"):
        precision_recall_at_threshold((), threshold=float("inf"))


def test_cursor_codec_and_text_validation() -> None:
    from waxprep.relationship_discovery_infrastructure import (
        _decode_assertion_cursor,
        _encode_assertion_cursor,
        utc_now,
    )

    assert _encode_assertion_cursor(2).endswith(":2")
    with pytest.raises(ValueError, match="offset"):
        _encode_assertion_cursor(True)
    for bad in ("wrong", "stage33b-assertion-offset:x", "stage33b-assertion-offset:" + "1" * 7):
        with pytest.raises(DiscoveryInfrastructureError):
            _decode_assertion_cursor(bad)
    assert _decode_assertion_cursor(None) == 0
    assert utc_now().tzinfo is not None
    from waxprep.relationship_discovery_infrastructure import _text

    with pytest.raises(ValueError, match="non-empty"):
        _text(" ", "field", 10)
    with pytest.raises(ValueError, match="characters"):
        _text("toolong", "field", 2)


@pytest.mark.asyncio
async def test_processor_constructor_invoke_and_cursor_error_contracts() -> None:
    from waxprep.contracts.models.model_interaction import ModelCompletion
    from waxprep.contracts.models.text_generation import ModelTextGenerationResponse
    from waxprep.relationship_discovery_infrastructure import ModelBackedDiscoveryProcessor

    class EmptyProvider:
        provider_name = "stage37"

        async def find_candidates(self, context, assertion, *, limit):
            return ()

    class EmptyResolver:
        async def resolve_assertions(self, context, assertion_ids):
            return ()

    generator = MultiStageCandidateGenerator((EmptyProvider(),), EmptyResolver())
    with pytest.raises(TypeError, match="selected adapter"):
        ModelBackedDiscoveryProcessor(object(), generator)

    class Adapter:
        async def generate_text(self, request):
            return ModelTextGenerationResponse(
                text='{"assertions":[]}', completion=ModelCompletion.COMPLETED
            )

    with pytest.raises(ValueError, match="comparison_candidates_per_assertion"):
        ModelBackedDiscoveryProcessor(
            Adapter(), generator, comparison_candidates_per_assertion=True
        )
    with pytest.raises(ValueError, match="max_model_input_characters"):
        ModelBackedDiscoveryProcessor(Adapter(), generator, max_model_input_characters=10)
    processor = ModelBackedDiscoveryProcessor(Adapter(), generator)
    with pytest.raises(TypeError, match="snapshot"):
        await processor.extract(None, ModelExecutionProvenance("p", "s", "v", "a" * 64))
    snapshot = ResolvedSourceSnapshot(REV, TENANT, OWNER, TEXT)
    with pytest.raises(TypeError, match="provenance"):
        await processor.extract(snapshot, None)
    with pytest.raises(DiscoveryInfrastructureError, match="character bound"):
        await ModelBackedDiscoveryProcessor(
            Adapter(), generator, max_model_input_characters=1000
        )._invoke("x" * 1001, "x")

    class WrongAdapter:
        async def generate_text(self, request):
            return object()

    with pytest.raises(TypeError, match="ModelTextGenerationResponse"):
        await ModelBackedDiscoveryProcessor(WrongAdapter(), generator)._invoke("x", "y")

    class IncompleteAdapter:
        async def generate_text(self, request):
            return ModelTextGenerationResponse(
                text="partial", completion=ModelCompletion.INCOMPLETE
            )

    with pytest.raises(DiscoveryInfrastructureError, match="incomplete output"):
        await ModelBackedDiscoveryProcessor(IncompleteAdapter(), generator)._invoke("x", "y")
    from waxprep.relationship_discovery_infrastructure import DiscoveryRun

    run = DiscoveryRun(
        uuid4(),
        KEY,
        TENANT,
        OWNER,
        DiscoveryRunState.COMPARING,
        DiscoveryCheckpoint(DiscoveryRunState.COMPARING),
        NOW,
        NOW,
        staged_assertion_ids=(uuid4(),),
    )
    with pytest.raises(TypeError, match="SecurityContext"):
        await processor.compare_page(None, run, (CAND,), cursor=None, batch_index=0, max_links=1)
    with pytest.raises(TypeError, match="DiscoveryRun"):
        await processor.compare_page(CTX, None, (CAND,), cursor=None, batch_index=0, max_links=1)
    with pytest.raises(ValueError, match="align"):
        await processor.compare_page(CTX, run, (), cursor=None, batch_index=0, max_links=1)


def test_postgres_run_repository_pre_database_validation_and_wire_helpers() -> None:
    from waxprep.database.relationship_discovery_runs import (
        PostgresDiscoveryRunRepository,
        _assessment_json,
        _candidate_from_json,
        _candidate_json,
        _checkpoint_json,
        _evidence_json,
        _provenance_json,
    )

    repo = PostgresDiscoveryRunRepository(object())
    token = uuid4()
    invalid_token = object()
    run_id = uuid4()
    provenance = ModelExecutionProvenance("pipeline", "schema", "prompt", "a" * 64)
    span = EvidenceSpan(REV.revision_id, REV.content_digest, "cells", 0, 5)
    assessment = AssertionAssessment(EvidenceSupport.SUPPORTED, "test")
    assert _candidate_from_json(_candidate_json(CAND)) == CAND
    assert _checkpoint_json(DiscoveryCheckpoint(DiscoveryRunState.QUEUED))["stage"] == "queued"
    assert _evidence_json(span)["quote"] == "cells"
    assert _assessment_json(assessment)["outcome"] == "supported"
    assert _provenance_json(provenance)["pipeline_version"] == "pipeline"

    async def validations():
        with pytest.raises(TypeError, match="DiscoveryRunKey"):
            await repo.create_or_get_run(CTX, None)
        for bad in (True, 0, 3601):
            with pytest.raises(ValueError, match="lease_seconds"):
                await repo.claim_run(CTX, run_id, lease_seconds=bad)
        with pytest.raises(TypeError, match="lease_token"):
            await repo.renew_run_lease(CTX, run_id, lease_token=invalid_token, lease_seconds=20)
        with pytest.raises(ValueError, match="lease_seconds"):
            await repo.renew_run_lease(CTX, run_id, lease_token=token, lease_seconds=0)
        for candidates, evidence, assessments in [
            ([], (), ()),
            ((), [], ()),
            ((), (), []),
            (("bad",), (), ()),
        ]:
            with pytest.raises(TypeError, match="candidate, evidence"):
                await repo.save_extraction(
                    CTX, run_id, candidates, evidence, assessments, provenance, lease_token=token
                )
        with pytest.raises(TypeError, match="EvidenceSpan"):
            await repo.save_extraction(
                CTX, run_id, (CAND,), ("bad",), (assessment,), provenance, lease_token=token
            )
        with pytest.raises(TypeError, match="AssertionAssessment"):
            await repo.save_extraction(
                CTX, run_id, (CAND,), (span,), ("bad",), provenance, lease_token=token
            )
        with pytest.raises(TypeError, match="ComparisonBatch"):
            await repo.save_comparison_batch(CTX, run_id, None, lease_token=token)
        with pytest.raises(ValueError, match="reason"):
            await repo.mark_run_partial(CTX, run_id, reason=" ", lease_token=token)
        with pytest.raises(TypeError, match="lease_token"):
            await repo.publish_run(CTX, run_id, lease_token=invalid_token)
        with pytest.raises(TypeError, match="lease_token"):
            await repo.fail_run(CTX, run_id, error_code="error", lease_token=invalid_token)
        with pytest.raises(TypeError, match="lease_token"):
            await repo.cancel_run(CTX, run_id, lease_token=invalid_token)

    asyncio.run(validations())


class _DbResult:
    def __init__(self, row=None, rows=None, rowcount=1):
        self.row = row
        self.rows = [] if rows is None else rows
        self.rowcount = rowcount

    def mappings(self):
        return self

    def first(self):
        return self.row

    def one(self):
        if self.row is None:
            raise AssertionError("expected one fake row")
        return self.row

    def one_or_none(self):
        return self.row

    def all(self):
        return self.rows


class _DbSession:
    def __init__(self, *results):
        self.results = list(results)
        self.statements = []

    async def execute(self, statement):
        self.statements.append(statement)
        return self.results.pop(0) if self.results else _DbResult()


def _run_row(key, status=DiscoveryRunState.QUEUED, *, checkpoint=None, staged=None, token=None):
    return {
        "id": uuid4(),
        "tenant_id": TENANT,
        "owner_principal_id": OWNER,
        "source_system": key.revision.source.source_system,
        "source_id": key.revision.source.source_id,
        "source_locator": key.revision.source.source_locator,
        "source_revision_id": key.revision.revision_id,
        "source_content_digest": key.revision.content_digest,
        "source_type": key.revision.source_type,
        "source_occurred_at": key.revision.occurred_at,
        "source_created_at": key.revision.source_created_at,
        "source_modified_at": key.revision.source_modified_at,
        "idempotency_key": key.idempotency_key,
        "pipeline_version": key.pipeline_version,
        "status": status.value,
        "checkpoint": {
            "stage": (checkpoint or DiscoveryCheckpoint(status)).stage.value,
            "comparison_cursor": (checkpoint or DiscoveryCheckpoint(status)).comparison_cursor,
            "completed_batches": (checkpoint or DiscoveryCheckpoint(status)).completed_batches,
            "compared_candidates": (checkpoint or DiscoveryCheckpoint(status)).compared_candidates,
            "generated_links": (checkpoint or DiscoveryCheckpoint(status)).generated_links,
        },
        "staged_candidates": staged or [],
        "provenance": None,
        "comparison_pages": 0,
        "compared_candidates": 0,
        "staged_links": 0,
        # This fake models a currently valid lease, not lease duration. Tests of
        # expiry and token loss are explicit in test_calibration_and_database_helper_errors.
        "lease_expires_at": datetime.max.replace(tzinfo=UTC),
        "lease_token": token or uuid4(),
        "error_code": None,
        "created_at": NOW,
        "updated_at": NOW,
        "published_at": None,
    }


def test_fake_run_row_lease_does_not_expire_with_module_import_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Simulate collection long before this test runs, without sleeping.
    monkeypatch.setitem(globals(), "NOW", datetime.now(UTC) - timedelta(days=1))
    row = _run_row(KEY)
    _assert_current_lease(row, row["lease_token"])


@pytest.mark.asyncio
async def test_postgres_run_repository_create_claim_and_lease_updates() -> None:
    from waxprep.database.relationship_discovery_runs import PostgresDiscoveryRunRepository

    key = KEY
    mismatched = replace(REV, revision_id="other")

    class DB:
        def __init__(self, session):
            self.session = session

        @asynccontextmanager
        async def authorized_transaction(self, context):
            yield self.session

    bad_key = DiscoveryRunKey(mismatched, key.idempotency_key, key.pipeline_version)
    with pytest.raises(DiscoveryInfrastructureError, match="already used"):
        await PostgresDiscoveryRunRepository(
            DB(_DbSession(_DbResult(), _DbResult(_run_row(bad_key))))
        ).create_or_get_run(CTX, key)
    claimed_row = _run_row(key, DiscoveryRunState.EXTRACTING)
    claimed = await PostgresDiscoveryRunRepository(
        DB(_DbSession(_DbResult(claimed_row)))
    ).claim_run(CTX, claimed_row["id"], lease_seconds=30)
    assert claimed is not None and claimed.status is DiscoveryRunState.EXTRACTING
    assert await PostgresDiscoveryRunRepository(
        DB(_DbSession(_DbResult(rowcount=1)))
    ).renew_run_lease(CTX, uuid4(), lease_token=uuid4(), lease_seconds=30)
    assert not await PostgresDiscoveryRunRepository(
        DB(_DbSession(_DbResult(rowcount=0)))
    ).renew_run_lease(CTX, uuid4(), lease_token=uuid4(), lease_seconds=30)
    assert await PostgresDiscoveryRunRepository(
        DB(_DbSession(_DbResult(rowcount=1)))
    ).release_run_lease(CTX, uuid4(), lease_token=uuid4())
    assert not await PostgresDiscoveryRunRepository(
        DB(_DbSession(_DbResult(rowcount=0)))
    ).release_run_lease(CTX, uuid4(), lease_token=uuid4())
    lease = uuid4()
    row = _run_row(KEY, DiscoveryRunState.COMPARING, token=lease)
    staged = {
        "assertion_id": str(uuid4()),
        "candidate": {
            "subject": "cells",
            "predicate": "divide",
            "object": "mitosis",
            "evidence": "cells divide",
            "model_confidence": 0.5,
        },
        "evidence": {},
        "assessment": {},
    }
    row["staged_candidates"] = [staged]
    session = _DbSession(_DbResult(row), _DbResult(row))
    saved = await PostgresDiscoveryRunRepository(DB(session)).save_extraction(
        CTX,
        row["id"],
        (CAND,),
        (EvidenceSpan(REV.revision_id, REV.content_digest, "cells divide", 0, 12),),
        (AssertionAssessment(EvidenceSupport.UNASSESSED, "test"),),
        ModelExecutionProvenance("p", "s", "v", "a" * 64),
        lease_token=lease,
    )
    assert saved.staged_assertion_ids == (UUID(staged["assertion_id"]),)
    # Durable staged output is idempotently returned instead of receiving new IDs.
    session = _DbSession(_DbResult(row))
    same = await PostgresDiscoveryRunRepository(DB(session)).save_extraction(
        CTX,
        row["id"],
        (CAND,),
        (EvidenceSpan(REV.revision_id, REV.content_digest, "cells divide", 0, 12),),
        (AssertionAssessment(EvidenceSupport.UNASSESSED, "test"),),
        ModelExecutionProvenance("p", "s", "v", "a" * 64),
        lease_token=lease,
    )
    assert same.staged_assertion_ids == (UUID(staged["assertion_id"]),)
    batch = ComparisonBatch(0, (UUID(staged["assertion_id"]),), (), None, True)
    updated = _run_row(
        KEY,
        DiscoveryRunState.READY_TO_PUBLISH,
        checkpoint=DiscoveryCheckpoint(DiscoveryRunState.READY_TO_PUBLISH, completed_batches=1),
        staged=[staged],
        token=lease,
    )
    session = _DbSession(_DbResult(row), _DbResult(), _DbResult(updated))
    saved_batch = await PostgresDiscoveryRunRepository(DB(session)).save_comparison_batch(
        CTX, row["id"], batch, lease_token=lease
    )
    assert saved_batch.status is DiscoveryRunState.READY_TO_PUBLISH


@pytest.mark.asyncio
async def test_postgres_run_repository_checkpoint_and_publication_guards() -> None:
    from waxprep.database.relationship_discovery_runs import PostgresDiscoveryRunRepository

    class DB:
        def __init__(self, session):
            self.session = session

        @asynccontextmanager
        async def authorized_transaction(self, context):
            yield self.session

    key = KEY
    repo = PostgresDiscoveryRunRepository(DB(_DbSession()))
    rid = uuid4()
    token = uuid4()
    with pytest.raises(DiscoveryInfrastructureError, match="unavailable"):
        await repo.load_staged_candidates(CTX, rid)
    with pytest.raises(DiscoveryInfrastructureError, match="unavailable"):
        await repo._locked_row(_DbSession(_DbResult()), CTX, rid)
    queued = _run_row(key, DiscoveryRunState.QUEUED, token=token)
    partial = DiscoveryCheckpoint(DiscoveryRunState.PARTIAL, "cursor", 2, 3, 1)
    updated = _run_row(key, DiscoveryRunState.PARTIAL, checkpoint=partial, token=None)
    result = await PostgresDiscoveryRunRepository(
        DB(_DbSession(_DbResult(queued), _DbResult(updated)))
    ).mark_run_partial(CTX, queued["id"], reason="budget", lease_token=token)
    assert result.status is DiscoveryRunState.PARTIAL
    ready = _run_row(
        key,
        DiscoveryRunState.READY_TO_PUBLISH,
        checkpoint=DiscoveryCheckpoint(DiscoveryRunState.READY_TO_PUBLISH),
        token=token,
    )
    published = _run_row(
        key,
        DiscoveryRunState.PUBLISHED,
        checkpoint=DiscoveryCheckpoint(DiscoveryRunState.PUBLISHED),
        token=None,
    )
    published["published_at"] = NOW
    # Complete empty run publishes atomically and sets terminal lease fields.
    outcome = await PostgresDiscoveryRunRepository(
        DB(_DbSession(_DbResult(ready), _DbResult(rows=[]), _DbResult(), _DbResult(published)))
    ).publish_run(CTX, ready["id"], lease_token=token)
    assert outcome.complete
    not_ready = _run_row(
        key,
        DiscoveryRunState.COMPARING,
        checkpoint=DiscoveryCheckpoint(DiscoveryRunState.COMPARING),
        token=token,
    )
    with pytest.raises(DiscoveryInfrastructureError, match="only a complete run"):
        await PostgresDiscoveryRunRepository(DB(_DbSession(_DbResult(not_ready)))).publish_run(
            CTX, not_ready["id"], lease_token=token
        )
    staged = [{"assertion_id": str(uuid4()), "candidate": {}, "evidence": {}, "assessment": {}}]
    incomplete = _run_row(
        key,
        DiscoveryRunState.READY_TO_PUBLISH,
        checkpoint=DiscoveryCheckpoint(DiscoveryRunState.READY_TO_PUBLISH),
        staged=staged,
        token=token,
    )
    with pytest.raises(DiscoveryInfrastructureError, match="incomplete"):
        await PostgresDiscoveryRunRepository(
            DB(_DbSession(_DbResult(incomplete), _DbResult(rows=[])))
        ).publish_run(CTX, incomplete["id"], lease_token=token)
    empty_batches = _run_row(
        key,
        DiscoveryRunState.READY_TO_PUBLISH,
        checkpoint=DiscoveryCheckpoint(DiscoveryRunState.READY_TO_PUBLISH),
        token=token,
    )
    with pytest.raises(DiscoveryInfrastructureError, match="empty extraction"):
        await PostgresDiscoveryRunRepository(
            DB(_DbSession(_DbResult(empty_batches), _DbResult(rows=[{"batch_index": 0}])))
        ).publish_run(CTX, empty_batches["id"], lease_token=token)


@pytest.mark.asyncio
async def test_durable_worker_remaining_state_and_budget_branches() -> None:
    from tests.unit.test_relationship_discovery_infrastructure import (
        _FakeOwner,
        _FakeProcessor,
        _FakeRunRepository,
        _FakeTaskSupervisor,
        make_revision,
        provenance,
        replace_run,
        source_text,
    )
    from waxprep.relationship_discovery_infrastructure import DurableDiscoveryWorker

    revision = make_revision()
    snapshot = ResolvedSourceSnapshot(revision, TENANT, OWNER, source_text())
    key = DiscoveryRunKey(revision, "all-worker-branches", "33b-v2")
    execution = provenance()
    supervisor = _FakeTaskSupervisor()

    class Echo(_FakeProcessor):
        def __init__(self, candidates=(CAND,)):
            super().__init__()
            self.output = candidates

        async def extract(self, snapshot, model_provenance):
            return self.output

    class BadScope(_FakeRunRepository):
        async def create_or_get_run(self, context, key):
            return replace_run(await super().create_or_get_run(context, key), tenant_id=uuid4())

    with pytest.raises(DiscoveryInfrastructureError, match="mismatched scope"):
        await DurableDiscoveryWorker(
            BadScope(), _FakeOwner(snapshot), Echo(), task_supervisor=supervisor
        ).process(CTX, key, execution)
    done = _FakeRunRepository()
    r = await done.create_or_get_run(CTX, key)
    done.run = replace_run(
        r,
        status=DiscoveryRunState.PUBLISHED,
        checkpoint=DiscoveryCheckpoint(DiscoveryRunState.PUBLISHED),
        published_at=NOW,
    )
    assert (
        await DurableDiscoveryWorker(
            done, _FakeOwner(snapshot), Echo(), task_supervisor=supervisor
        ).process(CTX, key, execution)
    ).run.complete
    busy = _FakeRunRepository()
    r = await busy.create_or_get_run(CTX, key)
    busy.run = replace_run(r, lease_token=uuid4())
    assert (
        await DurableDiscoveryWorker(
            busy, _FakeOwner(snapshot), Echo(), task_supervisor=supervisor
        ).process(CTX, key, execution)
    ).work_budget_reached

    class NoFence(_FakeRunRepository):
        async def claim_run(self, context, run_id, *, lease_seconds):
            return replace_run(self.run, status=DiscoveryRunState.EXTRACTING, lease_token=None)

    with pytest.raises(DiscoveryInfrastructureError, match="no fencing token"):
        await DurableDiscoveryWorker(
            NoFence(), _FakeOwner(snapshot), Echo(), task_supervisor=supervisor
        ).process(CTX, key, execution)
    ready = _FakeRunRepository()
    r = await ready.create_or_get_run(CTX, key)
    ready.run = replace_run(
        r,
        status=DiscoveryRunState.READY_TO_PUBLISH,
        checkpoint=DiscoveryCheckpoint(DiscoveryRunState.READY_TO_PUBLISH),
    )
    assert (
        await DurableDiscoveryWorker(
            ready, _FakeOwner(snapshot), Echo(), task_supervisor=supervisor
        ).process(CTX, key, execution)
    ).run.complete

    class Missing:
        async def resolve(self, context, revision):
            return None

    assert (
        await DurableDiscoveryWorker(
            _FakeRunRepository(), Missing(), Echo(), task_supervisor=supervisor
        ).process(CTX, key, execution)
    ).run.status is DiscoveryRunState.FAILED
    different = replace(revision, revision_id="another")
    wrong = ResolvedSourceSnapshot(different, TENANT, OWNER, source_text())

    class WrongOwner:
        async def resolve(self, context, requested):
            return wrong

    with pytest.raises(DiscoveryInfrastructureError, match="different revision"):
        await DurableDiscoveryWorker(
            _FakeRunRepository(), WrongOwner(), Echo(), task_supervisor=supervisor
        ).process(CTX, key, execution)

    class InvalidAssessment:
        async def assess(self, *args):
            return object()

    with pytest.raises(DiscoveryInfrastructureError, match="invalid assessment"):
        await DurableDiscoveryWorker(
            _FakeRunRepository(),
            _FakeOwner(snapshot),
            Echo(),
            task_supervisor=supervisor,
            verifier=InvalidAssessment(),
        ).process(CTX, key, execution)

    class InvalidCandidate(Echo):
        async def extract(self, snapshot, model_provenance):
            return (object(),)

    with pytest.raises(DiscoveryInfrastructureError, match="invalid candidate"):
        await DurableDiscoveryWorker(
            _FakeRunRepository(),
            _FakeOwner(snapshot),
            InvalidCandidate(),
            task_supervisor=supervisor,
        ).process(CTX, key, execution)

    class InvalidEmptyRepo(_FakeRunRepository):
        async def save_extraction(
            self,
            context,
            run_id,
            candidates,
            evidence_spans,
            assessments,
            provenance,
            *,
            lease_token,
        ):
            self.run = replace_run(
                self.run,
                status=DiscoveryRunState.COMPARING,
                checkpoint=DiscoveryCheckpoint(DiscoveryRunState.COMPARING),
                staged_assertion_ids=(),
            )
            return self.run

    with pytest.raises(DiscoveryInfrastructureError, match="empty extraction"):
        await DurableDiscoveryWorker(
            InvalidEmptyRepo(), _FakeOwner(snapshot), Echo(()), task_supervisor=supervisor
        ).process(CTX, key, execution)
    # Per-run budgets can stop before a comparison request or preserve their cursor.
    too_many = _FakeRunRepository()
    candidate = RelationshipCandidate("cells", "divide", "mitosis", "cells divide", 0.5)
    result = await DurableDiscoveryWorker(
        too_many, _FakeOwner(snapshot), Echo((candidate, candidate)), task_supervisor=supervisor
    ).process(CTX, key, execution, budget=DiscoveryWorkBudget(max_candidates=1))
    assert result.run.status is DiscoveryRunState.PARTIAL

    def checkpoint_repo(compared=0, generated=0, batches=0):
        repo = _FakeRunRepository()
        r = DiscoveryRun(
            uuid4(),
            key,
            TENANT,
            OWNER,
            DiscoveryRunState.COMPARING,
            DiscoveryCheckpoint(
                DiscoveryRunState.COMPARING, "cursor", batches, compared, generated
            ),
            NOW,
            NOW,
            staged_assertion_ids=(uuid4(),),
        )
        repo.run = r
        repo.candidates = (candidate,)
        return repo

    for cp, budget in [
        (checkpoint_repo(batches=1), DiscoveryWorkBudget(max_total_pages=1)),
        (checkpoint_repo(compared=1), DiscoveryWorkBudget(max_candidates=1)),
        (checkpoint_repo(generated=1), DiscoveryWorkBudget(max_links=1)),
    ]:
        result = await DurableDiscoveryWorker(
            cp, _FakeOwner(snapshot), Echo(), task_supervisor=supervisor
        ).process(CTX, key, execution, budget=budget)
        assert result.run.status is DiscoveryRunState.PARTIAL

    class BadBatch(_FakeProcessor):
        async def compare_page(self, *args, **kwargs):
            return object()

    with pytest.raises(DiscoveryInfrastructureError, match="mismatched comparison page"):
        await DurableDiscoveryWorker(
            _FakeRunRepository(), _FakeOwner(snapshot), BadBatch(), task_supervisor=supervisor
        ).process(CTX, key, execution)

    class Cancel(_FakeProcessor):
        async def extract(self, snapshot, model_provenance):
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await DurableDiscoveryWorker(
            _FakeRunRepository(), _FakeOwner(snapshot), Cancel(), task_supervisor=supervisor
        ).process(CTX, key, execution)

    class FailingRenewal(_FakeRunRepository):
        async def renew_run_lease(self, *args, **kwargs):
            raise RuntimeError("temporary database error")

    class Slow(Echo):
        async def extract(self, snapshot, model_provenance):
            await asyncio.sleep(0.45)
            return (candidate,)

    with pytest.raises(DiscoveryInfrastructureError, match="lease was lost"):
        await DurableDiscoveryWorker(
            FailingRenewal(),
            _FakeOwner(snapshot),
            Slow(),
            task_supervisor=supervisor,
            lease_seconds=1,
        ).process(CTX, key, execution)


@pytest.mark.asyncio
async def test_remaining_model_candidate_provider_and_generator_contracts() -> None:
    from tests.unit.test_relationship_discovery_infrastructure import make_assertion
    from waxprep.contracts.models.model_interaction import ModelCompletion
    from waxprep.contracts.models.text_generation import ModelTextGenerationResponse
    from waxprep.relationship_discovery_infrastructure import (
        DiscoveryRun,
        GeneratedCandidateSet,
        ModelBackedDiscoveryProcessor,
        ModelBackedEvidenceVerifier,
        RelationshipRepositoryCandidateResolver,
        Stage37LexicalCandidateProvider,
        _decode_assertion_cursor,
    )

    class EmptyProvider:
        provider_name = "stage37"

        async def find_candidates(self, context, assertion, *, limit):
            return ()

    class EmptyResolver:
        async def resolve_assertions(self, context, ids):
            return ()

    gen = MultiStageCandidateGenerator((EmptyProvider(),), EmptyResolver())

    class Adapter:
        def __init__(self, text='{"assertions":[]}', completion=ModelCompletion.COMPLETED):
            self.text = text
            self.completion = completion

        async def generate_text(self, request):
            return ModelTextGenerationResponse(text=self.text, completion=self.completion)

    with pytest.raises(TypeError, match="candidate_generator"):
        ModelBackedDiscoveryProcessor(Adapter(), object())
    with pytest.raises(TypeError, match="generate_text"):
        ModelBackedEvidenceVerifier(object(), "v1")
    with pytest.raises(ValueError, match="max_input_characters"):
        ModelBackedEvidenceVerifier(Adapter(), "v1", True)
    with pytest.raises(DiscoveryInfrastructureError, match="malformed"):
        _decode_assertion_cursor("stage33b-assertion-offset:" + "1" * 7)
    with pytest.raises(ValueError, match="start_offset"):
        RelationshipCandidate("s", "p", "o", "cells divide", 0.5, evidence_start_offset=True)
    with pytest.raises(ValueError, match="direction"):
        from waxprep.relationship_discovery import CrossSourceRelationshipLink

        left = RelationshipAssertion(
            uuid4(), uuid4(), TENANT, OWNER, RelationshipSource("left", uuid4()), CAND, NOW
        )
        right = RelationshipAssertion(
            uuid4(), uuid4(), TENANT, OWNER, RelationshipSource("right", uuid4()), CAND, NOW
        )
        CrossSourceRelationshipLink(
            uuid4(), TENANT, OWNER, left, right, "related", 0.4, NOW, direction="sideways"
        )
    with pytest.raises(ValueError, match="verification_outcome"):
        from waxprep.relationship_discovery import CrossSourceRelationshipLink

        CrossSourceRelationshipLink(
            uuid4(),
            TENANT,
            OWNER,
            RelationshipAssertion(
                uuid4(), uuid4(), TENANT, OWNER, RelationshipSource("left", uuid4()), CAND, NOW
            ),
            RelationshipAssertion(
                uuid4(), uuid4(), TENANT, OWNER, RelationshipSource("right", uuid4()), CAND, NOW
            ),
            "related",
            0.4,
            NOW,
            verification_outcome="maybe",
        )
    with pytest.raises(TypeError, match="retrieval must provide search"):
        Stage37LexicalCandidateProvider(object())
    assertion = make_assertion()

    class Retrieval:
        def __init__(self, page):
            self.page = page

        async def search(self, context, request):
            return self.page

    with pytest.raises(TypeError, match="SecurityContext"):
        await Stage37LexicalCandidateProvider(Retrieval(None)).find_candidates(
            None, assertion, limit=3
        )
    with pytest.raises(TypeError, match="RelationshipAssertion"):
        await Stage37LexicalCandidateProvider(Retrieval(None)).find_candidates(CTX, None, limit=3)
    with pytest.raises(ValueError, match="limit"):
        await Stage37LexicalCandidateProvider(Retrieval(None)).find_candidates(
            CTX, assertion, limit=True
        )
    with pytest.raises(DiscoveryInfrastructureError, match="invalid retrieval page"):
        await Stage37LexicalCandidateProvider(Retrieval(object())).find_candidates(
            CTX, assertion, limit=3
        )

    class BadPage:
        hits = (
            SimpleNamespace(
                source_id="not-a-uuid",
                strategy=SimpleNamespace(value="lexical"),
                source_rank=1,
                score=0.3,
            ),
        )

    with pytest.raises(DiscoveryInfrastructureError, match="malformed owner reference"):
        await Stage37LexicalCandidateProvider(Retrieval(BadPage())).find_candidates(
            CTX, assertion, limit=3
        )
    with pytest.raises(TypeError, match="get_assertion_by_id"):
        RelationshipRepositoryCandidateResolver(object())

    class Repo:
        async def get_assertion_by_id(self, context, assertion_id):
            return assertion

    resolver = RelationshipRepositoryCandidateResolver(Repo())
    with pytest.raises(TypeError, match="SecurityContext"):
        await resolver.resolve_assertions(None, ())
    with pytest.raises(TypeError, match="tuple of UUIDs"):
        await resolver.resolve_assertions(CTX, [uuid4()])
    assert len(await resolver.resolve_assertions(CTX, (uuid4(),))) == 1
    with pytest.raises(TypeError, match="CandidateSet"):
        GeneratedCandidateSet(None, ())
    with pytest.raises(TypeError, match="RelationshipAssertion"):
        GeneratedCandidateSet(CandidateSet((), True), (None,))
    reference = CandidateReference(uuid4(), "provider", "lexical", 1)
    with pytest.raises(ValueError, match="ranking"):
        GeneratedCandidateSet(CandidateSet(((reference.assertion_id, (reference,)),), True), ())
    with pytest.raises(ValueError, match="providers"):
        MultiStageCandidateGenerator((), object())
    with pytest.raises(ValueError, match="unique"):
        MultiStageCandidateGenerator((EmptyProvider(), EmptyProvider()), EmptyResolver())
    with pytest.raises(TypeError, match="resolver"):
        MultiStageCandidateGenerator((EmptyProvider(),), object())
    with pytest.raises(ValueError, match="per_provider_limit"):
        MultiStageCandidateGenerator((EmptyProvider(),), EmptyResolver(), per_provider_limit=True)
    with pytest.raises(TypeError, match="SecurityContext"):
        await gen.generate(None, assertion)
    with pytest.raises(TypeError, match="RelationshipAssertion"):
        await gen.generate(CTX, None)

    class InvalidProvider:
        provider_name = "invalid"

        async def find_candidates(self, context, assertion, *, limit):
            return ["bad"]

    result = await MultiStageCandidateGenerator((InvalidProvider(),), EmptyResolver()).generate(
        CTX, assertion
    )
    assert "invalid_invalid_result" in result.candidates.partial_reasons
    target = make_assertion()

    class OneProvider:
        provider_name = "one"

        async def find_candidates(self, context, assertion, *, limit):
            return (CandidateReference(target.assertion_id, "one", "lexical", 1),)

    class MalformedResolver:
        async def resolve_assertions(self, context, ids):
            return None

    with pytest.raises(DiscoveryInfrastructureError, match="malformed assertions"):
        await MultiStageCandidateGenerator((OneProvider(),), MalformedResolver()).generate(
            CTX, assertion
        )

    class WrongScope:
        async def resolve_assertions(self, context, ids):
            return (replace(target, tenant_id=uuid4()),)

    with pytest.raises(DiscoveryInfrastructureError, match="mismatched scope"):
        await MultiStageCandidateGenerator((OneProvider(),), WrongScope()).generate(CTX, assertion)
    # cursor beyond staged values is rejected before candidate lookup
    run = DiscoveryRun(
        uuid4(),
        KEY,
        TENANT,
        OWNER,
        DiscoveryRunState.COMPARING,
        DiscoveryCheckpoint(DiscoveryRunState.COMPARING),
        NOW,
        NOW,
        staged_assertion_ids=(uuid4(),),
    )
    processor = ModelBackedDiscoveryProcessor(Adapter(), gen)
    with pytest.raises(DiscoveryInfrastructureError, match="past the staged"):
        await processor.compare_page(
            CTX, run, (CAND,), cursor="stage33b-assertion-offset:1", batch_index=0, max_links=1
        )


def test_relationship_discovery_link_validation_and_service_constructor_edges(monkeypatch) -> None:
    from waxprep.relationship_discovery import (
        CrossSourceRelationshipLink,
        RelationshipDiscoveryService,
    )

    left = RelationshipAssertion(
        uuid4(), uuid4(), TENANT, OWNER, RelationshipSource("left", uuid4()), CAND, NOW
    )
    right = RelationshipAssertion(
        uuid4(), uuid4(), TENANT, OWNER, RelationshipSource("right", uuid4()), CAND, NOW
    )
    with pytest.raises(ValueError, match="direction"):
        CrossSourceRelationshipLink(
            uuid4(), TENANT, OWNER, left, right, "related", 0.4, NOW, direction="sideways"
        )
    with pytest.raises(ValueError, match="verification_outcome"):
        CrossSourceRelationshipLink(
            uuid4(), TENANT, OWNER, left, right, "related", 0.4, NOW, verification_outcome="maybe"
        )

    class Extractor:
        async def generate_text(self, request):
            return None

    class Repo:
        async def save_candidates(self, *args, **kwargs):
            return None

        async def find_related(self, *args, **kwargs):
            return ()

        async def find_comparison_pool(self, *args, **kwargs):
            return None

        async def find_recent_assertions(self, *args, **kwargs):
            return ()

        async def save_discovery(self, *args, **kwargs):
            return None

        async def find_cross_source_links(self, *args, **kwargs):
            return ()

    with pytest.raises(TypeError, match="extractor must provide"):
        RelationshipDiscoveryService(object(), Repo())
    with pytest.raises(TypeError, match="repository does not implement"):
        RelationshipDiscoveryService(Extractor(), object())


@pytest.mark.asyncio
async def test_relationship_discovery_sync_budget_and_link_limit(monkeypatch) -> None:
    import json

    import waxprep.relationship_discovery as service_module
    from waxprep.contracts.models.model_interaction import ModelCompletion
    from waxprep.contracts.models.text_generation import ModelTextGenerationResponse
    from waxprep.relationship_discovery import (
        RelationshipAssertionPage,
        RelationshipDiscoveryService,
        RelationshipExtractionError,
    )

    source = RelationshipSource("conversation", uuid4())

    class Extractor:
        async def generate_text(self, request):
            return ModelTextGenerationResponse(
                text=json.dumps({
                    "assertions": [
                        {
                            "subject": "cells",
                            "predicate": "divide",
                            "object": "mitosis",
                            "evidence": "cells divide",
                            "model_confidence": 0.5,
                        }
                    ]
                }),
                completion=ModelCompletion.COMPLETED,
            )

    class Repo:
        async def save_candidates(self, *args, **kwargs):
            return None

        async def find_related(self, *args, **kwargs):
            return ()

        async def find_comparison_pool(self, *args, **kwargs):
            prior = RelationshipAssertion(
                uuid4(), uuid4(), TENANT, OWNER, RelationshipSource("notebook", uuid4()), CAND, NOW
            )
            return RelationshipAssertionPage((prior,), prior.discovered_at, prior.assertion_id)

        async def find_recent_assertions(self, *args, **kwargs):
            return ()

        async def save_discovery(self, *args, **kwargs):
            return None

        async def find_cross_source_links(self, *args, **kwargs):
            return ()

    service = RelationshipDiscoveryService(Extractor(), Repo())
    with pytest.raises(TypeError, match="SecurityContext"):
        await service.discover(None, source, TEXT)
    with pytest.raises(TypeError, match="RelationshipSource"):
        await service.discover(CTX, None, TEXT)
    with pytest.raises(ValueError, match="max_comparison_pages"):
        await service.discover(CTX, source, TEXT, max_comparison_pages=0)

    async def no_links(*args, **kwargs):
        await asyncio.sleep(0)
        return ()

    monkeypatch.setattr(service_module, "_discover_cross_source_links", no_links)
    monkeypatch.setattr(service_module, "MAX_DISCOVERY_LINKS", 0)
    with pytest.raises(RelationshipExtractionError, match="total link budget"):
        await service.discover(CTX, source, TEXT, max_comparison_pages=3)


@pytest.mark.asyncio
async def test_run_repository_comparison_duplicate_and_scope_guards() -> None:
    from waxprep.database.relationship_discovery_runs import PostgresDiscoveryRunRepository

    class DB:
        def __init__(self, session):
            self.session = session

        @asynccontextmanager
        async def authorized_transaction(self, context):
            yield self.session

    token = uuid4()
    run_id = uuid4()
    staged_id = uuid4()
    staged = [
        {
            "assertion_id": str(staged_id),
            "candidate": {
                "subject": "cells",
                "predicate": "divide",
                "object": "mitosis",
                "evidence": "cells divide",
                "model_confidence": 0.5,
            },
            "evidence": {},
            "assessment": {},
        }
    ]

    def row(cp):
        return _run_row(
            KEY, DiscoveryRunState.COMPARING, checkpoint=cp, staged=staged, token=token
        ) | {"id": run_id}

    async def call(batch, cp):
        return await PostgresDiscoveryRunRepository(
            DB(_DbSession(_DbResult(row(cp))))
        ).save_comparison_batch(CTX, run_id, batch, lease_token=token)

    priorcp = DiscoveryCheckpoint(DiscoveryRunState.COMPARING, "cursor", 1, 1, 0)
    idem = await call(ComparisonBatch(0, (staged_id,), (), None, True, "cursor"), priorcp)
    assert idem.checkpoint.completed_batches == 1
    with pytest.raises(DiscoveryInfrastructureError, match="skipped durable"):
        await call(
            ComparisonBatch(3, (staged_id,), (), None, True, "cursor"),
            DiscoveryCheckpoint(DiscoveryRunState.COMPARING, "cursor", 1, 0, 0),
        )
    with pytest.raises(DiscoveryInfrastructureError, match="cursor"):
        await call(
            ComparisonBatch(0, (staged_id,), (), None, True, "wrong"),
            DiscoveryCheckpoint(DiscoveryRunState.COMPARING, "cursor"),
        )
    with pytest.raises(DiscoveryInfrastructureError, match="omitted"):
        await call(
            ComparisonBatch(0, (uuid4(),), (), None, True),
            DiscoveryCheckpoint(DiscoveryRunState.COMPARING),
        )
    second_staged_id = uuid4()
    staged.append({**staged[0], "assertion_id": str(second_staged_id)})
    with pytest.raises(DiscoveryInfrastructureError, match="completion does not match"):
        await call(
            ComparisonBatch(0, (staged_id, second_staged_id), (), None, True),
            DiscoveryCheckpoint(DiscoveryRunState.COMPARING),
        )
    staged.pop()
    prior = uuid4()
    batch = ComparisonBatch(0, (staged_id, prior), (), None, True)
    with pytest.raises(DiscoveryInfrastructureError, match="unavailable prior"):
        await PostgresDiscoveryRunRepository(
            DB(
                _DbSession(
                    _DbResult(row(DiscoveryCheckpoint(DiscoveryRunState.COMPARING))),
                    _DbResult(rows=[]),
                )
            )
        ).save_comparison_batch(CTX, run_id, batch, lease_token=token)
    prior_row = {
        "id": prior,
        "source_system": KEY.revision.source.source_system,
        "source_id": KEY.revision.source.source_id,
    }
    with pytest.raises(DiscoveryInfrastructureError, match="distinct sources"):
        await PostgresDiscoveryRunRepository(
            DB(
                _DbSession(
                    _DbResult(row(DiscoveryCheckpoint(DiscoveryRunState.COMPARING))),
                    _DbResult(rows=[prior_row]),
                )
            )
        ).save_comparison_batch(CTX, run_id, batch, lease_token=token)


@pytest.mark.asyncio
async def test_atomic_run_publication_rejects_invalid_and_same_source_edges() -> None:
    from waxprep.database.relationship_discovery_runs import PostgresDiscoveryRunRepository

    class DB:
        def __init__(self, session):
            self.session = session

        @asynccontextmanager
        async def authorized_transaction(self, context):
            yield self.session

    token = uuid4()
    run_id = uuid4()
    left = uuid4()
    right = uuid4()
    stage = {
        "assertion_id": str(left),
        "candidate": {
            "subject": "cells",
            "predicate": "divide",
            "object": "mitosis",
            "evidence": "cells divide",
            "model_confidence": 0.5,
        },
        "evidence": {"start_offset": 0, "end_offset": 12},
        "assessment": {"outcome": "unassessed", "method": "test"},
    }
    runrow = _run_row(
        KEY,
        DiscoveryRunState.READY_TO_PUBLISH,
        checkpoint=DiscoveryCheckpoint(DiscoveryRunState.READY_TO_PUBLISH, completed_batches=1),
        staged=[stage],
        token=token,
    ) | {"id": run_id}
    b = {
        "batch_index": 0,
        "complete": True,
        "links": [
            {
                "left_assertion_id": str(left),
                "right_assertion_id": str(right),
                "relationship": "extends",
                "relationship_kind": "development",
                "direction": "directed",
                "rationale": "supported relation",
                "model_confidence": 0.5,
            }
        ],
        "input_assertion_ids": [str(left), str(right)],
    }
    with pytest.raises(DiscoveryInfrastructureError, match="unavailable assertion"):
        await PostgresDiscoveryRunRepository(
            DB(
                _DbSession(
                    _DbResult(runrow),
                    _DbResult(rows=[b]),
                    _DbResult(),
                    _DbResult(),
                    _DbResult(rows=[]),
                )
            )
        ).publish_run(CTX, run_id, lease_token=token)
    same_source_id = uuid4()
    endrows = [
        {"id": left, "source_system": "conversation", "source_id": same_source_id},
        {"id": right, "source_system": "conversation", "source_id": same_source_id},
    ]
    with pytest.raises(DiscoveryInfrastructureError, match="distinct sources"):
        await PostgresDiscoveryRunRepository(
            DB(
                _DbSession(
                    _DbResult(runrow),
                    _DbResult(rows=[b]),
                    _DbResult(),
                    _DbResult(),
                    _DbResult(rows=endrows),
                )
            )
        ).publish_run(CTX, run_id, lease_token=token)
    # Already published is an idempotent no-write result even after its lease is cleared.
    published = _run_row(
        KEY,
        DiscoveryRunState.PUBLISHED,
        checkpoint=DiscoveryCheckpoint(DiscoveryRunState.PUBLISHED),
        token=None,
    ) | {"id": run_id, "published_at": NOW}
    assert (
        await PostgresDiscoveryRunRepository(DB(_DbSession(_DbResult(published)))).publish_run(
            CTX, run_id, lease_token=token
        )
    ).complete
    # A stale lease can never finish a terminal write.
    with pytest.raises(DiscoveryInfrastructureError, match="lease was lost"):
        await PostgresDiscoveryRunRepository(
            DB(_DbSession(_DbResult(runrow | {"lease_token": uuid4()})))
        ).publish_run(CTX, run_id, lease_token=token)


@pytest.mark.asyncio
async def test_semantic_verifier_and_processor_rejection_branches() -> None:
    from waxprep.contracts.models.model_interaction import ModelCompletion
    from waxprep.contracts.models.text_generation import ModelTextGenerationResponse
    from waxprep.relationship_discovery_infrastructure import (
        ModelBackedDiscoveryProcessor,
        ModelBackedEvidenceVerifier,
    )

    class EmptyProvider:
        provider_name = "empty"

        async def find_candidates(self, context, assertion, *, limit):
            return ()

    class EmptyResolver:
        async def resolve_assertions(self, context, ids):
            return ()

    class Adapter:
        def __init__(self, response):
            self.response = response

        async def generate_text(self, request):
            return self.response

    snap = ResolvedSourceSnapshot(REV, TENANT, OWNER, TEXT)
    span = EvidenceSpan.from_quote(REV, TEXT, "cells divide")

    class WrongSnapshotOwner:
        async def resolve(self, context, revision):
            return None

    verifier = ModelBackedEvidenceVerifier(
        Adapter(
            ModelTextGenerationResponse(
                text='{"outcome":"supported","rationale":"good"}',
                completion=ModelCompletion.COMPLETED,
            )
        ),
        "v1",
    )
    with pytest.raises(TypeError, match="SecurityContext"):
        await verifier.assess(None, snap, CAND, span)
    with pytest.raises(DiscoveryInfrastructureError, match="different source revision"):
        await verifier.assess(
            CTX, snap, CAND, EvidenceSpan("wrong", REV.content_digest, "cells", 0, 5)
        )
    with pytest.raises(DiscoveryInfrastructureError, match="offsets"):
        await verifier.assess(
            CTX, snap, CAND, EvidenceSpan(REV.revision_id, REV.content_digest, "bad text", 0, 8)
        )
    with pytest.raises(DiscoveryInfrastructureError, match="input exceeds"):
        await ModelBackedEvidenceVerifier(Adapter(None), "v", max_input_characters=1000).assess(
            CTX, snap, CAND, span
        )
    with pytest.raises(TypeError, match="ModelTextGenerationResponse"):
        await ModelBackedEvidenceVerifier(Adapter(object()), "v").assess(CTX, snap, CAND, span)
    with pytest.raises(DiscoveryInfrastructureError, match="incomplete"):
        await ModelBackedEvidenceVerifier(
            Adapter(
                ModelTextGenerationResponse(text="partial", completion=ModelCompletion.INCOMPLETE)
            ),
            "v",
        ).assess(CTX, snap, CAND, span)
    with pytest.raises(DiscoveryInfrastructureError, match="strict evidence"):
        await ModelBackedEvidenceVerifier(
            Adapter(ModelTextGenerationResponse(text="bad", completion=ModelCompletion.COMPLETED)),
            "v",
        ).assess(CTX, snap, CAND, span)

    class PartialProvider:
        provider_name = "partial"

        async def find_candidates(self, context, assertion, *, limit):
            raise RuntimeError("offline")

    generator = MultiStageCandidateGenerator((PartialProvider(),), EmptyResolver())
    processor = ModelBackedDiscoveryProcessor(
        Adapter(
            ModelTextGenerationResponse(
                text='{"assertions":[]}', completion=ModelCompletion.COMPLETED
            )
        ),
        generator,
    )
    run = DiscoveryRun(
        uuid4(),
        KEY,
        TENANT,
        OWNER,
        DiscoveryRunState.COMPARING,
        DiscoveryCheckpoint(DiscoveryRunState.COMPARING),
        NOW,
        NOW,
        staged_assertion_ids=(uuid4(),),
    )
    with pytest.raises(DiscoveryInfrastructureError, match="candidate provider set is partial"):
        await processor.compare_page(CTX, run, (CAND,), cursor=None, batch_index=0, max_links=2)


def test_graph_walk_remaining_depth_fanout_duplicates_and_out_of_path_links() -> None:
    from waxprep.relationship_discovery import CrossSourceRelationshipLink
    from waxprep.relationship_discovery_infrastructure import _other_endpoint

    aa = RelationshipAssertion(
        uuid4(), uuid4(), TENANT, OWNER, RelationshipSource("a", uuid4()), CAND, NOW
    )
    bb = RelationshipAssertion(
        uuid4(), uuid4(), TENANT, OWNER, RelationshipSource("b", uuid4()), CAND, NOW
    )
    cc = RelationshipAssertion(
        uuid4(), uuid4(), TENANT, OWNER, RelationshipSource("c", uuid4()), CAND, NOW
    )
    link = CrossSourceRelationshipLink(
        uuid4(), TENANT, OWNER, aa, bb, "rel", 0.3, NOW, rationale="a sufficiently good reason"
    )
    assert _other_endpoint(link, bb.assertion_id, GraphDirection.OUTGOING) is None
    assert _other_endpoint(link, aa.assertion_id, GraphDirection.INCOMING) is None
    assert _other_endpoint(link, uuid4(), GraphDirection.BOTH) is None
    unrelated = CrossSourceRelationshipLink(
        uuid4(), TENANT, OWNER, bb, cc, "rel", 0.3, NOW, rationale="a sufficiently good reason"
    )

    class Repository:
        def __init__(self, links):
            self.links = links

        async def find_adjacent_links(
            self, context, assertion_id, direction, *, relationship_types, source_systems, limit
        ):
            # Return an unrelated edge deliberately; traversal must skip it.
            return AdjacentLinkPage(self.links, False)

    walk = BoundedRelationshipGraph(Repository((link, unrelated)))
    one = asyncio.run(
        walk.traverse(
            CTX,
            GraphTraversalRequest((aa.assertion_id,), max_depth=1, direction=GraphDirection.BOTH),
        )
    )
    assert "depth_limit" in one.partial_reasons
    maxwork = asyncio.run(
        BoundedRelationshipGraph(Repository((link,))).traverse(
            CTX,
            GraphTraversalRequest((aa.assertion_id,), max_work=1, direction=GraphDirection.BOTH),
        )
    )
    assert "work_limit" in maxwork.partial_reasons
    maxresults = asyncio.run(
        BoundedRelationshipGraph(Repository((link, unrelated))).traverse(
            CTX,
            GraphTraversalRequest((aa.assertion_id,), max_results=1, direction=GraphDirection.BOTH),
        )
    )
    assert "result_limit" in maxresults.partial_reasons
    unrelated_only = asyncio.run(
        BoundedRelationshipGraph(Repository((unrelated,))).traverse(
            CTX, GraphTraversalRequest((aa.assertion_id,), direction=GraphDirection.BOTH)
        )
    )
    assert unrelated_only.paths == ()


@pytest.mark.asyncio
async def test_run_repository_terminal_transitions_and_loaded_staging() -> None:
    from waxprep.database.relationship_discovery_runs import PostgresDiscoveryRunRepository

    class DB:
        def __init__(self, session):
            self.session = session

        @asynccontextmanager
        async def authorized_transaction(self, context):
            yield self.session

    repo = PostgresDiscoveryRunRepository(DB(_DbSession()))
    token = uuid4()
    run_id = uuid4()
    staged_id = uuid4()
    cp = DiscoveryCheckpoint(DiscoveryRunState.COMPARING, "cursor", 2, 4, 1)
    base = _run_row(KEY, DiscoveryRunState.COMPARING, checkpoint=cp, token=token) | {"id": run_id}
    for state, error in [
        (DiscoveryRunState.FAILED, "safe_error"),
        (DiscoveryRunState.CANCELLED, None),
    ]:
        out = _run_row(
            KEY, state, checkpoint=DiscoveryCheckpoint(state, "cursor", 2, 4, 1), token=None
        ) | {"id": run_id, "error_code": error}
        result = await PostgresDiscoveryRunRepository(
            DB(_DbSession(_DbResult(base), _DbResult(out)))
        )._set_terminal(CTX, run_id, state, error, token)
        assert result.status is state
    staged = [
        {
            "assertion_id": str(staged_id),
            "candidate": {
                "subject": "cells",
                "predicate": "divide",
                "object": "mitosis",
                "evidence": "cells divide",
                "model_confidence": 0.5,
            },
            "evidence": {},
            "assessment": {},
        }
    ]
    loaded = await PostgresDiscoveryRunRepository(
        DB(_DbSession(_DbResult(base | {"staged_candidates": staged})))
    ).load_staged_candidates(CTX, run_id)
    assert loaded[0].subject == "cells"
    with pytest.raises(DiscoveryInfrastructureError, match="unavailable"):
        await PostgresDiscoveryRunRepository(DB(_DbSession(_DbResult()))).load_staged_candidates(
            CTX, run_id
        )
    with pytest.raises(TypeError, match="RelationshipCandidate"):
        await repo.save_extraction(
            CTX,
            run_id,
            (object(),),
            (EvidenceSpan(REV.revision_id, REV.content_digest, "cells", 0, 5),),
            (AssertionAssessment(EvidenceSupport.SUPPORTED, "test"),),
            ModelExecutionProvenance("p", "s", "v", "a" * 64),
            lease_token=token,
        )
    with pytest.raises(DiscoveryInfrastructureError, match="unavailable"):
        await PostgresDiscoveryRunRepository(DB(_DbSession(_DbResult()))).save_comparison_batch(
            CTX, run_id, ComparisonBatch(0, (uuid4(),), (), None, True), lease_token=token
        )
    with pytest.raises(DiscoveryInfrastructureError, match="unavailable"):
        await repo.mark_run_partial(CTX, run_id, reason="budget", lease_token=token)


@pytest.mark.asyncio
async def test_final_uncovered_model_and_worker_guards() -> None:
    from tests.unit.test_relationship_discovery_infrastructure import (
        _FakeOwner,
        _FakeProcessor,
        _FakeRunRepository,
        _FakeTaskSupervisor,
        make_revision,
        provenance,
        source_text,
    )
    from waxprep.relationship_discovery_infrastructure import (
        DurableDiscoveryWorker,
        ModelBackedDiscoveryProcessor,
        SourceOwnerResolverRegistry,
        _text,
    )

    class NoneOwner:
        async def resolve(self, context, revision):
            return None

    assert (
        await SourceOwnerResolverRegistry({"conversation": NoneOwner()}).resolve(CTX, REV) is None
    )
    with pytest.raises(ValueError, match="non-empty"):
        _text(" ", "label", 10)
    with pytest.raises(ValueError, match="characters"):
        _text("too long", "label", 2)
    a, b = uuid4(), uuid4()
    bare = CrossSourceRelationshipCandidate(a, b, "related", 0.5)
    with pytest.raises(ValueError, match="own rationale"):
        ComparisonBatch(0, (a, b), (bare,), None, True)

    class EmptyProvider:
        provider_name = "empty"

        async def find_candidates(self, context, assertion, *, limit):
            return ()

    class EmptyResolver:
        async def resolve_assertions(self, context, ids):
            return ()

    ModelBackedDiscoveryProcessor(
        SimpleNamespace(generate_text=lambda: None),
        MultiStageCandidateGenerator((EmptyProvider(),), EmptyResolver()),
    )
    # No old assertions permits an empty model output; malformed schema and an
    # excessive number of model-proposed links are rejected at their limits.
    from waxprep.contracts.models.model_interaction import ModelCompletion
    from waxprep.contracts.models.text_generation import ModelTextGenerationResponse

    class Adapter:
        def __init__(self, raw):
            self.raw = raw

        async def generate_text(self, request):
            return ModelTextGenerationResponse(text=self.raw, completion=ModelCompletion.COMPLETED)

    old = RelationshipAssertion(
        uuid4(), uuid4(), TENANT, OWNER, RelationshipSource("older", uuid4()), CAND, NOW
    )

    class CandidateProvider:
        provider_name = "candidate"

        async def find_candidates(self, context, assertion, *, limit):
            return (CandidateReference(old.assertion_id, "candidate", "lexical", 1),)

    class CandidateResolver:
        async def resolve_assertions(self, context, ids):
            return (old,)

    run = DiscoveryRun(
        uuid4(),
        KEY,
        TENANT,
        OWNER,
        DiscoveryRunState.COMPARING,
        DiscoveryCheckpoint(DiscoveryRunState.COMPARING),
        NOW,
        NOW,
        staged_assertion_ids=(uuid4(),),
    )
    linkdict = {
        "left_assertion_id": str(run.staged_assertion_ids[0]),
        "right_assertion_id": str(old.assertion_id),
        "relationship": "extends",
        "model_confidence": 0.4,
        "rationale": "a sufficiently supported relationship",
    }
    two = __import__("json").dumps({"links": [linkdict, linkdict]})
    with pytest.raises(DiscoveryInfrastructureError, match="strict relationship schema"):
        await ModelBackedDiscoveryProcessor(
            Adapter("bad"),
            MultiStageCandidateGenerator((CandidateProvider(),), CandidateResolver()),
        ).compare_page(CTX, run, (CAND,), cursor=None, batch_index=0, max_links=2)
    with pytest.raises(DiscoveryInfrastructureError, match="remaining run budget"):
        await ModelBackedDiscoveryProcessor(
            Adapter(two), MultiStageCandidateGenerator((CandidateProvider(),), CandidateResolver())
        ).compare_page(CTX, run, (CAND,), cursor=None, batch_index=0, max_links=1)
    revision = make_revision()
    snapshot = ResolvedSourceSnapshot(revision, TENANT, OWNER, source_text())
    key = DiscoveryRunKey(revision, "last-worker-branches", "33b")
    execution = provenance()
    sup = _FakeTaskSupervisor()
    with pytest.raises(TypeError, match="repository is required"):
        DurableDiscoveryWorker(None, _FakeOwner(snapshot), _FakeProcessor(), task_supervisor=sup)
    with pytest.raises(ValueError, match="lease_seconds"):
        DurableDiscoveryWorker(
            _FakeRunRepository(),
            _FakeOwner(snapshot),
            _FakeProcessor(),
            task_supervisor=sup,
            lease_seconds=False,
        )
    with pytest.raises(TypeError, match="task_supervisor"):
        DurableDiscoveryWorker(
            _FakeRunRepository(), _FakeOwner(snapshot), _FakeProcessor(), task_supervisor=None
        )
    with pytest.raises(TypeError, match="verifier"):
        DurableDiscoveryWorker(
            _FakeRunRepository(),
            _FakeOwner(snapshot),
            _FakeProcessor(),
            task_supervisor=sup,
            verifier=object(),
        )
    with pytest.raises(TypeError, match="SecurityContext"):
        await DurableDiscoveryWorker(
            _FakeRunRepository(), _FakeOwner(snapshot), _FakeProcessor(), task_supervisor=sup
        ).process(None, key, execution)

    class Many(_FakeProcessor):
        async def extract(self, snapshot, model_provenance):
            return tuple(CAND for _ in range(51))

    with pytest.raises(DiscoveryInfrastructureError, match="candidate contract"):
        await DurableDiscoveryWorker(
            _FakeRunRepository(), _FakeOwner(snapshot), Many(), task_supervisor=sup
        ).process(CTX, key, execution)

    class BadVerifier:
        async def assess(self, *args):
            return None

    class One(_FakeProcessor):
        async def extract(self, snapshot, model_provenance):
            return (CAND,)

    with pytest.raises(DiscoveryInfrastructureError, match="invalid assessment"):
        await DurableDiscoveryWorker(
            _FakeRunRepository(),
            _FakeOwner(snapshot),
            One(),
            task_supervisor=sup,
            verifier=BadVerifier(),
        ).process(CTX, key, execution)

    class OverLink(_FakeProcessor):
        async def compare_page(self, context, run, candidates, *, cursor, batch_index, max_links):
            ids = run.staged_assertion_ids
            proposals = tuple(
                CrossSourceRelationshipCandidate(
                    ids[0], uuid4(), f"r{i}", 0.4, rationale="a sufficiently clear rationale"
                )
                for i in range(2)
            )
            return ComparisonBatch(
                batch_index,
                (*ids, *(p.right_assertion_id for p in proposals)),
                proposals,
                None,
                True,
                cursor,
            )

    with pytest.raises(DiscoveryInfrastructureError, match="link budget"):
        await DurableDiscoveryWorker(
            _FakeRunRepository(), _FakeOwner(snapshot), OverLink(), task_supervisor=sup
        ).process(CTX, key, execution, budget=DiscoveryWorkBudget(max_links=1))

    class CancelRepo(_FakeRunRepository):
        async def cancel_run(self, *args, **kwargs):
            raise DiscoveryInfrastructureError("lost lease")

    class Cancel(_FakeProcessor):
        async def extract(self, snapshot, model_provenance):
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await DurableDiscoveryWorker(
            CancelRepo(), _FakeOwner(snapshot), Cancel(), task_supervisor=sup
        ).process(CTX, key, execution)

    class CancelProvider:
        provider_name = "cancel"

        async def find_candidates(self, context, assertion, *, limit):
            raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        await MultiStageCandidateGenerator((CancelProvider(),), EmptyResolver()).generate(CTX, old)


def test_final_value_object_and_candidate_duplicates() -> None:
    from waxprep.relationship_discovery_infrastructure import _text

    with pytest.raises(ValueError, match="UTF-8 encodable"):
        _text("\ud800", "label", 10)
    with pytest.raises(DiscoveryInfrastructureError, match="exactly"):
        EvidenceSpan.from_quote(REV, TEXT, "cells divide", start_offset=0, end_offset=2)
    with pytest.raises(ValueError, match="own rationale"):
        ComparisonBatch(
            0,
            (uuid4(), uuid4()),
            (CrossSourceRelationshipCandidate(uuid4(), uuid4(), "r", 0.3),),
            None,
            True,
        )


@pytest.mark.asyncio
async def test_model_duplicate_edge_and_owner_resolution_abstention() -> None:
    import json

    from waxprep.contracts.models.model_interaction import ModelCompletion
    from waxprep.contracts.models.text_generation import ModelTextGenerationResponse
    from waxprep.relationship_discovery_infrastructure import (
        ModelBackedDiscoveryProcessor,
        RelationshipRepositoryCandidateResolver,
    )

    old = RelationshipAssertion(
        uuid4(), uuid4(), TENANT, OWNER, RelationshipSource("older", uuid4()), CAND, NOW
    )

    class Provider:
        provider_name = "p"

        async def find_candidates(self, context, assertion, *, limit):
            return (CandidateReference(old.assertion_id, "p", "lexical", 1),)

    class Resolver:
        async def resolve_assertions(self, context, ids):
            return (old,)

    class Adapter:
        async def generate_text(self, request):
            return ModelTextGenerationResponse(
                text=json.dumps({
                    "links": [
                        {
                            "left_assertion_id": str(run.staged_assertion_ids[0]),
                            "right_assertion_id": str(old.assertion_id),
                            "relationship": "related",
                            "model_confidence": 0.4,
                            "rationale": "a useful evidence-grounded explanation",
                        }
                    ]
                    * 2
                }),
                completion=ModelCompletion.COMPLETED,
            )

    run = DiscoveryRun(
        uuid4(),
        KEY,
        TENANT,
        OWNER,
        DiscoveryRunState.COMPARING,
        DiscoveryCheckpoint(DiscoveryRunState.COMPARING),
        NOW,
        NOW,
        staged_assertion_ids=(uuid4(),),
    )
    processor = ModelBackedDiscoveryProcessor(
        Adapter(), MultiStageCandidateGenerator((Provider(),), Resolver())
    )
    result = await processor.compare_page(
        CTX, run, (CAND,), cursor=None, batch_index=0, max_links=2
    )
    assert len(result.links) == 1
    missing = RelationshipRepositoryCandidateResolver(
        type(
            "Repo",
            (),
            {
                "get_assertion_by_id": lambda self, context, identifier: asyncio.sleep(
                    0, result=None
                )
            },
        )()
    )
    assert await missing.resolve_assertions(CTX, (uuid4(),)) == ()


@pytest.mark.asyncio
async def test_graph_traversal_work_limit_after_child_enqueue() -> None:
    from waxprep.relationship_discovery import CrossSourceRelationshipLink

    a = RelationshipAssertion(
        uuid4(), uuid4(), TENANT, OWNER, RelationshipSource("a", uuid4()), CAND, NOW
    )
    b = RelationshipAssertion(
        uuid4(), uuid4(), TENANT, OWNER, RelationshipSource("b", uuid4()), CAND, NOW
    )
    link = CrossSourceRelationshipLink(
        uuid4(), TENANT, OWNER, a, b, "related", 0.4, NOW, rationale="a useful rationale"
    )

    class Repo:
        async def find_adjacent_links(
            self, context, assertion_id, direction, *, relationship_types, source_systems, limit
        ):
            return AdjacentLinkPage((link,), False)

    result = await BoundedRelationshipGraph(Repo()).traverse(
        CTX, GraphTraversalRequest((a.assertion_id,), max_work=1, direction=GraphDirection.BOTH)
    )
    assert "work_limit" in result.partial_reasons
    assert result.work_items == 1


@pytest.mark.asyncio
async def test_graph_duplicate_paths_hit_visited_and_work_ceiling_branches() -> None:
    from waxprep.relationship_discovery import CrossSourceRelationshipLink

    a = RelationshipAssertion(
        uuid4(), uuid4(), TENANT, OWNER, RelationshipSource("a", uuid4()), CAND, NOW
    )
    b = RelationshipAssertion(
        uuid4(), uuid4(), TENANT, OWNER, RelationshipSource("b", uuid4()), CAND, NOW
    )
    link = CrossSourceRelationshipLink(
        uuid4(),
        TENANT,
        OWNER,
        a,
        b,
        "related",
        0.4,
        NOW,
        rationale="a sufficiently supported relationship",
    )

    class DuplicateRepo:
        async def find_adjacent_links(
            self, context, assertion_id, direction, *, relationship_types, source_systems, limit
        ):
            if assertion_id == a.assertion_id:
                return AdjacentLinkPage((link, link), False)
            return AdjacentLinkPage((), False)

    result = await BoundedRelationshipGraph(DuplicateRepo()).traverse(
        CTX, GraphTraversalRequest((a.assertion_id,), max_work=2, direction=GraphDirection.BOTH)
    )
    assert result.work_items == 2
    assert "work_limit" in result.partial_reasons
    # Duplicate edge result produces the same assertion path twice; only one is queued.
    assert sum(path.assertion_ids == (a.assertion_id, b.assertion_id) for path in result.paths) == 1


@pytest.mark.asyncio
async def test_postgres_run_save_extraction_empty_commit_and_complete_link_publication() -> None:
    from waxprep.database.relationship_discovery_runs import PostgresDiscoveryRunRepository

    class DB:
        def __init__(self, session):
            self.session = session

        @asynccontextmanager
        async def authorized_transaction(self, context):
            yield self.session

    token = uuid4()
    run_id = uuid4()
    key = KEY
    initial = _run_row(key, DiscoveryRunState.EXTRACTING, token=token) | {"id": run_id}
    readyrow = _run_row(
        key,
        DiscoveryRunState.READY_TO_PUBLISH,
        checkpoint=DiscoveryCheckpoint(DiscoveryRunState.READY_TO_PUBLISH),
        token=token,
    ) | {"id": run_id}
    execution = ModelExecutionProvenance("p", "s", "v", "a" * 64)
    saved = await PostgresDiscoveryRunRepository(
        DB(_DbSession(_DbResult(initial), _DbResult(readyrow)))
    ).save_extraction(CTX, run_id, (), (), (), execution, lease_token=token)
    assert saved.status is DiscoveryRunState.READY_TO_PUBLISH
    # A missing locked row is a clear domain-level conflict, before any UPDATE.
    with pytest.raises(DiscoveryInfrastructureError, match="unavailable"):
        await PostgresDiscoveryRunRepository(DB(_DbSession(_DbResult()))).save_extraction(
            CTX, run_id, (), (), (), execution, lease_token=token
        )
    left, right = uuid4(), uuid4()
    payload = [
        {
            "assertion_id": str(left),
            "candidate": {
                "subject": "cells",
                "predicate": "divide",
                "object": "mitosis",
                "evidence": "cells divide",
                "model_confidence": 0.5,
            },
            "evidence": {"start_offset": 0, "end_offset": 12},
            "assessment": {"outcome": "unassessed", "method": "test"},
        }
    ]
    current = _run_row(
        key,
        DiscoveryRunState.READY_TO_PUBLISH,
        checkpoint=DiscoveryCheckpoint(DiscoveryRunState.READY_TO_PUBLISH, completed_batches=1),
        staged=payload,
        token=token,
    ) | {"id": run_id}
    link = {
        "left_assertion_id": str(left),
        "right_assertion_id": str(right),
        "relationship": "extends",
        "relationship_kind": "development",
        "direction": "directed",
        "rationale": "a source-grounded explanatory relation",
        "model_confidence": 0.7,
    }
    batch = {
        "batch_index": 0,
        "complete": True,
        "input_assertion_ids": [str(left), str(right)],
        "links": [link],
    }
    endpoints = [
        {"id": left, "source_system": "conversation", "source_id": uuid4()},
        {"id": right, "source_system": "notebook", "source_id": uuid4()},
    ]
    published = _run_row(
        key,
        DiscoveryRunState.PUBLISHED,
        checkpoint=DiscoveryCheckpoint(DiscoveryRunState.PUBLISHED, completed_batches=1),
        token=None,
    ) | {"id": run_id, "published_at": NOW}
    session = _DbSession(
        _DbResult(current),
        _DbResult(rows=[batch]),
        _DbResult(),
        _DbResult(),
        _DbResult(rows=endpoints),
        _DbResult(),
        _DbResult(published),
    )
    result = await PostgresDiscoveryRunRepository(DB(session)).publish_run(
        CTX, run_id, lease_token=token
    )
    assert result.complete
    assert len(session.statements) == 7


@pytest.mark.asyncio
async def test_create_run_happy_path_comparison_distinct_prior_and_builder() -> None:
    from waxprep.contracts.models.model_interaction import ModelCompletion
    from waxprep.contracts.models.text_generation import ModelTextGenerationResponse
    from waxprep.database.relationship_discovery_runs import PostgresDiscoveryRunRepository
    from waxprep.relationship_discovery_infrastructure import build_model_backed_discovery_processor

    class DB:
        def __init__(self, session):
            self.session = session

        @asynccontextmanager
        async def authorized_transaction(self, context):
            yield self.session

    runrow = _run_row(KEY, DiscoveryRunState.QUEUED)
    created = await PostgresDiscoveryRunRepository(
        DB(_DbSession(_DbResult(), _DbResult(runrow)))
    ).create_or_get_run(CTX, KEY)
    assert created.key == KEY
    token = uuid4()
    run_id = uuid4()
    new_id = uuid4()
    prior_id = uuid4()
    staged = [
        {
            "assertion_id": str(new_id),
            "candidate": {
                "subject": "cells",
                "predicate": "divide",
                "object": "mitosis",
                "evidence": "cells divide",
                "model_confidence": 0.5,
            },
            "evidence": {},
            "assessment": {},
        }
    ]
    row = _run_row(KEY, DiscoveryRunState.COMPARING, staged=staged, token=token) | {"id": run_id}
    distinct = {"id": prior_id, "source_system": "notebook", "source_id": uuid4()}
    batch = ComparisonBatch(0, (new_id, prior_id), (), None, True)
    updated = _run_row(
        KEY,
        DiscoveryRunState.READY_TO_PUBLISH,
        checkpoint=DiscoveryCheckpoint(
            DiscoveryRunState.READY_TO_PUBLISH, completed_batches=1, compared_candidates=2
        ),
        staged=staged,
        token=token,
    ) | {"id": run_id}
    saved = await PostgresDiscoveryRunRepository(
        DB(_DbSession(_DbResult(row), _DbResult(rows=[distinct]), _DbResult(), _DbResult(updated)))
    ).save_comparison_batch(CTX, run_id, batch, lease_token=token)
    assert saved.status is DiscoveryRunState.READY_TO_PUBLISH

    class Model:
        async def generate_text(self, request):
            return ModelTextGenerationResponse(
                text='{"assertions":[]}', completion=ModelCompletion.COMPLETED
            )

    class Retrieval:
        async def search(self, context, request):
            return SimpleNamespace(hits=())

    class AssertionRepo:
        async def get_assertion_by_id(self, context, assertion_id):
            return None

    processor, verifier = build_model_backed_discovery_processor(
        Model(), Retrieval(), AssertionRepo(), comparison_candidates_per_assertion=3
    )
    assert processor._model is verifier.model is not None
    assert processor._comparison_limit == 3


@pytest.mark.asyncio
async def test_model_comparison_enforces_link_ceiling_and_deduplicates_relationships() -> None:
    import json

    from waxprep.contracts.models.model_interaction import ModelCompletion
    from waxprep.contracts.models.text_generation import ModelTextGenerationResponse
    from waxprep.relationship_discovery_infrastructure import ModelBackedDiscoveryProcessor

    old = RelationshipAssertion(
        uuid4(), uuid4(), TENANT, OWNER, RelationshipSource("older", uuid4()), CAND, NOW
    )

    class Provider:
        provider_name = "p"

        async def find_candidates(self, context, assertion, *, limit):
            return (CandidateReference(old.assertion_id, "p", "lexical", 1),)

    class Resolver:
        async def resolve_assertions(self, context, ids):
            return (old,)

    new_id = uuid4()
    run = DiscoveryRun(
        uuid4(),
        KEY,
        TENANT,
        OWNER,
        DiscoveryRunState.COMPARING,
        DiscoveryCheckpoint(DiscoveryRunState.COMPARING),
        NOW,
        NOW,
        staged_assertion_ids=(new_id,),
    )
    first = {
        "left_assertion_id": str(new_id),
        "right_assertion_id": str(old.assertion_id),
        "relationship": "extends",
        "model_confidence": 0.4,
        "rationale": "a distinct evidence-grounded relation",
    }
    second = {**first, "relationship": "qualifies"}

    class Adapter:
        def __init__(self, raw):
            self.raw = raw

        async def generate_text(self, request):
            return ModelTextGenerationResponse(text=self.raw, completion=ModelCompletion.COMPLETED)

    generator = MultiStageCandidateGenerator((Provider(),), Resolver())
    with pytest.raises(DiscoveryInfrastructureError, match="remaining run budget"):
        await ModelBackedDiscoveryProcessor(
            Adapter(json.dumps({"links": [first, second]})), generator
        ).compare_page(CTX, run, (CAND,), cursor=None, batch_index=0, max_links=1)
    duplicates = ModelBackedDiscoveryProcessor(
        Adapter(json.dumps({"links": [first, first]})), generator
    )
    output = await duplicates.compare_page(
        CTX, run, (CAND,), cursor=None, batch_index=0, max_links=2
    )
    assert len(output.links) == 1


@pytest.mark.asyncio
async def test_comparison_batches_must_target_each_staged_assertion_once() -> None:
    from waxprep.database.relationship_discovery_runs import PostgresDiscoveryRunRepository

    class DB:
        def __init__(self, session):
            self.session = session

        @asynccontextmanager
        async def authorized_transaction(self, context):
            yield self.session

    first, second, token, run_id = uuid4(), uuid4(), uuid4(), uuid4()
    item = {
        "assertion_id": str(first),
        "candidate": {
            "subject": "cells",
            "predicate": "divide",
            "object": "mitosis",
            "evidence": "cells divide",
            "model_confidence": 0.5,
        },
        "evidence": {},
        "assessment": {},
    }
    stage = [item, {**item, "assertion_id": str(second)}]

    async def save(staged, checkpoint, batch):
        row = _run_row(
            KEY, DiscoveryRunState.COMPARING, checkpoint=checkpoint, staged=staged, token=token
        ) | {"id": run_id}
        return await PostgresDiscoveryRunRepository(
            DB(_DbSession(_DbResult(row)))
        ).save_comparison_batch(CTX, run_id, batch, lease_token=token)

    with pytest.raises(DiscoveryInfrastructureError, match="more batches"):
        await save(
            [item],
            DiscoveryCheckpoint(DiscoveryRunState.COMPARING, None, 1, 1, 0),
            ComparisonBatch(1, (first,), (), None, True),
        )
    with pytest.raises(DiscoveryInfrastructureError, match="omitted its staged candidate target"):
        await save(
            stage,
            DiscoveryCheckpoint(DiscoveryRunState.COMPARING),
            ComparisonBatch(0, (second,), (), "next", False),
        )


@pytest.mark.asyncio
async def test_publication_rejects_incomplete_or_wrong_target_batches() -> None:
    from waxprep.database.relationship_discovery_runs import PostgresDiscoveryRunRepository

    class DB:
        def __init__(self, session):
            self.session = session

        @asynccontextmanager
        async def authorized_transaction(self, context):
            yield self.session

    target, token, run_id = uuid4(), uuid4(), uuid4()
    stage = {
        "assertion_id": str(target),
        "candidate": {
            "subject": "cells",
            "predicate": "divide",
            "object": "mitosis",
            "evidence": "cells divide",
            "model_confidence": 0.5,
        },
        "evidence": {},
        "assessment": {},
    }
    row = _run_row(
        KEY,
        DiscoveryRunState.READY_TO_PUBLISH,
        checkpoint=DiscoveryCheckpoint(DiscoveryRunState.READY_TO_PUBLISH, completed_batches=1),
        staged=[stage],
        token=token,
    ) | {"id": run_id}
    for batch, match in (
        ({"batch_index": 0, "complete": False, "input_assertion_ids": [str(target)]}, "incomplete"),
        (
            {"batch_index": 0, "complete": True, "input_assertion_ids": [str(uuid4())]},
            "do not prove",
        ),
    ):
        repo = PostgresDiscoveryRunRepository(
            DB(_DbSession(_DbResult(row), _DbResult(rows=[batch])))
        )
        with pytest.raises(DiscoveryInfrastructureError, match=match):
            await repo.publish_run(CTX, run_id, lease_token=token)

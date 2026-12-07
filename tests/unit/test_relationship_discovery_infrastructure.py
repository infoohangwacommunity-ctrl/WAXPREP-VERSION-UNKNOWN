from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID, uuid4

import pytest

from waxprep.relationship_discovery import (
    CrossSourceRelationshipCandidate,
    CrossSourceRelationshipLink,
    RelationshipAssertion,
    RelationshipCandidate,
    RelationshipSource,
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
    DurableDiscoveryWorker,
    EntityMatchCandidate,
    EntityMention,
    EvidenceSpan,
    EvidenceSupport,
    GraphDirection,
    GraphTraversalRequest,
    ModelExecutionProvenance,
    MultiStageCandidateGenerator,
    ResolvedSourceSnapshot,
    SourceOwnerResolverRegistry,
    SourceRevision,
    Stage37LexicalCandidateProvider,
    brier_score,
    expected_calibration_error,
    precision_recall_at_threshold,
    union_candidate_references,
)
from waxprep.retrieval import RetrievalHit, RetrievalMatchStrategy, RetrievalPage
from waxprep.security import SecurityContext

NOW = datetime(2026, 12, 6, tzinfo=UTC)


def source_text() -> str:
    return "Student understands that cells divide."


def make_revision(text: str | None = None) -> SourceRevision:
    value = source_text() if text is None else text
    return SourceRevision(
        RelationshipSource("conversation", uuid4(), "record:1"),
        "revision-1",
        sha256(value.encode()).hexdigest(),
        "conversation_record",
        occurred_at=NOW,
    )


def make_assertion(
    *, source: RelationshipSource | None = None, discovery_id: UUID | None = None
) -> RelationshipAssertion:
    actual_source = source or RelationshipSource("conversation", uuid4())
    return RelationshipAssertion(
        assertion_id=uuid4(),
        discovery_id=discovery_id or uuid4(),
        tenant_id=TENANT,
        owner_principal_id=OWNER,
        source=actual_source,
        candidate=RelationshipCandidate("cells", "divide by", "mitosis", "cells divide", 0.4),
        discovered_at=NOW,
    )


OWNER = uuid4()
TENANT = uuid4()
CONTEXT = SecurityContext(OWNER, TENANT)


def provenance() -> ModelExecutionProvenance:
    return ModelExecutionProvenance(
        pipeline_version="33b-v2",
        extraction_schema_version="2",
        prompt_version="extract-v2",
        prompt_digest="a" * 64,
        model_provider="test",
        model_profile="fake",
        model_version="1",
        correlation_id=uuid4(),
        input_tokens=100,
        output_tokens=50,
    )


def test_source_revision_digest_and_exact_evidence_offsets() -> None:
    text = source_text()
    revision = make_revision(text)
    revision.verify_text(text)
    span = EvidenceSpan.from_quote(revision, text, "cells divide")
    assert text[span.start_offset : span.end_offset] == span.quote
    assert span.revision_id == revision.revision_id
    with pytest.raises(DiscoveryInfrastructureError, match="digest"):
        revision.verify_text("corrected source")
    with pytest.raises(Exception, match="exactly"):
        EvidenceSpan.from_quote(revision, text, "cells divide", start_offset=0)


def test_evidence_span_rejects_bad_ranges_and_digest() -> None:
    with pytest.raises(ValueError, match="offsets"):
        EvidenceSpan("r1", "a" * 64, "quote", 1, 7)
    with pytest.raises(ValueError, match="SHA-256"):
        EvidenceSpan("r1", "A" * 64, "quote", 0, 5)


def test_source_revision_requires_timezone_and_sha256() -> None:
    with pytest.raises(ValueError, match="SHA-256"):
        SourceRevision(RelationshipSource("x", uuid4()), "r1", "bad", "text")
    with pytest.raises(ValueError, match="timezone"):
        SourceRevision(
            RelationshipSource("x", uuid4()),
            "r1",
            "a" * 64,
            "text",
            occurred_at=datetime(2026, 1, 1),
        )


@pytest.mark.asyncio
async def test_source_owner_registry_resolves_only_registered_systems() -> None:
    revision = make_revision()
    snapshot = ResolvedSourceSnapshot(revision, TENANT, OWNER, source_text())

    class Owner:
        async def resolve(self, context: SecurityContext, requested: SourceRevision):
            assert requested == revision
            return snapshot

    registry = SourceOwnerResolverRegistry({"conversation": Owner()})
    assert await registry.resolve(CONTEXT, revision) == snapshot
    assert (
        await registry.resolve(
            CONTEXT, SourceRevision(RelationshipSource("unknown", uuid4()), "r", "b" * 64, "text")
        )
        is None
    )


def test_resolved_source_snapshot_rejects_wrong_scope() -> None:
    snapshot = ResolvedSourceSnapshot(make_revision(), TENANT, uuid4(), source_text())
    with pytest.raises(Exception, match="scope"):
        snapshot.require_scope(CONTEXT)


def test_model_provenance_is_versioned_and_non_content() -> None:
    value = provenance()
    assert value.prompt_digest == "a" * 64
    with pytest.raises(ValueError, match="input_tokens"):
        ModelExecutionProvenance("p", "s", "v", "a" * 64, input_tokens=-1)


def test_assessment_outcomes_are_not_confidence_calibration() -> None:
    assessment = AssertionAssessment(EvidenceSupport.AMBIGUOUS, "independent_verifier", score=0.4)
    assert assessment.outcome is EvidenceSupport.AMBIGUOUS
    with pytest.raises(ValueError, match="score"):
        AssertionAssessment(EvidenceSupport.SUPPORTED, "v", score=float("nan"))


def test_discovery_run_key_pins_source_revision_pipeline_and_idempotency() -> None:
    key = DiscoveryRunKey(make_revision(), "event-1", "pipeline-1")
    assert key.revision.content_digest == sha256(source_text().encode()).hexdigest()
    with pytest.raises(ValueError, match="idempotency_key"):
        DiscoveryRunKey(key.revision, " ", "pipeline-1")


def test_run_states_expose_partial_as_not_complete() -> None:
    checkpoint = DiscoveryCheckpoint(DiscoveryRunState.PARTIAL, "cursor-1", 2, 40, 3)
    run = DiscoveryRun(
        uuid4(),
        DiscoveryRunKey(make_revision(), "event-1", "pipeline-1"),
        TENANT,
        OWNER,
        DiscoveryRunState.PARTIAL,
        checkpoint,
        NOW,
        NOW,
        error_code="invocation_page_budget",
    )
    assert not run.complete
    with pytest.raises(ValueError, match="published_at"):
        DiscoveryRun(
            uuid4(),
            run.key,
            TENANT,
            OWNER,
            DiscoveryRunState.PUBLISHED,
            DiscoveryCheckpoint(DiscoveryRunState.PUBLISHED),
            NOW,
            NOW,
        )


def test_work_budget_is_explicit_and_bounded() -> None:
    assert DiscoveryWorkBudget(max_pages=1, max_candidates=3, max_links=2).max_pages == 1
    with pytest.raises(ValueError, match="max_pages"):
        DiscoveryWorkBudget(max_pages=101)


def test_comparison_batch_binds_outputs_to_exact_inputs_and_cursor() -> None:
    new_id, old_id = uuid4(), uuid4()
    link = CrossSourceRelationshipCandidate(
        new_id, old_id, "qualifies", 0.6, rationale="one evidence-backed candidate relates them"
    )
    batch = ComparisonBatch(0, (new_id, old_id), (link,), "next", False, None)
    assert batch.links == (link,)
    with pytest.raises(ValueError, match="exact input"):
        ComparisonBatch(0, (new_id,), (link,), None, True)
    with pytest.raises(ValueError, match="requires a durable cursor"):
        ComparisonBatch(0, (new_id,), (), None, False)


class _FakeOwner:
    def __init__(self, snapshot: ResolvedSourceSnapshot) -> None:
        self.snapshot = snapshot

    async def resolve(self, context: SecurityContext, revision: SourceRevision):
        del context
        assert revision == self.snapshot.revision
        return self.snapshot


class _FakeProcessor:
    def __init__(self) -> None:
        self.comparison_cursors: list[str | None] = []
        self.candidate = RelationshipCandidate("cells", "divide by", "mitosis", "cells divide", 0.8)

    async def extract(
        self, snapshot: ResolvedSourceSnapshot, model_provenance: ModelExecutionProvenance
    ):
        assert snapshot.text == source_text()
        assert model_provenance.pipeline_version == "33b-v2"
        return (self.candidate,)

    async def compare_page(self, context, run, candidates, *, cursor, batch_index, max_links):
        self.comparison_cursors.append(cursor)
        ids = run.staged_assertion_ids
        if batch_index == 0 and cursor is None:
            return ComparisonBatch(batch_index, ids, (), "cursor-1", False, cursor)
        return ComparisonBatch(batch_index, ids, (), None, True, cursor)


class _FakeTaskSupervisor:
    def __init__(self) -> None:
        self.names: list[str] = []
        self.tasks: list[asyncio.Task] = []

    def start(self, name, coro):
        self.names.append(name)
        task = asyncio.create_task(coro, name=name)
        self.tasks.append(task)
        return task


class _FakeRunRepository:
    def __init__(self) -> None:
        self.run: DiscoveryRun | None = None
        self.candidates: tuple[RelationshipCandidate, ...] = ()
        self.batches: list[ComparisonBatch] = []
        self.counter = 0
        self.renewals = 0
        self.simulate_lease_loss = False

    async def create_or_get_run(self, context, key):
        if self.run is None:
            self.run = DiscoveryRun(
                uuid4(),
                key,
                context.tenant_id,
                context.principal_id,
                DiscoveryRunState.QUEUED,
                DiscoveryCheckpoint(DiscoveryRunState.QUEUED),
                NOW,
                NOW,
            )
        assert self.run.key == key
        return self.run

    async def claim_run(self, context, run_id, *, lease_seconds):
        if self.run.status is DiscoveryRunState.PUBLISHED or self.run.lease_token is not None:
            return None
        status = (
            DiscoveryRunState.EXTRACTING
            if self.run.status is DiscoveryRunState.QUEUED
            else DiscoveryRunState.COMPARING
        )
        self.run = replace_run(self.run, status=status, lease_token=uuid4())
        return self.run

    async def renew_run_lease(self, context, run_id, *, lease_token, lease_seconds):
        self.renewals += 1
        if self.simulate_lease_loss:
            self.run = replace_run(self.run, lease_token=uuid4())
            return False
        return self.run.lease_token == lease_token

    async def save_extraction(
        self,
        context,
        run_id,
        candidates,
        evidence_spans,
        assessments,
        model_provenance,
        *,
        lease_token,
    ):
        assert self.run.lease_token == lease_token
        self.candidates = candidates
        ids = tuple(uuid4() for _ in candidates)
        stage = (
            DiscoveryRunState.READY_TO_PUBLISH if not candidates else DiscoveryRunState.COMPARING
        )
        self.run = replace_run(
            self.run,
            status=stage,
            checkpoint=DiscoveryCheckpoint(stage),
            staged_assertion_ids=ids,
        )
        return self.run

    async def load_staged_candidates(self, context, run_id):
        return self.candidates

    async def save_comparison_batch(self, context, run_id, batch, *, lease_token):
        assert self.run.lease_token == lease_token
        self.batches.append(batch)
        self.counter += 1
        self.run = replace_run(
            self.run,
            status=DiscoveryRunState.READY_TO_PUBLISH
            if batch.complete
            else DiscoveryRunState.COMPARING,
            checkpoint=DiscoveryCheckpoint(
                DiscoveryRunState.READY_TO_PUBLISH
                if batch.complete
                else DiscoveryRunState.COMPARING,
                batch.next_cursor,
                self.counter,
                self.counter,
                0,
            ),
        )
        return self.run

    async def mark_run_partial(self, context, run_id, *, reason, lease_token):
        assert self.run.lease_token == lease_token
        self.run = replace_run(
            self.run,
            status=DiscoveryRunState.PARTIAL,
            checkpoint=DiscoveryCheckpoint(
                DiscoveryRunState.PARTIAL,
                self.run.checkpoint.comparison_cursor,
                self.run.checkpoint.completed_batches,
                self.run.checkpoint.compared_candidates,
                self.run.checkpoint.generated_links,
            ),
            error_code=reason,
            lease_token=None,
        )
        return self.run

    async def publish_run(self, context, run_id, *, lease_token):
        assert self.run.lease_token == lease_token
        self.run = replace_run(
            self.run, status=DiscoveryRunState.PUBLISHED, published_at=NOW, lease_token=None
        )
        return self.run

    async def fail_run(self, context, run_id, *, error_code, lease_token):
        if self.run.lease_token != lease_token:
            raise DiscoveryInfrastructureError("discovery run lease was lost")
        self.run = replace_run(
            self.run, status=DiscoveryRunState.FAILED, error_code=error_code, lease_token=None
        )
        return self.run

    async def release_run_lease(self, context, run_id, *, lease_token):
        if self.run.lease_token != lease_token:
            return False
        self.run = replace_run(self.run, lease_token=None)
        return True

    async def cancel_run(self, context, run_id, *, lease_token):
        if self.run.lease_token != lease_token:
            raise DiscoveryInfrastructureError("discovery run lease was lost")
        self.run = replace_run(self.run, status=DiscoveryRunState.CANCELLED, lease_token=None)
        return self.run


def replace_run(run: DiscoveryRun, **values) -> DiscoveryRun:
    fields = {
        "run_id": run.run_id,
        "key": run.key,
        "tenant_id": run.tenant_id,
        "owner_principal_id": run.owner_principal_id,
        "status": run.status,
        "checkpoint": run.checkpoint,
        "created_at": run.created_at,
        "updated_at": NOW,
        "error_code": run.error_code,
        "published_at": run.published_at,
        "staged_assertion_ids": run.staged_assertion_ids,
        "lease_token": run.lease_token,
    }
    fields.update(values)
    return DiscoveryRun(**fields)


@pytest.mark.asyncio
async def test_durable_worker_stops_at_budget_and_resumes_from_saved_cursor() -> None:
    revision = make_revision()
    snapshot = ResolvedSourceSnapshot(revision, TENANT, OWNER, source_text())
    repository = _FakeRunRepository()
    processor = _FakeProcessor()
    worker = DurableDiscoveryWorker(
        repository, _FakeOwner(snapshot), processor, task_supervisor=_FakeTaskSupervisor()
    )
    first = await worker.process(
        CONTEXT,
        DiscoveryRunKey(revision, "event-1", "33b-v2"),
        provenance(),
        budget=DiscoveryWorkBudget(max_pages=1, max_candidates=10, max_links=5),
    )
    assert first.run.status is DiscoveryRunState.PARTIAL
    assert first.run.checkpoint.comparison_cursor == "cursor-1"
    assert first.work_budget_reached
    second = await worker.process(
        CONTEXT,
        DiscoveryRunKey(revision, "event-1", "33b-v2"),
        provenance(),
        budget=DiscoveryWorkBudget(max_pages=2, max_candidates=10, max_links=5),
    )
    assert second.run.status is DiscoveryRunState.PUBLISHED
    assert processor.comparison_cursors == [None, "cursor-1"]
    assert not second.work_budget_reached


@pytest.mark.asyncio
async def test_task_cancellation_preserves_run_checkpoint_for_lease_recovery() -> None:
    revision = make_revision()
    snapshot = ResolvedSourceSnapshot(revision, TENANT, OWNER, source_text())
    repository = _FakeRunRepository()
    entered = asyncio.Event()
    release = asyncio.Event()

    class InterruptOnceProcessor(_FakeProcessor):
        extraction_calls = 0

        async def extract(self, source_snapshot, model_provenance):
            self.extraction_calls += 1
            if self.extraction_calls == 1:
                entered.set()
                await release.wait()
            return await super().extract(source_snapshot, model_provenance)

    processor = InterruptOnceProcessor()
    worker = DurableDiscoveryWorker(
        repository, _FakeOwner(snapshot), processor, task_supervisor=_FakeTaskSupervisor()
    )
    key = DiscoveryRunKey(revision, "event-retry", "33b-v2")
    task = asyncio.create_task(worker.process(CONTEXT, key, provenance()))
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert repository.run is not None
    assert repository.run.status is DiscoveryRunState.EXTRACTING
    assert repository.run.checkpoint.stage is DiscoveryRunState.QUEUED
    assert repository.run.status is not DiscoveryRunState.CANCELLED
    assert repository.run.lease_token is None

    # The idempotency key reuses the same run and the processor can immediately
    # complete from the last committed checkpoint.
    recovered = await worker.process(CONTEXT, key, provenance())
    assert recovered.run.status is DiscoveryRunState.PUBLISHED
    assert processor.extraction_calls == 2


@pytest.mark.asyncio
async def test_worker_rejects_owner_scope_or_digest_mismatch() -> None:
    revision = make_revision()
    snapshot = ResolvedSourceSnapshot(revision, TENANT, OWNER, source_text())
    worker = DurableDiscoveryWorker(
        _FakeRunRepository(),
        _FakeOwner(snapshot),
        _FakeProcessor(),
        task_supervisor=_FakeTaskSupervisor(),
    )
    with pytest.raises(DiscoveryInfrastructureError, match="scope"):
        await worker.process(
            SecurityContext(uuid4(), TENANT),
            DiscoveryRunKey(revision, "event-1", "33b-v2"),
            provenance(),
        )


def test_entity_mentions_are_anchored_and_matches_do_not_merge() -> None:
    a, b = uuid4(), uuid4()
    mention_a = EntityMention(uuid4(), a, "revision-1", "Cell division", 0, 13)
    mention_b = EntityMention(uuid4(), b, "revision-2", "Division of cells", 4, 21)
    match = EntityMatchCandidate(
        mention_a.mention_id, mention_b.mention_id, "similar wording", ("lexical",), 0.6
    )
    assert match.uncalibrated_score == 0.6
    with pytest.raises(ValueError, match="offsets"):
        EntityMention(uuid4(), a, "r1", "cell", 1, 6)


def test_candidate_union_deduplicates_without_score_comparison() -> None:
    assertion_id = uuid4()
    union = union_candidate_references((
        (CandidateReference(assertion_id, "stage37", "lexical", 1, 100.0),),
        (CandidateReference(assertion_id, "stage38", "semantic", 3, 0.03),),
    ))
    assert len(union.candidates) == 1
    assert {ref.provider for ref in union.candidates[0][1]} == {"stage37", "stage38"}
    partial = union_candidate_references((), partial_reasons=("semantic_unavailable",))
    assert not partial.complete
    with pytest.raises(ValueError, match="partial candidate sets"):
        CandidateSet((), False, ())


@pytest.mark.asyncio
async def test_candidate_provider_union_uses_rank_not_raw_score_and_owner_resolves() -> None:
    query_assertion = make_assertion()
    one, two = make_assertion(), make_assertion()

    class Provider:
        def __init__(self, name: str, values: tuple[CandidateReference, ...]) -> None:
            self.provider_name = name
            self.values = values

        async def find_candidates(self, context, assertion, *, limit):
            assert context == CONTEXT
            assert assertion == query_assertion
            return self.values[:limit]

    class Resolver:
        async def resolve_assertions(self, context, assertion_ids):
            assert context == CONTEXT
            return tuple(item for item in (one, two) if item.assertion_id in assertion_ids)

    generator = MultiStageCandidateGenerator(
        (
            Provider(
                "stage37",
                (
                    CandidateReference(one.assertion_id, "stage37", "lexical", 1, 500.0),
                    CandidateReference(two.assertion_id, "stage37", "lexical", 2, 0.001),
                ),
            ),
            Provider(
                "stage38", (CandidateReference(two.assertion_id, "stage38", "semantic", 1, 0.01),)
            ),
        ),
        Resolver(),
    )
    result = await generator.generate(CONTEXT, query_assertion)
    assert result.candidates.ordered_assertion_ids[0] == two.assertion_id
    assert (
        tuple(item.assertion_id for item in result.assertions)
        == result.candidates.ordered_assertion_ids
    )


@pytest.mark.asyncio
async def test_candidate_provider_failure_and_owner_miss_are_partial() -> None:
    query_assertion = make_assertion()
    candidate = make_assertion()

    class Provider:
        provider_name = "stage38"

        async def find_candidates(self, context, assertion, *, limit):
            return (CandidateReference(candidate.assertion_id, "stage38", "semantic", 1),)

    class Resolver:
        async def resolve_assertions(self, context, assertion_ids):
            return ()

    class FailedProvider:
        provider_name = "stage37"

        async def find_candidates(self, context, assertion, *, limit):
            raise RuntimeError("provider unavailable")

    result = await MultiStageCandidateGenerator(
        (FailedProvider(), Provider()), Resolver()
    ).generate(CONTEXT, query_assertion)
    assert not result.candidates.complete
    assert "stage37_unavailable" in result.candidates.partial_reasons
    assert "owner_resolution_incomplete" in result.candidates.partial_reasons
    assert result.assertions == ()


@pytest.mark.asyncio
async def test_stage37_candidate_adapter_uses_shared_federation_contract() -> None:
    query_assertion = make_assertion()
    target_id = uuid4()
    captured = []

    class Retrieval:
        async def search(self, context, request):
            captured.append((context, request))
            return RetrievalPage((
                RetrievalHit(
                    "relationship_discovery",
                    str(target_id),
                    None,
                    NOW,
                    RetrievalMatchStrategy.LEXICAL,
                    0.01,
                    source_rank=1,
                ),
            ))

    references = await Stage37LexicalCandidateProvider(Retrieval()).find_candidates(
        CONTEXT, query_assertion, limit=5
    )
    assert references[0].assertion_id == target_id
    assert captured[0][0] == CONTEXT
    assert captured[0][1].source_systems == ("relationship_discovery",)


def test_confidence_metrics_require_adjudicated_labels_and_allow_empty() -> None:
    labels = (ConfidenceLabel(0.9, True), ConfidenceLabel(0.2, False))
    assert brier_score(labels) == pytest.approx(0.025)
    assert expected_calibration_error(labels, bins=2) == pytest.approx(0.15)
    assert precision_recall_at_threshold(labels, threshold=0.5) == (1.0, 1.0)
    assert brier_score(()) is None
    assert expected_calibration_error(()) is None
    assert precision_recall_at_threshold((), threshold=0.5) == (None, None)


class _GraphRepository:
    def __init__(self, links: tuple[CrossSourceRelationshipLink, ...]) -> None:
        self.links = links
        self.calls: list[UUID] = []

    async def find_adjacent_links(
        self, context, assertion_id, direction, *, relationship_types, source_systems, limit
    ):
        self.calls.append(assertion_id)
        values = tuple(
            link
            for link in self.links
            if (link.left.assertion_id == assertion_id or link.right.assertion_id == assertion_id)
            and (relationship_types is None or link.relationship_kind in relationship_types)
            and direction is GraphDirection.BOTH
        )
        return AdjacentLinkPage(values[:limit], len(values) > limit)


def make_link(left: RelationshipAssertion, right: RelationshipAssertion, *, kind: str = "related"):
    return CrossSourceRelationshipLink(
        uuid4(),
        TENANT,
        OWNER,
        left,
        right,
        "related to",
        0.3,
        NOW,
        relationship_kind=kind,
        direction="undirected",
        rationale="synthetic test",
    )


@pytest.mark.asyncio
async def test_bounded_graph_returns_paths_and_detects_cycles() -> None:
    a = make_assertion()
    b = make_assertion()
    link = make_link(a, b)
    repo = _GraphRepository((link,))
    result = await BoundedRelationshipGraph(repo).traverse(
        CONTEXT,
        GraphTraversalRequest((a.assertion_id,), max_depth=3, direction=GraphDirection.BOTH),
    )
    assert result.cycles_seen == 1
    assert any(path.contains_cycle for path in result.paths)
    assert all(len(path.assertion_ids) == len(path.links) + 1 for path in result.paths)


@pytest.mark.asyncio
async def test_bounded_graph_reports_fanout_and_work_limits() -> None:
    root = make_assertion()
    links = tuple(make_link(root, make_assertion()) for _ in range(3))
    result = await BoundedRelationshipGraph(_GraphRepository(links)).traverse(
        CONTEXT,
        GraphTraversalRequest((root.assertion_id,), max_fanout=1, max_work=5),
    )
    assert not result.complete
    assert "fanout_limit" in result.partial_reasons


def test_graph_request_rejects_unbounded_values() -> None:
    with pytest.raises(ValueError, match="max_depth"):
        GraphTraversalRequest((uuid4(),), max_depth=9)
    with pytest.raises(ValueError, match="start_assertion_ids"):
        GraphTraversalRequest(())


def test_link_candidate_carries_own_rationale_and_direction() -> None:
    link = CrossSourceRelationshipCandidate(
        uuid4(), uuid4(), "contradicts", 0.2, "contradiction", "undirected", "different claims"
    )
    assert link.direction == "undirected"
    with pytest.raises(ValueError, match="direction"):
        CrossSourceRelationshipCandidate(uuid4(), uuid4(), "related", 0.2, direction="sideways")


@pytest.mark.asyncio
async def test_empty_extraction_is_published_without_comparison_batch() -> None:
    revision = make_revision()
    snapshot = ResolvedSourceSnapshot(revision, TENANT, OWNER, source_text())
    repository = _FakeRunRepository()

    class AbstainingProcessor(_FakeProcessor):
        async def extract(self, snapshot, model_provenance):
            return ()

        async def compare_page(self, *args, **kwargs):
            raise AssertionError("empty extraction must not compare a nonexistent candidate")

    outcome = await DurableDiscoveryWorker(
        repository,
        _FakeOwner(snapshot),
        AbstainingProcessor(),
        task_supervisor=_FakeTaskSupervisor(),
    ).process(
        CONTEXT,
        DiscoveryRunKey(revision, "event-empty", "33b-v2"),
        provenance(),
    )
    assert outcome.run.status is DiscoveryRunState.PUBLISHED
    assert outcome.run.staged_assertion_ids == ()
    assert repository.batches == []
    assert outcome.pages_this_invocation == 0


def test_evidence_quote_occurring_more_than_once_requires_exact_offset() -> None:
    text = "First: cells divide. Later: cells divide."
    revision = make_revision(text)
    with pytest.raises(DiscoveryInfrastructureError, match="ambiguous"):
        EvidenceSpan.from_quote(revision, text, "cells divide")
    offset = text.rindex("cells divide")
    span = EvidenceSpan.from_quote(revision, text, "cells divide", start_offset=offset)
    assert span.start_offset == offset
    assert text[span.start_offset : span.end_offset] == span.quote


@pytest.mark.asyncio
async def test_durable_worker_renews_lease_during_long_model_call() -> None:
    revision = make_revision()
    snapshot = ResolvedSourceSnapshot(revision, TENANT, OWNER, source_text())
    repository = _FakeRunRepository()

    class SlowProcessor(_FakeProcessor):
        async def extract(self, snapshot, model_provenance):
            await asyncio.sleep(0.45)
            return await super().extract(snapshot, model_provenance)

    outcome = await DurableDiscoveryWorker(
        repository,
        _FakeOwner(snapshot),
        SlowProcessor(),
        task_supervisor=_FakeTaskSupervisor(),
        lease_seconds=1,
    ).process(CONTEXT, DiscoveryRunKey(revision, "slow-event", "33b-v2"), provenance())
    assert outcome.run.status is DiscoveryRunState.PUBLISHED
    assert repository.renewals >= 1


@pytest.mark.asyncio
async def test_durable_worker_stops_before_persisting_after_fencing_token_is_replaced() -> None:
    revision = make_revision()
    snapshot = ResolvedSourceSnapshot(revision, TENANT, OWNER, source_text())
    repository = _FakeRunRepository()
    repository.simulate_lease_loss = True

    class SlowProcessor(_FakeProcessor):
        async def extract(self, snapshot, model_provenance):
            await asyncio.sleep(0.45)
            return await super().extract(snapshot, model_provenance)

    worker = DurableDiscoveryWorker(
        repository,
        _FakeOwner(snapshot),
        SlowProcessor(),
        task_supervisor=_FakeTaskSupervisor(),
        lease_seconds=1,
    )
    with pytest.raises(DiscoveryInfrastructureError, match="lease was lost"):
        await worker.process(
            CONTEXT, DiscoveryRunKey(revision, "stale-event", "33b-v2"), provenance()
        )
    assert repository.renewals >= 1
    assert repository.candidates == ()
    assert repository.batches == []


@pytest.mark.asyncio
async def test_durable_worker_starts_scoped_heartbeat_through_lifecycle_supervisor() -> None:
    revision = make_revision()
    snapshot = ResolvedSourceSnapshot(revision, TENANT, OWNER, source_text())
    repository = _FakeRunRepository()
    supervisor = _FakeTaskSupervisor()
    outcome = await DurableDiscoveryWorker(
        repository,
        _FakeOwner(snapshot),
        _FakeProcessor(),
        task_supervisor=supervisor,
    ).process(CONTEXT, DiscoveryRunKey(revision, "supervised-event", "33b-v2"), provenance())
    assert outcome.run.status is DiscoveryRunState.PUBLISHED
    assert len(supervisor.tasks) == 1
    assert supervisor.names == [f"stage33b-lease-{outcome.run.run_id}"]
    assert supervisor.tasks[0].done()


@pytest.mark.asyncio
async def test_cancellation_remains_cancellation_when_lease_release_fails() -> None:
    revision = make_revision()
    snapshot = ResolvedSourceSnapshot(revision, TENANT, OWNER, source_text())
    entered = asyncio.Event()

    class BrokenReleaseRepository(_FakeRunRepository):
        async def release_run_lease(self, context, run_id, *, lease_token):
            raise DiscoveryInfrastructureError("lease already lost")

    class BlockedProcessor(_FakeProcessor):
        async def extract(self, source_snapshot, model_provenance):
            entered.set()
            await asyncio.Event().wait()

    worker = DurableDiscoveryWorker(
        BrokenReleaseRepository(),
        _FakeOwner(snapshot),
        BlockedProcessor(),
        task_supervisor=_FakeTaskSupervisor(),
    )
    task = asyncio.create_task(
        worker.process(CONTEXT, DiscoveryRunKey(revision, "cancel-release", "33b-v2"), provenance())
    )
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

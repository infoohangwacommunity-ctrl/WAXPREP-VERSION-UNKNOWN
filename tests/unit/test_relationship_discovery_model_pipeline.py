from __future__ import annotations

import json
from datetime import UTC, datetime
from hashlib import sha256
from uuid import uuid4

import pytest

from waxprep.contracts.models.model_interaction import ModelCompletion
from waxprep.contracts.models.text_generation import ModelTextGenerationResponse
from waxprep.relationship_discovery import (
    RelationshipAssertion,
    RelationshipCandidate,
    RelationshipSource,
)
from waxprep.relationship_discovery_infrastructure import (
    CandidateReference,
    DiscoveryCheckpoint,
    DiscoveryRun,
    DiscoveryRunKey,
    DiscoveryRunState,
    EvidenceSpan,
    EvidenceSupport,
    ModelBackedDiscoveryProcessor,
    ModelBackedEvidenceVerifier,
    ModelExecutionProvenance,
    MultiStageCandidateGenerator,
    ResolvedSourceSnapshot,
    SourceRevision,
)
from waxprep.security import SecurityContext

NOW = datetime(2026, 12, 6, tzinfo=UTC)


class CapturingModelAdapter:
    """Test double for the existing generate_text adapter port."""

    name = "test-configured-model-adapter"

    def __init__(self, *responses: str) -> None:
        self.responses = list(responses)
        self.requests = []

    async def generate_text(self, request):
        self.requests.append(request)
        return ModelTextGenerationResponse(
            text=self.responses.pop(0), completion=ModelCompletion.COMPLETED
        )


def source_snapshot() -> ResolvedSourceSnapshot:
    text = "The student corrected their earlier claim: cells divide by mitosis."
    revision = SourceRevision(
        RelationshipSource("conversation_history", uuid4(), "record:1"),
        "record:1:revision:1",
        sha256(text.encode()).hexdigest(),
        "conversation_record",
        occurred_at=NOW,
    )
    return ResolvedSourceSnapshot(revision, TENANT, OWNER, text)


OWNER = uuid4()
TENANT = uuid4()
CONTEXT = SecurityContext(OWNER, TENANT)


def make_assertion(source: RelationshipSource | None = None) -> RelationshipAssertion:
    return RelationshipAssertion(
        assertion_id=uuid4(),
        discovery_id=uuid4(),
        tenant_id=TENANT,
        owner_principal_id=OWNER,
        source=source or RelationshipSource("notebook_knowledge", uuid4(), "item:1"),
        candidate=RelationshipCandidate("cells", "divide through", "mitosis", "cells divide", 0.7),
        discovered_at=NOW,
    )


def provenance() -> ModelExecutionProvenance:
    return ModelExecutionProvenance("33b-v2", "assertion-v2", "prompt-v2", "a" * 64)


@pytest.mark.asyncio
async def test_model_extraction_uses_injected_existing_adapter_and_strict_source_quote():
    snapshot = source_snapshot()
    adapter = CapturingModelAdapter(
        json.dumps({
            "assertions": [
                {
                    "subject": "cells",
                    "predicate": "divide by",
                    "object": "mitosis",
                    "evidence": "cells divide by mitosis",
                    "model_confidence": 0.7,
                    "temporal_context": "current correction",
                }
            ]
        })
    )

    # Constructor requires the composed multi-stage provider type; an empty
    # provider/resolver demonstrates no local semantic substitute is involved.
    class EmptyProvider:
        provider_name = "stage37"

        async def find_candidates(self, context, assertion, *, limit):
            return ()

    class EmptyResolver:
        async def resolve_assertions(self, context, assertion_ids):
            return ()

    generator = MultiStageCandidateGenerator((EmptyProvider(),), EmptyResolver())
    processor = ModelBackedDiscoveryProcessor(adapter, generator)
    candidates = await processor.extract(snapshot, provenance())
    assert len(candidates) == 1
    assert candidates[0].evidence == "cells divide by mitosis"
    assert "configured WaxPrep model adapter" in adapter.requests[0].system_instructions
    assert "source_text" in adapter.requests[0].input_text


@pytest.mark.asyncio
async def test_model_extraction_rejects_non_source_evidence_and_malformed_schema():
    snapshot = source_snapshot()

    class EmptyProvider:
        provider_name = "stage37"

        async def find_candidates(self, context, assertion, *, limit):
            return ()

    class EmptyResolver:
        async def resolve_assertions(self, context, assertion_ids):
            return ()

    generator = MultiStageCandidateGenerator((EmptyProvider(),), EmptyResolver())
    adapter = CapturingModelAdapter(
        json.dumps({
            "assertions": [
                {
                    "subject": "x",
                    "predicate": "means",
                    "object": "y",
                    "evidence": "invented quote",
                    "model_confidence": 0.5,
                }
            ]
        })
    )
    processor = ModelBackedDiscoveryProcessor(adapter, generator)
    with pytest.raises(Exception, match="exact source revision quote"):
        await processor.extract(snapshot, provenance())
    malformed = ModelBackedDiscoveryProcessor(
        CapturingModelAdapter('{"assertions":[{"subject":"only partial"}]}'), generator
    )
    with pytest.raises(Exception, match="strict Stage 33B extraction schema"):
        await malformed.extract(snapshot, provenance())


@pytest.mark.asyncio
async def test_model_comparison_uses_owner_resolved_stage37_candidates_and_rationale():
    snapshot = source_snapshot()
    old = make_assertion()
    new_candidate = RelationshipCandidate(
        "cells", "divide through", "mitosis", "cells divide by mitosis", 0.7
    )
    new_id, run_id = uuid4(), uuid4()

    class Provider:
        provider_name = "stage37"

        async def find_candidates(self, context, assertion, *, limit):
            assert context == CONTEXT
            assert assertion.assertion_id == new_id
            return (CandidateReference(old.assertion_id, "stage37", "lexical", 1, 0.01),)

    class Resolver:
        async def resolve_assertions(self, context, assertion_ids):
            assert assertion_ids == (old.assertion_id,)
            return (old,)

    output = {
        "links": [
            {
                "left_assertion_id": str(new_id),
                "right_assertion_id": str(old.assertion_id),
                "relationship": "the new statement corrects an earlier misconception",
                "relationship_kind": "correction",
                "direction": "directed",
                "rationale": "The older assertion names the misconception; the newer source explicitly says the student corrected it.",
                "model_confidence": 0.63,
            }
        ]
    }
    adapter = CapturingModelAdapter(json.dumps(output))
    processor = ModelBackedDiscoveryProcessor(
        adapter, MultiStageCandidateGenerator((Provider(),), Resolver())
    )
    run = DiscoveryRun(
        run_id,
        DiscoveryRunKey(snapshot.revision, "event:1", "33b-v2"),
        TENANT,
        OWNER,
        DiscoveryRunState.COMPARING,
        DiscoveryCheckpoint(DiscoveryRunState.COMPARING),
        NOW,
        NOW,
        staged_assertion_ids=(new_id,),
    )
    batch = await processor.compare_page(
        CONTEXT, run, (new_candidate,), cursor=None, batch_index=0, max_links=10
    )
    assert batch.complete
    assert batch.links[0].rationale.startswith("The older assertion")
    assert batch.links[0].relationship_kind == "correction"
    assert batch.input_assertion_ids == (new_id, old.assertion_id)
    assert "configured WaxPrep model adapter" in adapter.requests[0].system_instructions


@pytest.mark.asyncio
async def test_model_comparison_rejects_invented_ids_and_missing_rationale():
    snapshot = source_snapshot()
    old = make_assertion()
    new_id = uuid4()
    new = RelationshipCandidate("a", "means", "b", "cells divide", 0.4)

    class Provider:
        provider_name = "stage37"

        async def find_candidates(self, context, assertion, *, limit):
            return (CandidateReference(old.assertion_id, "stage37", "lexical", 1),)

    class Resolver:
        async def resolve_assertions(self, context, assertion_ids):
            return (old,)

    generator = MultiStageCandidateGenerator((Provider(),), Resolver())
    run = DiscoveryRun(
        uuid4(),
        DiscoveryRunKey(snapshot.revision, "event", "p"),
        TENANT,
        OWNER,
        DiscoveryRunState.COMPARING,
        DiscoveryCheckpoint(DiscoveryRunState.COMPARING),
        NOW,
        NOW,
        staged_assertion_ids=(new_id,),
    )
    bad_id_adapter = CapturingModelAdapter(
        json.dumps({
            "links": [
                {
                    "left_assertion_id": str(uuid4()),
                    "right_assertion_id": str(old.assertion_id),
                    "relationship": "related",
                    "rationale": "not a supplied new ID",
                    "model_confidence": 0.2,
                }
            ]
        })
    )
    with pytest.raises(Exception, match="exact comparison input"):
        await ModelBackedDiscoveryProcessor(bad_id_adapter, generator).compare_page(
            CONTEXT, run, (new,), cursor=None, batch_index=0, max_links=5
        )
    no_rationale = CapturingModelAdapter(
        json.dumps({
            "links": [
                {
                    "left_assertion_id": str(new_id),
                    "right_assertion_id": str(old.assertion_id),
                    "relationship": "related",
                    "model_confidence": 0.2,
                }
            ]
        })
    )
    with pytest.raises(Exception, match="strict relationship schema"):
        await ModelBackedDiscoveryProcessor(no_rationale, generator).compare_page(
            CONTEXT, run, (new,), cursor=None, batch_index=0, max_links=5
        )


@pytest.mark.asyncio
async def test_model_evidence_verifier_uses_existing_model_route_and_marks_independence_honestly():
    snapshot = source_snapshot()
    candidate = RelationshipCandidate(
        "cells", "divide by", "mitosis", "cells divide by mitosis", 0.7
    )
    span = EvidenceSpan.from_quote(snapshot.revision, snapshot.text, candidate.evidence)
    adapter = CapturingModelAdapter(
        json.dumps({
            "outcome": "partial",
            "rationale": "The sentence supports the process but surrounding context notes a correction.",
            "uncalibrated_score": 0.58,
        })
    )
    assessment = await ModelBackedEvidenceVerifier(adapter, "same-route-v1").assess(
        CONTEXT, snapshot, candidate, span
    )
    assert assessment.outcome is EvidenceSupport.PARTIAL
    assert assessment.method.endswith("unconfirmed_independence")
    assert "configured existing WaxPrep model adapter" in adapter.requests[0].system_instructions


@pytest.mark.asyncio
async def test_model_comparison_excludes_assertions_from_same_source_before_model_call():
    snapshot = source_snapshot()
    same_source = make_assertion(snapshot.revision.source)
    new_id = uuid4()
    candidate = RelationshipCandidate("cells", "divide by", "mitosis", "cells divide", 0.4)

    class Provider:
        provider_name = "stage37"

        async def find_candidates(self, context, assertion, *, limit):
            return (CandidateReference(same_source.assertion_id, "stage37", "lexical", 1),)

    class Resolver:
        async def resolve_assertions(self, context, assertion_ids):
            return (same_source,)

    adapter = CapturingModelAdapter('{"links":[]}')
    run = DiscoveryRun(
        uuid4(),
        DiscoveryRunKey(snapshot.revision, "event", "p"),
        TENANT,
        OWNER,
        DiscoveryRunState.COMPARING,
        DiscoveryCheckpoint(DiscoveryRunState.COMPARING),
        NOW,
        NOW,
        staged_assertion_ids=(new_id,),
    )
    batch = await ModelBackedDiscoveryProcessor(
        adapter, MultiStageCandidateGenerator((Provider(),), Resolver())
    ).compare_page(CONTEXT, run, (candidate,), cursor=None, batch_index=0, max_links=5)
    assert batch.complete
    assert batch.input_assertion_ids == (new_id,)
    assert batch.links == ()
    assert adapter.requests == []


@pytest.mark.asyncio
async def test_model_extraction_anchors_duplicate_quote_at_validated_offset():
    quote = "cells divide"
    repeated_text = f"Earlier {quote}; later {quote}."
    revision = SourceRevision(
        RelationshipSource("conversation_history", uuid4(), "record:repeated"),
        "revision:repeated",
        sha256(repeated_text.encode()).hexdigest(),
        "conversation_record",
    )
    repeated = ResolvedSourceSnapshot(revision, TENANT, OWNER, repeated_text)
    position = repeated_text.rindex(quote)

    class EmptyProvider:
        provider_name = "stage37"

        async def find_candidates(self, context, assertion, *, limit):
            return ()

    class EmptyResolver:
        async def resolve_assertions(self, context, assertion_ids):
            return ()

    adapter = CapturingModelAdapter(
        json.dumps({
            "assertions": [
                {
                    "subject": "cells",
                    "predicate": "divide",
                    "object": "mitosis",
                    "evidence": quote,
                    "evidence_start_offset": position,
                    "model_confidence": 0.5,
                }
            ]
        })
    )
    extracted = await ModelBackedDiscoveryProcessor(
        adapter, MultiStageCandidateGenerator((EmptyProvider(),), EmptyResolver())
    ).extract(repeated, provenance())
    assert extracted[0].evidence_start_offset == position
    span = EvidenceSpan.from_quote(
        repeated.revision,
        repeated.text,
        extracted[0].evidence,
        start_offset=extracted[0].evidence_start_offset,
    )
    assert span.start_offset == position

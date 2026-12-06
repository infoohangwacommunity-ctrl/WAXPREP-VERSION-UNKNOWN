"""Stage 36 Notebook knowledge claims: uncertainty, evidence and bounded CI reads."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from waxprep.context.intelligence import (
    Evidence,
    EvidenceKind,
    InvestigationRequest,
    PlanRejectedError,
)
from waxprep.context.notebook_sources import RelationshipDiscoveryNotebookVerifier
from waxprep.context.source_capabilities import (
    NotebookKnowledgeArguments,
    NotebookKnowledgeCapability,
)
from waxprep.notebook import NotebookSourceReference
from waxprep.notebook_knowledge import (
    KnowledgeClaimStance,
    KnowledgeClaimState,
    KnowledgeDecisionActor,
    KnowledgeEvidenceRole,
    NotebookKnowledgeClaim,
    NotebookKnowledgeClaimPage,
    NotebookKnowledgeCurator,
    NotebookKnowledgeEvidence,
    NotebookKnowledgeEvidenceError,
    allowed_claim_transition,
)
from waxprep.relationship_discovery import (
    RelationshipAssertion,
    RelationshipCandidate,
    RelationshipSource,
)
from waxprep.security import SecurityContext

NOW = datetime(2026, 12, 6, 8, tzinfo=UTC)


def make_claim(**overrides: object) -> NotebookKnowledgeClaim:
    source_ref = NotebookSourceReference("conversation_history", str(uuid4()), "record:1", NOW)
    fields: dict[str, object] = {
        "claim_id": uuid4(),
        "subject_item_id": uuid4(),
        "predicate": "may help explain",
        "object_item_id": uuid4(),
        "stance": KnowledgeClaimStance.UNCERTAIN,
        "state": KnowledgeClaimState.CANDIDATE,
        "evidence": (
            NotebookKnowledgeEvidence(
                source_ref,
                "These concepts were explicitly discussed together.",
                KnowledgeEvidenceRole.CONTEXTUALIZES_RELATIONSHIP,
            ),
        ),
        "recorded_at": NOW,
        "subject_label": "unfamiliar concept A",
        "object_label": "unfamiliar concept B",
        "subject_notebook_entry_id": uuid4(),
        "object_notebook_entry_id": uuid4(),
    }
    fields.update(overrides)
    return NotebookKnowledgeClaim(**fields)  # type: ignore[arg-type]


def test_claim_contract_preserves_open_vocabulary_and_distinguishes_unknown_from_denial():
    claim = make_claim(
        predicate="is conditionally related to", stance=KnowledgeClaimStance.UNCERTAIN
    )
    assert claim.predicate == "is conditionally related to"
    assert claim.state is KnowledgeClaimState.CANDIDATE
    assert claim.stance is KnowledgeClaimStance.UNCERTAIN
    assert claim.evidence[0].role is KnowledgeEvidenceRole.CONTEXTUALIZES_RELATIONSHIP
    assert KnowledgeClaimStance.DENIES is not KnowledgeClaimStance.UNCERTAIN
    with pytest.raises(NotebookKnowledgeEvidenceError, match="requires its own evidence"):
        make_claim(evidence=())
    with pytest.raises(ValueError, match="valid_until"):
        make_claim(valid_from=NOW, valid_until=NOW)
    with pytest.raises(ValueError, match="confidence_uncalibrated"):
        make_claim(confidence_uncalibrated=float("nan"))
    with pytest.raises(ValueError, match="recorded_at"):
        make_claim(recorded_at=None)
    with pytest.raises(TypeError, match="stance"):
        make_claim(stance="guess")
    with pytest.raises(ValueError, match="revision"):
        make_claim(revision=True)
    with pytest.raises(ValueError, match="unique"):
        duplicated_evidence = make_claim().evidence[0]
        make_claim(evidence=(duplicated_evidence, duplicated_evidence))
    with pytest.raises(ValueError, match="timezone-aware"):
        make_claim(observed_at=datetime(2026, 1, 1))


def test_decision_and_claim_page_contracts_require_auditable_cursor_shapes():
    claim = make_claim()
    from waxprep.notebook_knowledge import NotebookKnowledgeDecision

    with pytest.raises(ValueError, match="must change"):
        NotebookKnowledgeDecision(
            decision_id=uuid4(),
            claim_id=claim.claim_id,
            revision=2,
            previous_state=KnowledgeClaimState.CANDIDATE,
            new_state=KnowledgeClaimState.CANDIDATE,
            actor=KnowledgeDecisionActor.CURATOR,
            rationale="No transition.",
            created_at=NOW,
        )
    with pytest.raises(ValueError, match="both be present"):
        NotebookKnowledgeClaimPage((claim,), NOW, None)
    with pytest.raises(ValueError, match="non-empty claim page"):
        NotebookKnowledgeClaimPage((), NOW, uuid4())
    with pytest.raises(ValueError, match="last claim"):
        NotebookKnowledgeClaimPage((claim,), NOW, uuid4())
    assert (
        NotebookKnowledgeClaimPage((claim,), claim.recorded_at, claim.claim_id).next_before_claim_id
        == claim.claim_id
    )


def test_curator_transitions_are_explicit_and_terminal_history_is_not_rewritten():
    assert allowed_claim_transition(KnowledgeClaimState.CANDIDATE, KnowledgeClaimState.RETAINED)
    assert allowed_claim_transition(KnowledgeClaimState.RETAINED, KnowledgeClaimState.DISPUTED)
    assert allowed_claim_transition(KnowledgeClaimState.DISPUTED, KnowledgeClaimState.RETRACTED)
    assert not allowed_claim_transition(
        KnowledgeClaimState.SUPERSEDED, KnowledgeClaimState.RETAINED
    )
    assert not allowed_claim_transition(
        KnowledgeClaimState.RETRACTED, KnowledgeClaimState.CANDIDATE
    )


@pytest.mark.asyncio
async def test_relationship_source_verifier_checks_owner_scoped_id_locator_time_and_excerpt():
    context = SecurityContext(uuid4(), uuid4())
    assertion_id = uuid4()
    assertion = RelationshipAssertion(
        assertion_id=assertion_id,
        discovery_id=uuid4(),
        tenant_id=context.tenant_id,
        owner_principal_id=context.principal_id,
        source=RelationshipSource("conversation_history", uuid4(), "record:1"),
        candidate=RelationshipCandidate(
            "student",
            "explicitly connected",
            "concepts",
            "The student connected these ideas in the original record.",
            0.6,
        ),
        discovered_at=NOW,
    )

    class Reader:
        def __init__(self):
            self.calls = []

        async def get_assertion_by_id(self, actual_context, actual_id):
            self.calls.append((actual_context, actual_id))
            return assertion if actual_context == context and actual_id == assertion_id else None

    reader = Reader()
    verifier = RelationshipDiscoveryNotebookVerifier(reader)
    evidence = NotebookKnowledgeEvidence(
        NotebookSourceReference(
            "relationship_discovery", str(assertion_id), f"assertion:{assertion_id}", NOW
        ),
        "connected these ideas",
    )
    assert await verifier.verify_evidence(context, evidence)
    assert reader.calls == [(context, assertion_id)]
    assert not await verifier.verify_evidence(
        context,
        NotebookKnowledgeEvidence(evidence.source_reference, "unsupported quote"),
    )
    assert not await verifier.verify_evidence(
        context,
        NotebookKnowledgeEvidence(
            NotebookSourceReference(
                "relationship_discovery", str(assertion_id), "assertion:wrong", NOW
            ),
            "connected",
        ),
    )
    assert not await verifier.verify_evidence(SecurityContext(uuid4(), context.tenant_id), evidence)


@pytest.mark.asyncio
async def test_curator_requires_source_owner_verification_before_persisting_claim():
    context = SecurityContext(uuid4(), uuid4())

    class Repository:
        def __init__(self):
            self.claim = None

        async def create_item(self, *args, **kwargs):
            raise NotImplementedError

        async def propose_claim(self, actual_context, *, claim):
            self.claim = claim
            return claim

        async def decide_claim(self, *args, **kwargs):
            raise NotImplementedError

    class Verifier:
        def __init__(self, valid):
            self.valid = valid
            self.calls = []

        async def verify_evidence(self, actual_context, evidence):
            self.calls.append((actual_context, evidence))
            return self.valid

    repository = Repository()
    verifier = Verifier(False)
    curator = NotebookKnowledgeCurator(repository, verifier)
    item_a, item_b = uuid4(), uuid4()
    source_evidence = make_claim().evidence
    with pytest.raises(NotebookKnowledgeEvidenceError, match="not verified"):
        await curator.propose_claim(
            context,
            subject_item_id=item_a,
            predicate="might relate to",
            object_item_id=item_b,
            stance=KnowledgeClaimStance.UNCERTAIN,
            evidence=source_evidence,
        )
    assert repository.claim is None
    verifier.valid = True
    saved = await curator.propose_claim(
        context,
        subject_item_id=item_a,
        predicate="might relate to",
        object_item_id=item_b,
        stance=KnowledgeClaimStance.UNCERTAIN,
        evidence=source_evidence,
    )
    assert saved.state is KnowledgeClaimState.CANDIDATE
    assert saved.claim_id == repository.claim.claim_id


@pytest.mark.asyncio
async def test_ci_neighborhood_is_one_hop_grounded_in_prior_notebook_entry_evidence():
    context = SecurityContext(uuid4(), uuid4())
    entry_id = uuid4()
    claim = make_claim(
        subject_notebook_entry_id=entry_id,
        object_notebook_entry_id=uuid4(),
        state=KnowledgeClaimState.DISPUTED,
    )

    class Repository:
        def __init__(self):
            self.calls = []

        async def find_neighborhood(self, actual_context, ids, **kwargs):
            self.calls.append((actual_context, ids, kwargs))
            return NotebookKnowledgeClaimPage((claim,))

    repository = Repository()
    capability = NotebookKnowledgeCapability(repository)
    request = InvestigationRequest(task="How are these ideas connected?")
    args = NotebookKnowledgeArguments(notebook_entry_ids=(entry_id,), limit=5)
    with pytest.raises(PlanRejectedError, match="earlier Notebook evidence"):
        capability.validate_context(args, request, ())
    anchor = Evidence(
        evidence_id="student-notebook-entry:known",
        source_system="student_notebook",
        source_id=str(entry_id),
        kind=EvidenceKind.NOTEBOOK_ENTRY,
        content="entry text",
        retrieved_at=NOW.isoformat(),
        metadata={"entry_id": str(entry_id)},
    )
    capability.validate_context(args, request, (anchor,))
    result = await capability.execute(context, args)
    assert repository.calls == [(context, (entry_id,), {"limit": 5})]
    assert result.evidence[0].kind is EvidenceKind.NOTEBOOK_KNOWLEDGE
    assert "disputed" in result.evidence[0].content
    assert "not verified truth" in result.evidence[0].content
    with pytest.raises(PlanRejectedError, match="continuation cursor is required"):
        capability.validate_context(
            args,
            request,
            (
                anchor,
                Evidence(
                    evidence_id="cursor",
                    source_system="student_notebook",
                    source_id="c",
                    kind=EvidenceKind.METADATA,
                    content="cursor",
                    retrieved_at=NOW.isoformat(),
                    metadata={"next_before_recorded_at": NOW.isoformat()},
                ),
            ),
        )

"""Search hits resolve only through their original owner ports."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from waxprep.context.intelligence import (
    Evidence,
    EvidenceKind,
    InvestigationRequest,
    PlanRejectedError,
)
from waxprep.context.source_capabilities import (
    AssertionResolutionArguments,
    AssertionResolutionCapability,
    KnowledgeClaimResolutionArguments,
    KnowledgeClaimResolutionCapability,
    NotebookRevisionResolutionArguments,
    NotebookRevisionResolutionCapability,
)
from waxprep.notebook import (
    NotebookEntryKind,
    NotebookRevision,
    NotebookSourceReference,
)
from waxprep.notebook_knowledge import (
    KnowledgeClaimStance,
    KnowledgeClaimState,
    KnowledgeEvidenceRole,
    NotebookKnowledgeClaim,
    NotebookKnowledgeEvidence,
)
from waxprep.relationship_discovery import (
    RelationshipAssertion,
    RelationshipCandidate,
    RelationshipSource,
)
from waxprep.security import SecurityContext

NOW = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)
REQUEST = InvestigationRequest(task="inspect search result")


def search_evidence(source_system: str, source_id: str) -> Evidence:
    return Evidence(
        evidence_id=f"search:{source_system}:{source_id}",
        source_system=source_system,
        source_id=source_id,
        kind=EvidenceKind.SEARCH_RESULT,
        content="retrieval reference only",
        retrieved_at=NOW.isoformat(),
    )


class AssertionRepository:
    def __init__(self, value: RelationshipAssertion | None) -> None:
        self.value = value
        self.calls = []

    async def get_assertion_by_id(self, context, assertion_id):
        self.calls.append((context, assertion_id))
        return self.value


class NotebookRepository:
    def __init__(self, value: NotebookRevision | None) -> None:
        self.value = value
        self.calls = []

    async def get_revision_by_id(self, context, revision_id):
        self.calls.append((context, revision_id))
        return self.value


class KnowledgeRepository:
    def __init__(self, value: NotebookKnowledgeClaim | None) -> None:
        self.value = value
        self.calls = []

    async def get_claim_by_id(self, context, claim_id):
        self.calls.append((context, claim_id))
        return self.value


def assertion(context: SecurityContext) -> RelationshipAssertion:
    return RelationshipAssertion(
        assertion_id=uuid4(),
        discovery_id=uuid4(),
        tenant_id=context.tenant_id,
        owner_principal_id=context.principal_id,
        source=RelationshipSource("conversation_history", uuid4(), "record:2"),
        candidate=RelationshipCandidate(
            subject="learner",
            predicate="is exploring",
            object="cellular respiration",
            evidence="I am learning the process.",
            model_confidence=0.8,
            temporal_context="earlier this week",
        ),
        discovered_at=NOW,
    )


def revision() -> NotebookRevision:
    return NotebookRevision(
        revision_id=uuid4(),
        entry_id=uuid4(),
        revision_number=2,
        kind=NotebookEntryKind.OBSERVATION,
        title="Open vocabulary entry",
        content="A source-backed notebook revision.",
        source_references=(NotebookSourceReference("conversation_history", str(uuid4())),),
        created_at=NOW,
        observed_at=NOW,
    )


def claim() -> NotebookKnowledgeClaim:
    return NotebookKnowledgeClaim(
        claim_id=uuid4(),
        subject_item_id=uuid4(),
        predicate="may be related to",
        object_item_id=uuid4(),
        stance=KnowledgeClaimStance.UNCERTAIN,
        state=KnowledgeClaimState.CANDIDATE,
        evidence=(
            NotebookKnowledgeEvidence(
                NotebookSourceReference("conversation_history", str(uuid4())),
                "An uncertain, source-linked excerpt.",
                KnowledgeEvidenceRole.CONTEXTUALIZES_RELATIONSHIP,
            ),
        ),
        recorded_at=NOW,
        revision=3,
        observed_at=NOW,
        subject_label="photosynthesis",
        object_label="cellular respiration",
    )


def test_assertion_resolution_requires_search_grounding_and_preserves_uncertainty() -> None:
    context = SecurityContext(uuid4(), uuid4())
    item = assertion(context)
    repository = AssertionRepository(item)
    capability = AssertionResolutionCapability(repository)  # type: ignore[arg-type]
    args = AssertionResolutionArguments(assertion_id=item.assertion_id)
    grounded = search_evidence("relationship_discovery", str(item.assertion_id))
    capability.validate_context(args, REQUEST, (grounded,))
    with pytest.raises(PlanRejectedError, match="assertion-resolution arguments"):
        capability.validate_context(object(), REQUEST, (grounded,))  # type: ignore[arg-type]
    with pytest.raises(PlanRejectedError, match="earlier retrieval evidence"):
        capability.validate_context(args, REQUEST, ())
    result = asyncio.run(capability.execute(context, args))
    assert repository.calls == [(context, item.assertion_id)]
    evidence = result.evidence[0]
    assert evidence.kind is EvidenceKind.DERIVED_CANDIDATE
    assert "Unverified relationship candidate" in evidence.content
    assert evidence.metadata["candidate_not_truth"] == "true"
    repository.value = replace(item, candidate=replace(item.candidate, temporal_context=None))
    assert (
        "Temporal context" not in asyncio.run(capability.execute(context, args)).evidence[0].content
    )
    repository.value = None
    assert asyncio.run(capability.execute(context, args)).evidence == ()
    with pytest.raises(TypeError, match="AssertionResolutionArguments"):
        asyncio.run(capability.execute(context, object()))  # type: ignore[arg-type]


def test_notebook_revision_resolution_returns_the_exact_owner_revision() -> None:
    context = SecurityContext(uuid4(), uuid4())
    item = revision()
    repository = NotebookRepository(item)
    capability = NotebookRevisionResolutionCapability(repository)  # type: ignore[arg-type]
    args = NotebookRevisionResolutionArguments(revision_id=item.revision_id)
    capability.validate_context(
        args, REQUEST, (search_evidence("student_notebook_revision", str(item.revision_id)),)
    )
    evidence = asyncio.run(capability.execute(context, args)).evidence[0]
    with pytest.raises(PlanRejectedError, match="Notebook revision-resolution arguments"):
        capability.validate_context(
            object(),
            REQUEST,
            (search_evidence("student_notebook_revision", str(item.revision_id)),),
        )  # type: ignore[arg-type]
    assert repository.calls == [(context, item.revision_id)]
    assert evidence.kind is EvidenceKind.NOTEBOOK_ENTRY
    assert evidence.source_locator.endswith(f"revision:{item.revision_number}")
    assert evidence.metadata["observed_at"] == NOW.isoformat()
    repository.value = None
    assert asyncio.run(capability.execute(context, args)).notes
    with pytest.raises(PlanRejectedError, match="earlier retrieval evidence"):
        capability.validate_context(
            args, REQUEST, (search_evidence("conversation_history", str(item.revision_id)),)
        )
    with pytest.raises(TypeError, match="NotebookRevisionResolutionArguments"):
        asyncio.run(capability.execute(context, object()))  # type: ignore[arg-type]


def test_knowledge_claim_resolution_preserves_state_stance_and_times() -> None:
    context = SecurityContext(uuid4(), uuid4())
    item = claim()
    repository = KnowledgeRepository(item)
    capability = KnowledgeClaimResolutionCapability(repository)  # type: ignore[arg-type]
    args = KnowledgeClaimResolutionArguments(claim_id=item.claim_id)
    capability.validate_context(
        args, REQUEST, (search_evidence("student_notebook_knowledge", str(item.claim_id)),)
    )
    evidence = asyncio.run(capability.execute(context, args)).evidence[0]
    with pytest.raises(PlanRejectedError, match="knowledge-claim resolution arguments"):
        capability.validate_context(
            object(), REQUEST, (search_evidence("student_notebook_knowledge", str(item.claim_id)),)
        )  # type: ignore[arg-type]
    assert repository.calls == [(context, item.claim_id)]
    assert evidence.kind is EvidenceKind.DERIVED_CANDIDATE
    assert "stance=uncertain" in evidence.content
    assert "state=candidate" in evidence.content
    assert evidence.metadata["candidate_not_truth"] == "true"
    assert evidence.metadata["observed_at"] == NOW.isoformat()
    repository.value = None
    assert asyncio.run(capability.execute(context, args)).notes
    with pytest.raises(PlanRejectedError, match="earlier retrieval evidence"):
        capability.validate_context(args, REQUEST, ())
    with pytest.raises(TypeError, match="KnowledgeClaimResolutionArguments"):
        asyncio.run(capability.execute(context, object()))  # type: ignore[arg-type]

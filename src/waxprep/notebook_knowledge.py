"""Provider-neutral Stage 36 evidence-linked Notebook knowledge relationships.

This module models source-specific claims, not canonical truths. Concepts and
relationship labels stay open vocabulary; identity and truth are never inferred
from label equality, endpoint evidence, or a model confidence value.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID, uuid4

from waxprep.notebook import NotebookSourceReference
from waxprep.security import SecurityContext


class NotebookKnowledgeError(Exception):
    """Base error for Notebook knowledge relationship operations."""


class NotebookKnowledgeEvidenceError(NotebookKnowledgeError):
    """A knowledge claim lacks independently verifiable relation evidence."""


class NotebookKnowledgeConflictError(NotebookKnowledgeError):
    """A claim changed or a requested lifecycle transition is invalid."""


class KnowledgeClaimStance(StrEnum):
    """What an identified source-specific claim says about its proposition."""

    ASSERTS = "asserts"
    DENIES = "denies"
    UNCERTAIN = "uncertain"


class KnowledgeClaimState(StrEnum):
    """Curation state, deliberately distinct from proposition truth."""

    CANDIDATE = "candidate"
    RETAINED = "retained"
    DISPUTED = "disputed"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"
    RETRACTED = "retracted"


class KnowledgeEvidenceRole(StrEnum):
    """How a source excerpt bears on this relationship claim itself."""

    SUPPORTS_RELATIONSHIP = "supports_relationship"
    CONTRADICTS_RELATIONSHIP = "contradicts_relationship"
    CONTEXTUALIZES_RELATIONSHIP = "contextualizes_relationship"


class KnowledgeDecisionActor(StrEnum):
    """Who initiated a recorded curation decision."""

    SYSTEM = "system"
    CURATOR = "curator"


@dataclass(frozen=True, slots=True)
class NotebookKnowledgeItem:
    """An open-vocabulary reference used as a claim endpoint, not identity."""

    item_id: UUID
    notebook_entry_id: UUID
    label: str
    item_kind: str
    created_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.item_id, UUID) or not isinstance(self.notebook_entry_id, UUID):
            raise TypeError("knowledge item and Notebook entry IDs must be UUIDs")
        _require_text(self.label, "label", 500)
        _require_text(self.item_kind, "item_kind", 128)
        _require_aware(self.created_at, "created_at")


@dataclass(frozen=True, slots=True)
class NotebookKnowledgeEvidence:
    """Evidence attached to the relationship proposition, not merely its ends."""

    source_reference: NotebookSourceReference
    excerpt: str
    role: KnowledgeEvidenceRole = KnowledgeEvidenceRole.SUPPORTS_RELATIONSHIP

    def __post_init__(self) -> None:
        if not isinstance(self.source_reference, NotebookSourceReference):
            raise TypeError("source_reference must be a NotebookSourceReference")
        _require_text(self.excerpt, "excerpt", 8000)
        if not isinstance(self.role, KnowledgeEvidenceRole):
            raise TypeError("role must be a KnowledgeEvidenceRole")


@dataclass(frozen=True, slots=True)
class NotebookKnowledgeClaim:
    """First-class, revisable relationship proposition with its own evidence."""

    claim_id: UUID
    subject_item_id: UUID
    predicate: str
    object_item_id: UUID
    stance: KnowledgeClaimStance
    state: KnowledgeClaimState
    evidence: tuple[NotebookKnowledgeEvidence, ...]
    recorded_at: datetime
    revision: int = 1
    observed_at: datetime | None = None
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    supersedes_claim_id: UUID | None = None
    confidence_uncalibrated: float | None = None
    subject_label: str = ""
    object_label: str = ""
    subject_notebook_entry_id: UUID | None = None
    object_notebook_entry_id: UUID | None = None

    def __post_init__(self) -> None:
        for name in ("claim_id", "subject_item_id", "object_item_id"):
            if not isinstance(getattr(self, name), UUID):
                raise TypeError(f"{name} must be a UUID")
        if self.supersedes_claim_id is not None and not isinstance(self.supersedes_claim_id, UUID):
            raise TypeError("supersedes_claim_id must be a UUID or None")
        if not isinstance(self.subject_label, str) or not isinstance(self.object_label, str):
            raise TypeError("endpoint labels must be text")
        for name in ("subject_notebook_entry_id", "object_notebook_entry_id"):
            value = getattr(self, name)
            if value is not None and not isinstance(value, UUID):
                raise TypeError(f"{name} must be a UUID or None")
        _require_text(self.predicate, "predicate", 500)
        if not isinstance(self.stance, KnowledgeClaimStance):
            raise TypeError("stance must be a KnowledgeClaimStance")
        if not isinstance(self.state, KnowledgeClaimState):
            raise TypeError("state must be a KnowledgeClaimState")
        if (
            isinstance(self.revision, bool)
            or not isinstance(self.revision, int)
            or self.revision < 1
        ):
            raise ValueError("revision must be a positive integer")
        if not isinstance(self.evidence, tuple) or not self.evidence:
            raise NotebookKnowledgeEvidenceError(
                "every relationship claim requires its own evidence"
            )
        if len(self.evidence) > 20:
            raise ValueError("a relationship claim may attach at most 20 evidence items")
        if not all(isinstance(item, NotebookKnowledgeEvidence) for item in self.evidence):
            raise TypeError("evidence must contain NotebookKnowledgeEvidence values")
        if len(set(self.evidence)) != len(self.evidence):
            raise ValueError("claim evidence must be unique")
        _require_aware(self.recorded_at, "recorded_at")
        for name in ("observed_at", "valid_from", "valid_until"):
            value = getattr(self, name)
            if value is not None:
                _require_aware(value, name)
        if self.valid_from is not None and self.valid_until is not None:
            if self.valid_until <= self.valid_from:
                raise ValueError("valid_until must be later than valid_from")
        score = self.confidence_uncalibrated
        if score is not None and (
            isinstance(score, bool)
            or not isinstance(score, (int, float))
            or not math.isfinite(score)
            or not 0.0 <= score <= 1.0
        ):
            raise ValueError("confidence_uncalibrated must be finite and between 0 and 1")


@dataclass(frozen=True, slots=True)
class NotebookKnowledgeDecision:
    """Append-only decision event; retained does not mean true or verified."""

    decision_id: UUID
    claim_id: UUID
    revision: int
    previous_state: KnowledgeClaimState
    new_state: KnowledgeClaimState
    actor: KnowledgeDecisionActor
    rationale: str
    created_at: datetime

    def __post_init__(self) -> None:
        if not isinstance(self.decision_id, UUID) or not isinstance(self.claim_id, UUID):
            raise TypeError("decision and claim IDs must be UUIDs")
        if (
            isinstance(self.revision, bool)
            or not isinstance(self.revision, int)
            or self.revision < 1
        ):
            raise ValueError("revision must be a positive integer")
        if not isinstance(self.previous_state, KnowledgeClaimState):
            raise TypeError("previous_state must be a KnowledgeClaimState")
        if not isinstance(self.new_state, KnowledgeClaimState):
            raise TypeError("new_state must be a KnowledgeClaimState")
        if self.previous_state is self.new_state:
            raise ValueError("a decision must change the claim state")
        if not isinstance(self.actor, KnowledgeDecisionActor):
            raise TypeError("actor must be a KnowledgeDecisionActor")
        _require_text(self.rationale, "rationale", 4000)
        _require_aware(self.created_at, "created_at")


@dataclass(frozen=True, slots=True)
class NotebookKnowledgeClaimPage:
    """Stable bounded page of in-scope claims adjacent to known item IDs."""

    claims: tuple[NotebookKnowledgeClaim, ...]
    next_before_recorded_at: datetime | None = None
    next_before_claim_id: UUID | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.claims, tuple) or not all(
            isinstance(item, NotebookKnowledgeClaim) for item in self.claims
        ):
            raise TypeError("claims must be a tuple of NotebookKnowledgeClaim values")
        if (self.next_before_recorded_at is None) != (self.next_before_claim_id is None):
            raise ValueError("claim cursor fields must both be present or absent")
        if self.next_before_recorded_at is not None:
            _require_aware(self.next_before_recorded_at, "next_before_recorded_at")
        if self.next_before_claim_id is not None and not isinstance(
            self.next_before_claim_id, UUID
        ):
            raise TypeError("next_before_claim_id must be a UUID")
        if self.next_before_claim_id is not None:
            if not self.claims:
                raise ValueError("a continuation cursor requires a non-empty claim page")
            last = self.claims[-1]
            if (last.recorded_at, last.claim_id) != (
                self.next_before_recorded_at,
                self.next_before_claim_id,
            ):
                raise ValueError("claim cursor must identify the page's last claim")


class NotebookKnowledgeEvidenceVerifier(Protocol):
    """Source-owner verifier; proves record/excerpt identity, never semantic truth."""

    async def verify_evidence(
        self, context: SecurityContext, evidence: NotebookKnowledgeEvidence
    ) -> bool: ...


class NotebookKnowledgeRepository(Protocol):
    """Owner-scoped persistence port for Notebook knowledge claims."""

    async def create_item(
        self,
        context: SecurityContext,
        *,
        item_id: UUID,
        notebook_entry_id: UUID,
        label: str,
        item_kind: str,
    ) -> NotebookKnowledgeItem: ...

    async def propose_claim(
        self,
        context: SecurityContext,
        *,
        claim: NotebookKnowledgeClaim,
    ) -> NotebookKnowledgeClaim: ...

    async def decide_claim(
        self,
        context: SecurityContext,
        *,
        claim_id: UUID,
        expected_revision: int,
        new_state: KnowledgeClaimState,
        actor: KnowledgeDecisionActor,
        rationale: str,
        operation_id: UUID,
    ) -> tuple[NotebookKnowledgeClaim, NotebookKnowledgeDecision]: ...

    async def get_claim_by_id(
        self, context: SecurityContext, claim_id: UUID
    ) -> NotebookKnowledgeClaim | None: ...

    async def find_neighborhood(
        self,
        context: SecurityContext,
        notebook_entry_ids: tuple[UUID, ...],
        *,
        limit: int = 20,
        before_recorded_at: datetime | None = None,
        before_claim_id: UUID | None = None,
    ) -> NotebookKnowledgeClaimPage: ...


def allowed_claim_transition(previous: KnowledgeClaimState, current: KnowledgeClaimState) -> bool:
    """Return whether a recorded curation decision may make this transition."""
    transitions = {
        KnowledgeClaimState.CANDIDATE: {
            KnowledgeClaimState.RETAINED,
            KnowledgeClaimState.DISPUTED,
            KnowledgeClaimState.REJECTED,
            KnowledgeClaimState.RETRACTED,
        },
        KnowledgeClaimState.RETAINED: {
            KnowledgeClaimState.DISPUTED,
            KnowledgeClaimState.SUPERSEDED,
            KnowledgeClaimState.RETRACTED,
        },
        KnowledgeClaimState.DISPUTED: {
            KnowledgeClaimState.RETAINED,
            KnowledgeClaimState.SUPERSEDED,
            KnowledgeClaimState.RETRACTED,
        },
        KnowledgeClaimState.REJECTED: {KnowledgeClaimState.CANDIDATE},
        KnowledgeClaimState.SUPERSEDED: set(),
        KnowledgeClaimState.RETRACTED: set(),
    }
    return current in transitions[previous]


class NotebookKnowledgeCurator:
    """Separate write boundary; never exposed as a CI planner capability."""

    def __init__(
        self,
        repository: NotebookKnowledgeRepository,
        verifier: NotebookKnowledgeEvidenceVerifier,
    ) -> None:
        if any(
            not callable(getattr(repository, name, None))
            for name in ("create_item", "propose_claim", "decide_claim")
        ):
            raise TypeError("repository must implement Notebook knowledge mutations")
        if not callable(getattr(verifier, "verify_evidence", None)):
            raise TypeError("verifier must verify source-owned relationship evidence")
        self._repository = repository
        self._verifier = verifier

    async def create_item(
        self,
        context: SecurityContext,
        *,
        notebook_entry_id: UUID,
        label: str,
        item_kind: str,
        item_id: UUID | None = None,
    ) -> NotebookKnowledgeItem:
        _require_context(context)
        if not isinstance(notebook_entry_id, UUID):
            raise TypeError("notebook_entry_id must be a UUID")
        if item_id is not None and not isinstance(item_id, UUID):
            raise TypeError("item_id must be a UUID or None")
        _require_text(label, "label", 500)
        _require_text(item_kind, "item_kind", 128)
        return await self._repository.create_item(
            context,
            item_id=item_id or uuid4(),
            notebook_entry_id=notebook_entry_id,
            label=label,
            item_kind=item_kind,
        )

    async def propose_claim(
        self,
        context: SecurityContext,
        *,
        subject_item_id: UUID,
        predicate: str,
        object_item_id: UUID,
        stance: KnowledgeClaimStance,
        evidence: tuple[NotebookKnowledgeEvidence, ...],
        observed_at: datetime | None = None,
        valid_from: datetime | None = None,
        valid_until: datetime | None = None,
        confidence_uncalibrated: float | None = None,
        claim_id: UUID | None = None,
    ) -> NotebookKnowledgeClaim:
        _require_context(context)
        if not isinstance(evidence, tuple) or not evidence:
            raise NotebookKnowledgeEvidenceError(
                "relationship claims require relationship evidence"
            )
        for item in evidence:
            if not isinstance(item, NotebookKnowledgeEvidence):
                raise TypeError("evidence must contain NotebookKnowledgeEvidence values")
            if not await self._verifier.verify_evidence(context, item):
                raise NotebookKnowledgeEvidenceError(
                    "relationship evidence is not verified by its source owner"
                )
        claim = NotebookKnowledgeClaim(
            claim_id=claim_id or uuid4(),
            subject_item_id=subject_item_id,
            predicate=predicate,
            object_item_id=object_item_id,
            stance=stance,
            state=KnowledgeClaimState.CANDIDATE,
            evidence=evidence,
            recorded_at=datetime.now(UTC),
            observed_at=observed_at,
            valid_from=valid_from,
            valid_until=valid_until,
            confidence_uncalibrated=confidence_uncalibrated,
        )
        return await self._repository.propose_claim(context, claim=claim)

    async def decide_claim(
        self,
        context: SecurityContext,
        *,
        claim_id: UUID,
        expected_revision: int,
        new_state: KnowledgeClaimState,
        rationale: str,
        operation_id: UUID,
        actor: KnowledgeDecisionActor = KnowledgeDecisionActor.CURATOR,
    ) -> tuple[NotebookKnowledgeClaim, NotebookKnowledgeDecision]:
        _require_context(context)
        if not isinstance(new_state, KnowledgeClaimState):
            raise TypeError("new_state must be a KnowledgeClaimState")
        if not isinstance(actor, KnowledgeDecisionActor):
            raise TypeError("actor must be a KnowledgeDecisionActor")
        _require_text(rationale, "rationale", 4000)
        if not isinstance(claim_id, UUID) or not isinstance(operation_id, UUID):
            raise TypeError("claim_id and operation_id must be UUIDs")
        return await self._repository.decide_claim(
            context,
            claim_id=claim_id,
            expected_revision=expected_revision,
            new_state=new_state,
            actor=actor,
            rationale=rationale,
            operation_id=operation_id,
        )


def _require_context(context: SecurityContext) -> None:
    if not isinstance(context, SecurityContext):
        raise TypeError("context must be a SecurityContext")


def _require_text(value: str, name: str, maximum: int) -> None:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError(f"{name} must be non-empty text of at most {maximum} characters")


def _require_aware(value: datetime, name: str) -> None:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


__all__ = [
    "KnowledgeClaimStance",
    "KnowledgeClaimState",
    "KnowledgeDecisionActor",
    "KnowledgeEvidenceRole",
    "NotebookKnowledgeClaim",
    "NotebookKnowledgeClaimPage",
    "NotebookKnowledgeConflictError",
    "NotebookKnowledgeCurator",
    "NotebookKnowledgeDecision",
    "NotebookKnowledgeError",
    "NotebookKnowledgeEvidence",
    "NotebookKnowledgeEvidenceError",
    "NotebookKnowledgeEvidenceVerifier",
    "NotebookKnowledgeItem",
    "NotebookKnowledgeRepository",
    "allowed_claim_transition",
]

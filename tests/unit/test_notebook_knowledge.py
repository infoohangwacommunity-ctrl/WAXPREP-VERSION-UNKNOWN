"""Stage 36 Notebook knowledge claims: uncertainty, evidence and bounded CI reads."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from waxprep.context.intelligence import (
    Evidence,
    EvidenceKind,
    InvestigationRequest,
    PlanRejectedError,
)
from waxprep.context.notebook_sources import (
    CompositeNotebookKnowledgeVerifier,
    ConversationHistoryNotebookVerifier,
    RelationshipDiscoveryNotebookVerifier,
)
from waxprep.context.source_capabilities import (
    NotebookKnowledgeArguments,
    NotebookKnowledgeCapability,
    _cursor_stream_fingerprint,
)
from waxprep.database.notebook_knowledge import PostgresNotebookKnowledgeRepository
from waxprep.notebook import NotebookSourceReference
from waxprep.notebook_knowledge import (
    KnowledgeClaimStance,
    KnowledgeClaimState,
    KnowledgeDecisionActor,
    KnowledgeEvidenceRole,
    NotebookKnowledgeClaim,
    NotebookKnowledgeClaimPage,
    NotebookKnowledgeConflictError,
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


def test_postgres_knowledge_claim_resolver_rejects_bad_scope_arguments() -> None:
    repository = PostgresNotebookKnowledgeRepository(object())  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="trusted context"):
        asyncio.run(repository.get_claim_by_id(object(), uuid4()))  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="claim UUID"):
        asyncio.run(repository.get_claim_by_id(SecurityContext(uuid4(), uuid4()), object()))  # type: ignore[arg-type]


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
    assert not await verifier.verify_evidence(
        context,
        NotebookKnowledgeEvidence(
            NotebookSourceReference(
                "relationship_discovery",
                str(assertion_id),
                source_recorded_at=datetime(2026, 12, 7, tzinfo=UTC),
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
                    metadata={
                        "cursor_stream": _cursor_stream_fingerprint(args),
                        "next_before_recorded_at": NOW.isoformat(),
                    },
                ),
            ),
        )


def test_domain_contract_rejects_invalid_item_evidence_claim_and_page_values():
    from waxprep.notebook_knowledge import (
        NotebookKnowledgeDecision,
        NotebookKnowledgeEvidence,
        NotebookKnowledgeItem,
    )

    with pytest.raises(TypeError, match="IDs must be UUIDs"):
        NotebookKnowledgeItem("bad", uuid4(), "label", "kind", NOW)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="label"):
        NotebookKnowledgeItem(uuid4(), uuid4(), " ", "kind", NOW)
    with pytest.raises(ValueError, match="item_kind"):
        NotebookKnowledgeItem(uuid4(), uuid4(), "label", " ", NOW)
    with pytest.raises(ValueError, match="created_at"):
        NotebookKnowledgeItem(uuid4(), uuid4(), "label", "kind", datetime(2026, 1, 1))
    with pytest.raises(TypeError, match="source_reference"):
        NotebookKnowledgeEvidence(object(), "excerpt")  # type: ignore[arg-type]
    source_reference = make_claim().evidence[0].source_reference
    with pytest.raises(ValueError, match="excerpt"):
        NotebookKnowledgeEvidence(source_reference, " ")
    with pytest.raises(TypeError, match="KnowledgeEvidenceRole"):
        NotebookKnowledgeEvidence(source_reference, "excerpt", "supports")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="claim_id"):
        make_claim(claim_id="bad")
    with pytest.raises(TypeError, match="supersedes_claim_id"):
        make_claim(supersedes_claim_id="bad")
    with pytest.raises(TypeError, match="endpoint labels"):
        make_claim(subject_label=None)
    with pytest.raises(TypeError, match="subject_notebook_entry_id"):
        make_claim(subject_notebook_entry_id="bad")
    with pytest.raises(ValueError, match="predicate"):
        make_claim(predicate=12)
    with pytest.raises(TypeError, match="KnowledgeClaimState"):
        make_claim(state="candidate")
    with pytest.raises(ValueError, match="revision"):
        make_claim(revision=0)
    with pytest.raises(ValueError, match="20 evidence"):
        make_claim(evidence=tuple(make_claim().evidence[0] for _ in range(21)))
    with pytest.raises(TypeError, match="NotebookKnowledgeEvidence"):
        make_claim(evidence=(object(),))
    with pytest.raises(ValueError, match="valid_until"):
        make_claim(valid_from=NOW, valid_until=datetime(2026, 12, 5, tzinfo=UTC))
    with pytest.raises(ValueError, match="observed_at"):
        make_claim(observed_at=datetime(2026, 1, 1))
    for value in (True, float("inf"), -0.1, 1.1, "0.5"):
        with pytest.raises(ValueError, match="confidence_uncalibrated"):
            make_claim(confidence_uncalibrated=value)
    claim = make_claim()
    with pytest.raises(TypeError, match="decision and claim IDs"):
        NotebookKnowledgeDecision(
            "bad",
            claim.claim_id,
            1,
            KnowledgeClaimState.CANDIDATE,
            KnowledgeClaimState.RETAINED,
            KnowledgeDecisionActor.CURATOR,
            "reason",
            NOW,
        )  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="revision"):
        NotebookKnowledgeDecision(
            uuid4(),
            claim.claim_id,
            True,
            KnowledgeClaimState.CANDIDATE,
            KnowledgeClaimState.RETAINED,
            KnowledgeDecisionActor.CURATOR,
            "reason",
            NOW,
        )
    with pytest.raises(TypeError, match="previous_state"):
        NotebookKnowledgeDecision(
            uuid4(),
            claim.claim_id,
            1,
            "candidate",
            KnowledgeClaimState.RETAINED,
            KnowledgeDecisionActor.CURATOR,
            "reason",
            NOW,
        )  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="new_state"):
        NotebookKnowledgeDecision(
            uuid4(),
            claim.claim_id,
            1,
            KnowledgeClaimState.CANDIDATE,
            "retained",
            KnowledgeDecisionActor.CURATOR,
            "reason",
            NOW,
        )  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="actor"):
        NotebookKnowledgeDecision(
            uuid4(),
            claim.claim_id,
            1,
            KnowledgeClaimState.CANDIDATE,
            KnowledgeClaimState.RETAINED,
            "curator",
            "reason",
            NOW,
        )  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="rationale"):
        NotebookKnowledgeDecision(
            uuid4(),
            claim.claim_id,
            1,
            KnowledgeClaimState.CANDIDATE,
            KnowledgeClaimState.RETAINED,
            KnowledgeDecisionActor.CURATOR,
            " ",
            NOW,
        )
    with pytest.raises(ValueError, match="created_at"):
        NotebookKnowledgeDecision(
            uuid4(),
            claim.claim_id,
            1,
            KnowledgeClaimState.CANDIDATE,
            KnowledgeClaimState.RETAINED,
            KnowledgeDecisionActor.CURATOR,
            "reason",
            datetime(2026, 1, 1),
        )
    with pytest.raises(TypeError, match="claims must be a tuple"):
        NotebookKnowledgeClaimPage([claim])  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="both be present"):
        NotebookKnowledgeClaimPage((claim,), NOW, None)
    with pytest.raises(ValueError, match="timezone-aware"):
        NotebookKnowledgeClaimPage((claim,), datetime(2026, 1, 1), claim.claim_id)
    with pytest.raises(TypeError, match="must be a UUID"):
        NotebookKnowledgeClaimPage((claim,), NOW, "bad")  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_source_verifiers_and_composition_fail_closed_on_invalid_sources():
    context = SecurityContext(uuid4(), uuid4())
    with pytest.raises(TypeError, match="relationship reader"):
        RelationshipDiscoveryNotebookVerifier(object())  # type: ignore[arg-type]
    verifier = RelationshipDiscoveryNotebookVerifier(
        type("Reader", (), {"get_assertion_by_id": lambda self, *args: None})()
    )
    evidence = make_claim().evidence[0]
    with pytest.raises(TypeError, match="SecurityContext"):
        await verifier.verify_evidence(object(), evidence)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="NotebookKnowledgeEvidence"):
        await verifier.verify_evidence(context, object())  # type: ignore[arg-type]
    assert not await verifier.verify_evidence(
        context,
        NotebookKnowledgeEvidence(NotebookSourceReference("other", str(uuid4())), "quote"),
    )
    assert not await verifier.verify_evidence(
        context,
        NotebookKnowledgeEvidence(
            NotebookSourceReference("relationship_discovery", "bad-id"), "quote"
        ),
    )
    with pytest.raises(ValueError, match="non-empty tuple"):
        CompositeNotebookKnowledgeVerifier(())
    with pytest.raises(TypeError, match="every source verifier"):
        CompositeNotebookKnowledgeVerifier((object(),))  # type: ignore[arg-type]

    class NoMatch:
        async def verify_evidence(self, actual_context, actual_evidence):
            return False

    class Match:
        async def verify_evidence(self, actual_context, actual_evidence):
            return True

    composite = CompositeNotebookKnowledgeVerifier((NoMatch(), Match()))
    assert await composite.verify_evidence(context, evidence)
    assert not await CompositeNotebookKnowledgeVerifier((NoMatch(),)).verify_evidence(
        context, evidence
    )
    with pytest.raises(TypeError, match="SecurityContext"):
        await composite.verify_evidence(object(), evidence)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="NotebookKnowledgeEvidence"):
        await composite.verify_evidence(context, object())  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_conversation_evidence_verifier_validates_exact_source_metadata_and_authorship():
    from waxprep.conversation_history import ConversationRecord, ConversationSpeaker

    context = SecurityContext(uuid4(), uuid4())
    conversation_id, record_id = uuid4(), uuid4()
    record = ConversationRecord(
        record_id,
        conversation_id,
        1,
        ConversationSpeaker.PARTICIPANT,
        "The learner explicitly connects the example with understanding.",
        NOW,
    )

    class History:
        def __init__(self):
            self.record = record
            self.calls = []

        async def get_record_by_id(self, actual_context, actual_id):
            self.calls.append((actual_context, actual_id))
            if actual_context != context or actual_id != record_id:
                return None
            return self.record

    history = History()
    with pytest.raises(TypeError, match="history repository"):
        ConversationHistoryNotebookVerifier(object())  # type: ignore[arg-type]
    verifier = ConversationHistoryNotebookVerifier(history)
    reference = NotebookSourceReference(
        "conversation_history",
        str(record_id),
        f"conversation:{conversation_id}:order:1",
        NOW,
    )
    source_evidence = NotebookKnowledgeEvidence(reference, "explicitly connects the example")
    assert await verifier.verify_evidence(context, source_evidence)
    assert not await verifier.verify_evidence(
        context, NotebookKnowledgeEvidence(reference, "not in source")
    )
    with pytest.raises(TypeError, match="SecurityContext"):
        await verifier.verify_evidence(object(), source_evidence)  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="NotebookKnowledgeEvidence"):
        await verifier.verify_evidence(context, object())  # type: ignore[arg-type]
    assert not await verifier.verify_evidence(
        SecurityContext(uuid4(), context.tenant_id), source_evidence
    )
    assert not await verifier.verify_evidence(
        context,
        NotebookKnowledgeEvidence(
            NotebookSourceReference("conversation_history", "bad-id"), "quote"
        ),
    )
    assert not await verifier.verify_evidence(
        context,
        NotebookKnowledgeEvidence(
            NotebookSourceReference("conversation_history", str(record_id), "bad-locator"), "quote"
        ),
    )
    assert not await verifier.verify_evidence(
        context,
        NotebookKnowledgeEvidence(
            NotebookSourceReference(
                "conversation_history",
                str(record_id),
                source_recorded_at=datetime(2026, 12, 7, tzinfo=UTC),
            ),
            "quote",
        ),
    )
    assert not await verifier.verify_student_statement(context, reference, " ")
    assert await verifier.verify_student_statement(context, reference, "explicitly connects")
    history.record = ConversationRecord(
        record_id, conversation_id, 1, ConversationSpeaker.ASSISTANT, record.content, NOW
    )
    assert not await verifier.verify_student_statement(context, reference, record.content)
    history.record = None
    assert not await verifier.verify_evidence(context, source_evidence)


@pytest.mark.asyncio
async def test_repository_input_validation_fails_before_database_access():
    from waxprep.database.notebook_knowledge import PostgresNotebookKnowledgeRepository

    repository = PostgresNotebookKnowledgeRepository(object())  # type: ignore[arg-type]
    context = SecurityContext(uuid4(), uuid4())
    with pytest.raises(TypeError, match="SecurityContext"):
        await repository.create_item(
            object(), item_id=uuid4(), notebook_entry_id=uuid4(), label="x", item_kind="y"
        )  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="IDs must be UUIDs"):
        await repository.create_item(
            context, item_id="bad", notebook_entry_id=uuid4(), label="x", item_kind="y"
        )  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="claim must be"):
        await repository.propose_claim(context, claim=object())  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="must enter as candidates"):
        await repository.propose_claim(
            context, claim=make_claim(state=KnowledgeClaimState.RETAINED)
        )
    with pytest.raises(TypeError, match="claim_id and operation_id"):
        await repository.decide_claim(
            context,
            claim_id="bad",
            expected_revision=1,
            new_state=KnowledgeClaimState.RETAINED,
            actor=KnowledgeDecisionActor.CURATOR,
            rationale="reviewed",
            operation_id=uuid4(),
        )  # type: ignore[arg-type]
    for bad in (True, 0, 1.5):
        with pytest.raises(ValueError, match="expected_revision"):
            await repository.decide_claim(
                context,
                claim_id=uuid4(),
                expected_revision=bad,
                new_state=KnowledgeClaimState.RETAINED,
                actor=KnowledgeDecisionActor.CURATOR,
                rationale="reviewed",
                operation_id=uuid4(),
            )  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="new_state"):
        await repository.decide_claim(
            context,
            claim_id=uuid4(),
            expected_revision=1,
            new_state="bad",
            actor=KnowledgeDecisionActor.CURATOR,
            rationale="reviewed",
            operation_id=uuid4(),
        )  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="actor"):
        await repository.decide_claim(
            context,
            claim_id=uuid4(),
            expected_revision=1,
            new_state=KnowledgeClaimState.RETAINED,
            actor="bad",
            rationale="reviewed",
            operation_id=uuid4(),
        )  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="SecurityContext"):
        await repository.propose_claim(object(), claim=make_claim())  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="SecurityContext"):
        await repository.decide_claim(
            object(),
            claim_id=uuid4(),
            expected_revision=1,
            new_state=KnowledgeClaimState.RETAINED,
            actor=KnowledgeDecisionActor.CURATOR,
            rationale="review",
            operation_id=uuid4(),
        )  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="SecurityContext"):
        await repository.find_neighborhood(object(), (uuid4(),))  # type: ignore[arg-type]
    duplicate_entry = uuid4()
    for entries, error, message in (
        ((), ValueError, "non-empty"),
        (("bad",), TypeError, "UUIDs"),
        ((duplicate_entry, duplicate_entry), ValueError, "unique"),
    ):
        with pytest.raises(error, match=message):
            await repository.find_neighborhood(context, entries)  # type: ignore[arg-type]
    for limit, error, message in (
        (True, TypeError, "integer"),
        (0, ValueError, "between"),
        (21, ValueError, "between"),
    ):
        with pytest.raises(error, match=message):
            await repository.find_neighborhood(context, (uuid4(),), limit=limit)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="cursor fields"):
        await repository.find_neighborhood(context, (uuid4(),), before_claim_id=uuid4())
    with pytest.raises(ValueError, match="timezone-aware"):
        await repository.find_neighborhood(
            context, (uuid4(),), before_recorded_at=datetime(2026, 1, 1), before_claim_id=uuid4()
        )
    with pytest.raises(TypeError, match="before_claim_id"):
        await repository.find_neighborhood(
            context,
            (uuid4(),),
            before_recorded_at=NOW,
            before_claim_id="bad",  # type: ignore[arg-type]
        )

    class MissingNotebookSession:
        async def scalar(self, statement):
            return None

    with pytest.raises(NotebookKnowledgeConflictError, match="initialized scoped Notebook"):
        await repository._lock_notebook(MissingNotebookSession(), context)

    class MissingUpdateSession:
        async def execute(self, statement):
            from types import SimpleNamespace

            return SimpleNamespace(rowcount=0)

    with pytest.raises(NotebookKnowledgeConflictError, match="could not update"):
        await repository._touch_notebook(MissingUpdateSession(), context, uuid4())


def test_metadata_matches_stage36_shared_schema_registry():
    import waxprep.database.notebook_knowledge_schema  # noqa: F401
    from waxprep.database.schema import metadata

    assert {
        "waxprep.student_notebook_knowledge_items",
        "waxprep.student_notebook_knowledge_claims",
        "waxprep.student_notebook_knowledge_evidence",
        "waxprep.student_notebook_knowledge_decisions",
    } <= set(metadata.tables)


@pytest.mark.asyncio
async def test_neighborhood_capability_all_anchor_cursor_and_render_state_paths():
    context = SecurityContext(uuid4(), uuid4())
    entry_id = uuid4()
    claim = make_claim(
        subject_notebook_entry_id=entry_id,
        object_notebook_entry_id=entry_id,
        state=KnowledgeClaimState.RETAINED,
        stance=KnowledgeClaimStance.ASSERTS,
        evidence=(make_claim().evidence[0],),
    )
    cursor_time = NOW
    with_cursor = NotebookKnowledgeClaimPage((claim,), cursor_time, claim.claim_id)

    class Repository:
        def __init__(self):
            self.page = NotebookKnowledgeClaimPage((claim,))
            self.calls = []

        async def find_neighborhood(self, actual_context, ids, **kwargs):
            self.calls.append((actual_context, ids, kwargs))
            return self.page

    repository = Repository()
    capability = NotebookKnowledgeCapability(repository)
    with pytest.raises(TypeError, match="neighborhood reads"):
        NotebookKnowledgeCapability(object())  # type: ignore[arg-type]
    request = InvestigationRequest(task="read relationships")
    anchor = Evidence(
        evidence_id="entry",
        source_system="student_notebook",
        source_id=str(entry_id),
        kind=EvidenceKind.NOTEBOOK_ENTRY,
        content="entry",
        retrieved_at=NOW.isoformat(),
        metadata={"entry_ids": f"{entry_id},not-a-uuid"},
    )
    args = NotebookKnowledgeArguments(notebook_entry_ids=(entry_id,))
    with pytest.raises(PlanRejectedError, match="arguments are invalid"):
        capability.validate_context(object(), request, ())  # type: ignore[arg-type]
    with pytest.raises(PlanRejectedError, match="anchors must come"):
        capability.validate_context(
            NotebookKnowledgeArguments(notebook_entry_ids=(uuid4(),)), request, (anchor,)
        )
    malformed_anchor = Evidence(
        evidence_id="entry-bad-id",
        source_system="student_notebook",
        source_id="not-a-uuid",
        kind=EvidenceKind.NOTEBOOK_ENTRY,
        content="entry",
        retrieved_at=NOW.isoformat(),
        metadata={"entry_id": "not-a-uuid"},
    )
    with pytest.raises(PlanRejectedError, match="anchors must come"):
        capability.validate_context(args, request, (malformed_anchor,))
    with pytest.raises(PlanRejectedError, match="cursor is incomplete"):
        capability.validate_context(
            NotebookKnowledgeArguments(notebook_entry_ids=(entry_id,), before_claim_id=uuid4()),
            request,
            (anchor,),
        )
    with pytest.raises(PlanRejectedError, match="cursor is incomplete"):
        capability.validate_context(
            NotebookKnowledgeArguments(notebook_entry_ids=(entry_id,), before_recorded_at=NOW),
            request,
            (anchor,),
        )
    with pytest.raises(PlanRejectedError, match="cursor is required"):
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
                    metadata={
                        "cursor_stream": _cursor_stream_fingerprint(args),
                        "next_before_recorded_at": NOW.isoformat(),
                    },
                ),
            ),
        )
    capability.validate_context(args, request, (anchor,))
    one_page = await capability.execute(context, args)
    rendered = one_page.evidence[0].content
    assert "uncertainty" not in rendered
    assert "disputed" not in rendered
    assert "evidence about the relationship claim" in rendered
    assert one_page.continuation_evidence_ids == ()
    repository.page = with_cursor
    page_cursor = with_cursor.next_before_claim_id
    assert page_cursor is not None
    resumed = NotebookKnowledgeArguments(
        notebook_entry_ids=(entry_id,), before_recorded_at=cursor_time, before_claim_id=page_cursor
    )
    cursor_evidence = Evidence(
        evidence_id="continuation",
        source_system="student_notebook",
        source_id=str(page_cursor),
        kind=EvidenceKind.METADATA,
        content="resume",
        retrieved_at=NOW.isoformat(),
        metadata={
            "cursor_stream": _cursor_stream_fingerprint(args),
            "next_before_recorded_at": cursor_time.isoformat(),
            "next_before_claim_id": str(page_cursor),
        },
    )
    with pytest.raises(PlanRejectedError, match="cursor was not returned"):
        capability.validate_context(resumed, request, (anchor,))
    capability.validate_context(resumed, request, (anchor, cursor_evidence))
    wrong_anchor_stream = NotebookKnowledgeArguments(notebook_entry_ids=(uuid4(),))
    second_anchor = Evidence(
        evidence_id="entry-second-anchor",
        source_system="student_notebook",
        source_id=str(wrong_anchor_stream.notebook_entry_ids[0]),
        kind=EvidenceKind.NOTEBOOK_ENTRY,
        content="another entry",
        retrieved_at=NOW.isoformat(),
        metadata={"entry_ids": str(wrong_anchor_stream.notebook_entry_ids[0])},
    )
    with pytest.raises(PlanRejectedError, match="cursor was not returned"):
        capability.validate_context(
            NotebookKnowledgeArguments(
                notebook_entry_ids=wrong_anchor_stream.notebook_entry_ids,
                before_recorded_at=cursor_time,
                before_claim_id=page_cursor,
            ),
            request,
            (second_anchor, cursor_evidence),
        )
    result = await capability.execute(context, resumed)
    assert result.continuation_evidence_ids == (
        f"student-notebook-knowledge-cursor:{_cursor_stream_fingerprint(resumed)}:{claim.claim_id}",
    )
    assert repository.calls[-1] == (
        context,
        (entry_id,),
        {"limit": 10, "before_recorded_at": cursor_time, "before_claim_id": page_cursor},
    )
    with pytest.raises(TypeError, match="NotebookKnowledgeArguments"):
        await capability.execute(context, object())  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="NotebookKnowledgeClaim"):
        capability._claim_evidence(object())  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_curator_all_input_and_component_guards_are_exercised():
    context = SecurityContext(uuid4(), uuid4())
    evidence = make_claim().evidence

    class Repository:
        async def create_item(self, *args, **kwargs):
            return None

        async def propose_claim(self, actual_context, *, claim):
            return claim

        async def decide_claim(self, *args, **kwargs):
            return None

    class Verifier:
        async def verify_evidence(self, actual_context, source_evidence):
            return True

    with pytest.raises(TypeError, match="mutations"):
        NotebookKnowledgeCurator(object(), Verifier())  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="source-owned"):
        NotebookKnowledgeCurator(Repository(), object())  # type: ignore[arg-type]
    curator = NotebookKnowledgeCurator(Repository(), Verifier())
    with pytest.raises(TypeError, match="SecurityContext"):
        await curator.create_item(object(), notebook_entry_id=uuid4(), label="x", item_kind="y")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="notebook_entry_id"):
        await curator.create_item(context, notebook_entry_id="bad", label="x", item_kind="y")  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="item_id"):
        await curator.create_item(
            context, notebook_entry_id=uuid4(), item_id="bad", label="x", item_kind="y"
        )  # type: ignore[arg-type]
    with pytest.raises(NotebookKnowledgeEvidenceError, match="require relationship evidence"):
        await curator.propose_claim(
            context,
            subject_item_id=uuid4(),
            predicate="related",
            object_item_id=uuid4(),
            stance=KnowledgeClaimStance.ASSERTS,
            evidence=(),
        )
    with pytest.raises(TypeError, match="NotebookKnowledgeEvidence"):
        await curator.propose_claim(
            context,
            subject_item_id=uuid4(),
            predicate="related",
            object_item_id=uuid4(),
            stance=KnowledgeClaimStance.ASSERTS,
            evidence=(object(),),  # type: ignore[arg-type]
        )
    valid_claim = await curator.propose_claim(
        context,
        subject_item_id=uuid4(),
        predicate="related",
        object_item_id=uuid4(),
        stance=KnowledgeClaimStance.ASSERTS,
        evidence=evidence,
        valid_from=datetime(2026, 1, 1, tzinfo=UTC),
        valid_until=datetime(2026, 2, 1, tzinfo=UTC),
    )
    assert valid_claim.state is KnowledgeClaimState.CANDIDATE
    with pytest.raises(TypeError, match="SecurityContext"):
        await curator.decide_claim(
            object(),
            claim_id=uuid4(),
            expected_revision=1,
            new_state=KnowledgeClaimState.RETAINED,
            rationale="review",
            operation_id=uuid4(),
        )  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="new_state"):
        await curator.decide_claim(
            context,
            claim_id=uuid4(),
            expected_revision=1,
            new_state="retained",
            rationale="review",
            operation_id=uuid4(),  # type: ignore[arg-type]
        )
    with pytest.raises(TypeError, match="actor"):
        await curator.decide_claim(
            context,
            claim_id=uuid4(),
            expected_revision=1,
            new_state=KnowledgeClaimState.RETAINED,
            actor="curator",
            rationale="review",
            operation_id=uuid4(),  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="rationale"):
        await curator.decide_claim(
            context,
            claim_id=uuid4(),
            expected_revision=1,
            new_state=KnowledgeClaimState.RETAINED,
            rationale=" ",
            operation_id=uuid4(),
        )
    with pytest.raises(TypeError, match="claim_id and operation_id"):
        await curator.decide_claim(
            context,
            claim_id="bad",
            expected_revision=1,
            new_state=KnowledgeClaimState.RETAINED,
            rationale="review",
            operation_id=uuid4(),
        )  # type: ignore[arg-type]


def test_claim_time_order_and_entry_id_none_are_valid_cases():
    claim = make_claim(
        valid_from=datetime(2026, 1, 1, tzinfo=UTC),
        valid_until=datetime(2026, 2, 1, tzinfo=UTC),
        subject_notebook_entry_id=None,
        object_notebook_entry_id=None,
    )
    assert claim.valid_until > claim.valid_from

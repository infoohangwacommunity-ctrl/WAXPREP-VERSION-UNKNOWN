"""Source-reference verification adapters used by the Stage 35 curation boundary."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from waxprep.conversation_history import (
    CONVERSATION_HISTORY_SOURCE_SYSTEM,
    ConversationHistoryRepository,
    ConversationRecord,
    ConversationSpeaker,
)
from waxprep.notebook import NotebookSourceReference
from waxprep.notebook_knowledge import (
    NotebookKnowledgeEvidence,
    NotebookKnowledgeEvidenceVerifier,
)
from waxprep.relationship_discovery import RelationshipAssertion
from waxprep.security import SecurityContext

RELATIONSHIP_DISCOVERY_SOURCE_SYSTEM = "relationship_discovery"


class RelationshipAssertionReader(Protocol):
    """Source-owned scoped lookup for one Stage 33B candidate assertion."""

    async def get_assertion_by_id(
        self, context: SecurityContext, assertion_id: UUID
    ) -> RelationshipAssertion | None: ...


class RelationshipDiscoveryNotebookVerifier:
    """Verify a Stage 33B reference and exact excerpt, not its semantic truth."""

    def __init__(self, reader: RelationshipAssertionReader) -> None:
        if not callable(getattr(reader, "get_assertion_by_id", None)):
            raise TypeError("relationship reader must resolve scoped assertion IDs")
        self._reader = reader

    async def verify_evidence(
        self, context: SecurityContext, evidence: NotebookKnowledgeEvidence
    ) -> bool:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(evidence, NotebookKnowledgeEvidence):
            raise TypeError("evidence must be a NotebookKnowledgeEvidence")
        reference = evidence.source_reference
        if reference.source_system != RELATIONSHIP_DISCOVERY_SOURCE_SYSTEM:
            return False
        try:
            assertion_id = UUID(reference.source_id)
        except ValueError:
            return False
        if reference.locator not in (None, f"assertion:{assertion_id}"):
            return False
        assertion = await self._reader.get_assertion_by_id(context, assertion_id)
        if assertion is None:
            return False
        if (
            reference.source_recorded_at is not None
            and reference.source_recorded_at != assertion.discovered_at
        ):
            return False
        return evidence.excerpt in assertion.candidate.evidence


class CompositeNotebookKnowledgeVerifier(NotebookKnowledgeEvidenceVerifier):
    """Dispatch source verification to its owner; unsupported sources fail closed."""

    def __init__(self, verifiers: tuple[NotebookKnowledgeEvidenceVerifier, ...]) -> None:
        if not isinstance(verifiers, tuple) or not verifiers:
            raise ValueError("verifiers must be a non-empty tuple")
        if not all(callable(getattr(item, "verify_evidence", None)) for item in verifiers):
            raise TypeError("every source verifier must implement verify_evidence")
        self._verifiers = verifiers

    async def verify_evidence(
        self, context: SecurityContext, evidence: NotebookKnowledgeEvidence
    ) -> bool:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(evidence, NotebookKnowledgeEvidence):
            raise TypeError("evidence must be a NotebookKnowledgeEvidence")
        for verifier in self._verifiers:
            if await verifier.verify_evidence(context, evidence):
                return True
        return False


class ConversationHistoryNotebookVerifier:
    """Verify original conversation references using the source-owning repository."""

    def __init__(self, history: ConversationHistoryRepository) -> None:
        if not callable(getattr(history, "get_record_by_id", None)):
            raise TypeError("history repository must resolve source record IDs")
        self._history = history

    async def verify(self, context: SecurityContext, reference: NotebookSourceReference) -> bool:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(reference, NotebookSourceReference):
            raise TypeError("reference must be a NotebookSourceReference")
        return await self._resolve(context, reference) is not None

    async def verify_evidence(
        self, context: SecurityContext, evidence: NotebookKnowledgeEvidence
    ) -> bool:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(evidence, NotebookKnowledgeEvidence):
            raise TypeError("evidence must be a NotebookKnowledgeEvidence")
        record = await self._resolve(context, evidence.source_reference)
        return record is not None and evidence.excerpt in record.content

    async def verify_student_statement(
        self, context: SecurityContext, reference: NotebookSourceReference, statement: str
    ) -> bool:
        if not isinstance(statement, str) or not statement.strip():
            return False
        record = await self._resolve(context, reference)
        return (
            record is not None
            and record.speaker is ConversationSpeaker.PARTICIPANT
            and statement in record.content
        )

    async def _resolve(
        self, context: SecurityContext, reference: NotebookSourceReference
    ) -> ConversationRecord | None:
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(reference, NotebookSourceReference):
            raise TypeError("reference must be a NotebookSourceReference")
        if reference.source_system != CONVERSATION_HISTORY_SOURCE_SYSTEM:
            return None
        try:
            record_id = UUID(reference.source_id)
        except ValueError:
            return None
        record = await self._history.get_record_by_id(context, record_id)
        if record is None:
            return None
        expected_locator = f"conversation:{record.conversation_id}:order:{record.order_number}"
        if reference.locator is not None and reference.locator != expected_locator:
            return None
        if (
            reference.source_recorded_at is not None
            and reference.source_recorded_at != record.recorded_at
        ):
            return None
        return record

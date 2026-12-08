"""Internal coordinator connecting scoped investigation, teaching and history."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from waxprep.context.intelligence import InvestigationOutcome, InvestigationRequest
from waxprep.conversation_history import ConversationRecord, ConversationSpeaker
from waxprep.security import SecurityContext
from waxprep.teacher.engine import TeacherEngine, TeachingResult


class ContextUnavailableError(Exception):
    """The configured application has no context investigation capability."""


class HistoryUnavailableError(Exception):
    """The configured application has no conversation-history writer."""


class Investigator(Protocol):
    """Minimal scope-bound investigation dependency."""

    async def investigate(
        self, request: InvestigationRequest, context: SecurityContext
    ) -> InvestigationOutcome: ...


class HistoryWriter(Protocol):
    """Source-owned append-only history operation, not a database handle."""

    async def append_record(
        self,
        context: SecurityContext,
        conversation_id: UUID,
        speaker: ConversationSpeaker,
        content: str,
    ) -> ConversationRecord: ...


class TutoringTurnCoordinator:
    """Save a student message, investigate, teach and save the Teacher response."""

    def __init__(
        self,
        investigator: Investigator | None,
        teacher: TeacherEngine,
        history: HistoryWriter | None,
    ) -> None:
        self._investigator = investigator
        self._teacher = teacher
        self._history = history

    async def respond(
        self, student_message: str, context: SecurityContext, *, conversation_id: UUID
    ) -> TeachingResult:
        """Return only after the exact response is appended; do not retry writes."""
        if self._investigator is None:
            raise ContextUnavailableError("Context investigation is not configured")
        if self._history is None:
            raise HistoryUnavailableError("Conversation history is not configured")
        if not isinstance(context, SecurityContext):
            raise TypeError("context must be a SecurityContext")
        if not isinstance(conversation_id, UUID):
            raise TypeError("conversation_id must be a UUID")
        request = InvestigationRequest(task=student_message, conversation_id=str(conversation_id))
        await self._history.append_record(
            context, conversation_id, ConversationSpeaker.PARTICIPANT, student_message
        )
        outcome = await self._investigator.investigate(request, context)
        result = await self._teacher.teach(student_message, outcome)
        await self._history.append_record(
            context, conversation_id, ConversationSpeaker.ASSISTANT, result.response.text
        )
        return result

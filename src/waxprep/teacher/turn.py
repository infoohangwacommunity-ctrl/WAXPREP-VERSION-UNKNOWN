"""Internal coordinator connecting scoped investigation, teaching and history."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from waxprep.context.intelligence import InvestigationOutcome, InvestigationRequest
from waxprep.contracts.models.model_interaction import ModelCompletion
from waxprep.conversation_history import ConversationRecord, ConversationSpeaker
from waxprep.security import SecurityContext
from waxprep.teacher.engine import TeacherEngine, TeachingResult, validate_student_message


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
        """Persist completed responses only; return incomplete text without storing it."""
        if self._investigator is None:
            raise ContextUnavailableError("Context investigation is not configured")
        if self._history is None:
            raise HistoryUnavailableError("Conversation history is not configured")
        # Callers may be untyped; annotations do not enforce the trust boundary.
        if not isinstance(context, SecurityContext):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise TypeError("context must be a SecurityContext")
        if not isinstance(conversation_id, UUID):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise TypeError("conversation_id must be a UUID")
        validate_student_message(student_message)
        request = InvestigationRequest(task=student_message, conversation_id=str(conversation_id))
        await self._history.append_record(
            context, conversation_id, ConversationSpeaker.PARTICIPANT, student_message
        )
        outcome = await self._investigator.investigate(request, context)
        result = await self._teacher.teach(student_message, outcome)
        # History cannot represent completion state. Never save a truncated answer
        # as though it were a complete assistant record.
        if result.response.completion is ModelCompletion.COMPLETED:
            await self._history.append_record(
                context, conversation_id, ConversationSpeaker.ASSISTANT, result.response.text
            )
        return result

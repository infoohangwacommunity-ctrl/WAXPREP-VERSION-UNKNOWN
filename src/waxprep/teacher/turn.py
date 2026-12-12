"""Internal coordinator connecting scoped investigation, teaching and history."""

from __future__ import annotations

from typing import Protocol
from uuid import UUID

from waxprep.context.intelligence import InvestigationOutcome, InvestigationRequest
from waxprep.conversation_history import (
    ConversationCompletion,
    ConversationRecord,
    ConversationSpeaker,
)
from waxprep.security import SecurityContext
from waxprep.teacher.engine import TeacherEngine, TeachingResult, validate_student_message


class ContextUnavailableError(Exception):
    """The configured application has no context investigation capability."""


class HistoryUnavailableError(Exception):
    """The configured application has no conversation-history writer."""


class InvalidTeacherScopeError(TypeError):
    """The caller supplied no trusted security context."""


class InvalidConversationIdError(TypeError):
    """The caller supplied an invalid conversation identifier."""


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
        *,
        completion: ConversationCompletion | None = None,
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
        """Persist output with its completion state; never infer commit on errors."""
        if self._investigator is None:
            raise ContextUnavailableError
        if self._history is None:
            raise HistoryUnavailableError
        # Callers may be untyped; annotations do not enforce the trust boundary.
        if not isinstance(context, SecurityContext):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise InvalidTeacherScopeError
        if not isinstance(conversation_id, UUID):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise InvalidConversationIdError
        validate_student_message(student_message)
        request = InvestigationRequest(task=student_message, conversation_id=str(conversation_id))
        await self._history.append_record(
            context, conversation_id, ConversationSpeaker.PARTICIPANT, student_message
        )
        outcome = await self._investigator.investigate(request, context)
        result = await self._teacher.teach(student_message, outcome)
        await self._history.append_record(
            context,
            conversation_id,
            ConversationSpeaker.ASSISTANT,
            result.response.text,
            completion=ConversationCompletion(result.response.completion.value),
        )
        return result

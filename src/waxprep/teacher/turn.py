"""Internal coordinator connecting trusted-scope investigation and teaching."""

from __future__ import annotations

from typing import Protocol

from waxprep.context.intelligence import InvestigationOutcome, InvestigationRequest
from waxprep.security import SecurityContext
from waxprep.teacher.engine import TeacherEngine, TeachingResult


class ContextUnavailableError(Exception):
    """The configured application has no context investigation capability."""


class Investigator(Protocol):
    """Minimal scope-bound investigation dependency."""

    async def investigate(
        self, request: InvestigationRequest, context: SecurityContext
    ) -> InvestigationOutcome: ...


class TutoringTurnCoordinator:
    """Invoke CI and then the Teacher, without acquiring source data itself."""

    def __init__(self, investigator: Investigator | None, teacher: TeacherEngine) -> None:
        self._investigator = investigator
        self._teacher = teacher

    async def respond(
        self, student_message: str, context: SecurityContext, *, conversation_id: str | None = None
    ) -> TeachingResult:
        """Return one response; investigation, model errors and cancellation propagate."""
        if self._investigator is None:
            raise ContextUnavailableError("Context investigation is not configured")
        request = InvestigationRequest(task=student_message, conversation_id=conversation_id)
        outcome = await self._investigator.investigate(request, context)
        return await self._teacher.teach(student_message, outcome)

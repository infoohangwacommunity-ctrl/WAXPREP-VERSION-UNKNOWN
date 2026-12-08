"""Internal, channel-independent teaching without source or database access."""

from waxprep.teacher.engine import TEACHER_IDENTITY, TeacherEngine, TeachingResult
from waxprep.teacher.turn import ContextUnavailableError, TutoringTurnCoordinator

__all__ = [
    "ContextUnavailableError",
    "TEACHER_IDENTITY",
    "TeacherEngine",
    "TeachingResult",
    "TutoringTurnCoordinator",
]

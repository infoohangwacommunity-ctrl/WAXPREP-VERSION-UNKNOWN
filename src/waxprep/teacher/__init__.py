"""Internal, channel-independent teaching without source or database access."""

from waxprep.teacher.engine import (
    TEACHER_IDENTITY,
    TeacherEngine,
    TeacherRequestLimitError,
    TeachingResult,
)
from waxprep.teacher.turn import (
    ContextUnavailableError,
    HistoryUnavailableError,
    TutoringTurnCoordinator,
)

__all__ = [
    "ContextUnavailableError",
    "HistoryUnavailableError",
    "TEACHER_IDENTITY",
    "TeacherEngine",
    "TeacherRequestLimitError",
    "TeachingResult",
    "TutoringTurnCoordinator",
]

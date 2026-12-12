"""Internal, channel-independent teaching without source or database access."""

from waxprep.teacher.engine import (
    TEACHER_IDENTITY,
    TeacherEngine,
    TeacherRequestLimitCode,
    TeacherRequestLimitError,
    TeachingResult,
)
from waxprep.teacher.turn import (
    ContextUnavailableError,
    HistoryUnavailableError,
    InvalidConversationIdError,
    InvalidTeacherScopeError,
    TutoringTurnCoordinator,
)

__all__ = [
    "ContextUnavailableError",
    "HistoryUnavailableError",
    "InvalidConversationIdError",
    "InvalidTeacherScopeError",
    "TEACHER_IDENTITY",
    "TeacherEngine",
    "TeacherRequestLimitCode",
    "TeacherRequestLimitError",
    "TeachingResult",
    "TutoringTurnCoordinator",
]

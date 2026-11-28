"""Typed scheduling failures (Stage 20).

Codes occupy the ``WAX-8xxx`` band so scheduling failures are distinguishable
from background-execution failures (``WAX-7xxx``). Every error carries a bounded
category and retryability from the Stage 15 taxonomy, so callers never have to
classify a scheduling failure by string matching.
"""

from __future__ import annotations

from typing import ClassVar

from waxprep.errors.taxonomy import ErrorCategory, Retryability, WaxPrepError


class SchedulingError(WaxPrepError):
    """Base class for scheduling failures."""

    code: ClassVar[str] = "WAX-8000"
    category: ClassVar[ErrorCategory] = ErrorCategory.INTERNAL_INVARIANT
    default_message: ClassVar[str] = "Scheduling failed"


class ScheduleRegistrationError(SchedulingError):
    """A contributor registered an invalid schedule capability."""

    code: ClassVar[str] = "WAX-8001"
    category: ClassVar[ErrorCategory] = ErrorCategory.PROGRAMMING_DEFECT
    default_message: ClassVar[str] = "The schedule registration is invalid"


class ScheduleDefinitionError(SchedulingError):
    """A schedule definition is malformed, naive or otherwise unusable."""

    code: ClassVar[str] = "WAX-8002"
    category: ClassVar[ErrorCategory] = ErrorCategory.VALIDATION
    default_message: ClassVar[str] = "The schedule definition is invalid"


class ScheduleStoreError(SchedulingError):
    """The persistence boundary could not be read or written."""

    code: ClassVar[str] = "WAX-8003"
    category: ClassVar[ErrorCategory] = ErrorCategory.DEPENDENCY_UNAVAILABLE
    retryability: ClassVar[Retryability] = Retryability.TRANSIENT
    default_message: ClassVar[str] = "The schedule store is unavailable"


class OccurrenceClaimError(SchedulingError):
    """A due occurrence was already claimed, or its schedule changed underneath."""

    code: ClassVar[str] = "WAX-8004"
    category: ClassVar[ErrorCategory] = ErrorCategory.CONFLICT
    default_message: ClassVar[str] = "The scheduled occurrence could not be claimed"


class DispatchError(SchedulingError):
    """A due occurrence could not be handed to background execution."""

    code: ClassVar[str] = "WAX-8005"
    category: ClassVar[ErrorCategory] = ErrorCategory.DEPENDENCY_UNAVAILABLE
    retryability: ClassVar[Retryability] = Retryability.TRANSIENT
    default_message: ClassVar[str] = "The due occurrence could not be dispatched"


class SchedulingUnavailableError(SchedulingError):
    """The scheduling runtime is not started or has no usable store."""

    code: ClassVar[str] = "WAX-8006"
    category: ClassVar[ErrorCategory] = ErrorCategory.DEPENDENCY_UNAVAILABLE
    default_message: ClassVar[str] = "The scheduling runtime is unavailable"


class ScheduleNotFoundError(SchedulingError):
    """The requested schedule identity does not exist."""

    code: ClassVar[str] = "WAX-8007"
    category: ClassVar[ErrorCategory] = ErrorCategory.NOT_FOUND
    default_message: ClassVar[str] = "The schedule does not exist"


class ScheduleConflictError(SchedulingError):
    """A schedule with this identity already exists."""

    code: ClassVar[str] = "WAX-8009"
    category: ClassVar[ErrorCategory] = ErrorCategory.CONFLICT
    default_message: ClassVar[str] = "A schedule with this identity already exists"


class UnsafeSchedulingConfigurationError(SchedulingError):
    """Volatile scheduling storage was selected for a durable environment."""

    code: ClassVar[str] = "WAX-8008"
    category: ClassVar[ErrorCategory] = ErrorCategory.CONFIGURATION
    default_message: ClassVar[str] = (
        "In-memory scheduling storage is restricted to development and testing"
    )

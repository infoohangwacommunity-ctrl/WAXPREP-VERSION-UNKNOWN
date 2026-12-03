"""Independent scheduling infrastructure.

Responsibilities:

* schedule definitions, policies and stable occurrence identity (``models``);
* time-zone-aware, DST-correct recurrence calculation (``recurrence``);
* open-world schedule contribution and runtime management (``registry``);
* a persistence protocol that durable adapters may implement, plus the current
  volatile in-memory development adapter (``store``, ``memory``);
* the due-occurrence dispatch handoff into background execution (``dispatch``);
* the scheduling runtime that evaluates due occurrences (``runtime``);
* an injected clock (``clock``) and typed failures (``errors``).

Boundaries
----------
This package owns *when* work becomes due. It does **not** execute work: due
occurrences are handed to the ``BackgroundRuntime`` as validated message envelopes.
It contains no product schedules, no dashboard, no HTTP API, no workflow engine,
no retry engine and no second lifecycle/DI system. It never imports the
composition root, the ASGI entrypoint, configuration, the broker or Taskiq — the
concrete store and background runtime are supplied by the composition root and
the process is driven by ``waxprep.scheduler``.
"""

from waxprep.scheduling.clock import Clock, SystemClock
from waxprep.scheduling.dispatch import DueOccurrenceDispatcher, make_claim
from waxprep.scheduling.errors import (
    DispatchError,
    OccurrenceClaimError,
    ScheduleConflictError,
    ScheduleDefinitionError,
    ScheduleNotFoundError,
    ScheduleRegistrationError,
    ScheduleStoreError,
    SchedulingError,
    SchedulingUnavailableError,
    UnsafeSchedulingConfigurationError,
)
from waxprep.scheduling.memory import InMemoryScheduleStore
from waxprep.scheduling.models import (
    MisfirePolicy,
    OccurrenceStatus,
    OverlapPolicy,
    ScheduleDefinition,
    ScheduleKind,
    ScheduleOccurrence,
    SchedulePolicy,
    ScheduleRecord,
    ScheduleState,
    ScheduleTarget,
    derive_occurrence_id,
    derive_schedule_id,
)
from waxprep.scheduling.recurrence import (
    CronExpression,
    next_occurrence,
    occurrences_between,
    parse_cron,
    zone_for,
)
from waxprep.scheduling.registry import (
    ScheduleBuilder,
    ScheduleContributor,
    ScheduleManager,
    ScheduleSpec,
)
from waxprep.scheduling.runtime import SchedulingRuntime
from waxprep.scheduling.store import ScheduleStore

__all__ = [
    "Clock",
    "CronExpression",
    "DispatchError",
    "DueOccurrenceDispatcher",
    "InMemoryScheduleStore",
    "MisfirePolicy",
    "OccurrenceClaimError",
    "OccurrenceStatus",
    "OverlapPolicy",
    "ScheduleBuilder",
    "ScheduleConflictError",
    "ScheduleContributor",
    "ScheduleDefinition",
    "ScheduleDefinitionError",
    "ScheduleKind",
    "ScheduleManager",
    "ScheduleNotFoundError",
    "ScheduleOccurrence",
    "SchedulePolicy",
    "ScheduleRecord",
    "ScheduleRegistrationError",
    "ScheduleSpec",
    "ScheduleState",
    "ScheduleStore",
    "ScheduleStoreError",
    "ScheduleTarget",
    "SchedulingError",
    "SchedulingRuntime",
    "SchedulingUnavailableError",
    "SystemClock",
    "UnsafeSchedulingConfigurationError",
    "derive_occurrence_id",
    "derive_schedule_id",
    "make_claim",
    "next_occurrence",
    "occurrences_between",
    "parse_cron",
    "zone_for",
]

"""Schedule persistence seam (Stage 20).

The scheduler stores durable schedule state through this interface and never
speaks to a database driver directly. That keeps the storage engine replaceable
(PostgreSQL, Redis, an in-memory test double) without touching recurrence,
dispatch or lifecycle code, and it keeps the "durable vs volatile" decision in
the composition root rather than scattered through the runtime.

The interface is deliberately *small and atomic*. The hard part of scheduling is
not reading a row; it is the distributed handoff in
:mod:`waxprep.scheduling.dispatch`. So the store exposes exactly the atomic
primitives that handoff needs:

* ``claim_occurrence`` — atomically record an occurrence as owned by one
  scheduler, or report that someone else already owns it. This is what makes a
  duplicate dispatch impossible even with several scheduler processes.
* ``finalise_occurrence`` — record the terminal outcome after dispatch.

An implementation that cannot provide those two operations atomically (e.g. a
store without a uniqueness constraint or a transaction) must not claim durable
production support. The in-memory adapter provides them with a single lock.
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from waxprep.scheduling.models import ScheduleOccurrence, ScheduleRecord


class ScheduleStore(Protocol):
    """Durable persistence boundary for schedules and their occurrences."""

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def save_schedule(self, record: ScheduleRecord) -> None:
        """Insert or replace a schedule by its stable identity (name)."""
        ...

    async def get_schedule(self, name: str) -> ScheduleRecord | None: ...

    async def list_schedules(self) -> tuple[ScheduleRecord, ...]:
        """Return every persisted schedule, ordered by name for determinism."""
        ...

    async def delete_schedule(self, name: str) -> bool:
        """Remove a schedule and its occurrence records; return whether it existed."""
        ...

    async def claim_occurrence(self, occurrence: ScheduleOccurrence) -> bool:
        """Atomically claim a due occurrence for dispatch.

        Returns ``True`` when this caller now owns the occurrence, ``False`` when
        an unexpired claim already exists (another scheduler owns it). A claim
        whose lease has expired is reclaimable, which is how an interrupted
        dispatcher's occurrence is recovered.
        """
        ...

    async def finalise_occurrence(self, occurrence: ScheduleOccurrence) -> None:
        """Persist the terminal outcome of a claimed occurrence."""
        ...

    async def get_occurrence(
        self, schedule_name: str, scheduled_for: datetime
    ) -> ScheduleOccurrence | None: ...

    async def has_unsettled_occurrence(self, schedule_name: str) -> bool:
        """True when a predecessor occurrence is claimed but not yet dispatched.

        Used by the ``SKIP`` overlap policy to decide whether a new occurrence
        should be suppressed. Volatile stores may return ``False`` always.
        """
        ...

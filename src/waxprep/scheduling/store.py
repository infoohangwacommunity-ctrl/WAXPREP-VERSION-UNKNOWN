"""Persistence contract for schedules, occurrences, claims and tombstones.

The scheduler uses this interface rather than speaking to a database driver.
Implementations may provide durable or volatile storage; durability is a declared
property of each implementation, not a guarantee of this protocol. The current
in-memory adapter is volatile and intended for development/testing. Composition
selects the implementation and rejects a non-durable store in durable
environments. This keeps storage replaceable without changing recurrence,
dispatch or lifecycle behavior.

The interface is deliberately *small and atomic*. The hard part of scheduling is
not reading a row; it is the distributed handoff in
:mod:`waxprep.scheduling.dispatch`. So the store exposes exactly the atomic
primitives that handoff needs:

* ``claim_occurrence`` — atomically record an occurrence as owned by one
  scheduler, or report that someone else already owns it. Each successful claim
  increments the occurrence's ``fence``, so ownership is expressible as a token.
* ``finalise_occurrence`` — record the terminal outcome after dispatch, **only if
  the caller still holds the current fence**. A slow scheduler whose lease was
  recovered by another process therefore cannot overwrite the newer state.
* ``compare_and_swap_schedule`` — advance a schedule's progress against the
  ``revision`` it read. Schedule-state updates are not "last write wins".

Concurrency guarantees an implementation must honour
-----------------------------------------------------
1. Claim and finalise are atomic per occurrence identity.
2. Finalising with a stale ``fence`` is rejected, not applied.
3. A schedule update only applies when its ``expected_revision`` matches.
4. Lease liveness is judged **only** from the timestamps in the supplied data
   (``claimed_at`` / ``lease_expires_at``), never from ambient time, so the store
   never introduces a second, hidden clock. Cross-host clock skew therefore does
   not change what the store considers expired — it changes what a *scheduler*
   proposes. Deployments therefore need synchronised clocks (NTP/PTP) and a lease
   comfortably longer than the worst-case skew and processing time.
5. ``durable`` must be ``True`` only for storage whose state survives a process
   restart. The composition root refuses a non-durable store in a durable
   environment, even when it arrives through a factory.

An implementation that cannot provide these primitives atomically (e.g. a store
without a uniqueness constraint or a transaction) must not claim durable support.
The in-memory adapter provides them with a single lock and declares itself
non-durable.
"""

from __future__ import annotations

from datetime import datetime
from typing import Protocol

from waxprep.scheduling.models import ScheduleOccurrence, ScheduleRecord


class ScheduleStore(Protocol):
    """Persistence boundary for schedules and their occurrences."""

    @property
    def durable(self) -> bool:
        """True only for storage that survives a process restart."""
        ...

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
        """Remove a schedule and its occurrence records; return whether it existed.

        The deletion must leave a **tombstone**: a durable marker that this
        identity was deliberately removed. Reconciliation reads it so a schedule
        that is still declared by a contributor is not silently resurrected on the
        next start. A store that cannot persist a tombstone therefore cannot
        honour the deletion semantics the scheduler documents.
        """
        ...

    async def is_deleted(self, name: str) -> bool:
        """True when ``name`` was deliberately deleted and not since recreated.

        Volatile stores may always return ``False`` because a restart erases both
        the schedule and the tombstone; a durable store must persist the marker.
        """
        ...

    async def claim_occurrence(self, occurrence: ScheduleOccurrence) -> int | None:
        """Atomically claim a due occurrence for dispatch.

        Returns the **fence** this caller now holds — a value greater than every
        fence previously issued for that occurrence — or ``None`` when an
        unexpired claim already exists (another scheduler owns it). The caller
        must present this fence to :meth:`finalise_occurrence`.

        A claim whose lease has expired is reclaimable, which is how an
        interrupted dispatcher's occurrence is recovered: the recovery takes a
        higher fence, making a late finalise from the interrupted dispatcher fail
        instead of overwriting the recovery.
        """
        ...

    async def finalise_occurrence(self, occurrence: ScheduleOccurrence) -> bool:
        """Persist the terminal outcome, but only for the current fence holder.

        Returns ``True`` when the outcome was recorded. Returns ``False`` when the
        caller's ``fence`` is stale — another scheduler reclaimed the occurrence
        while this one was slow — in which case nothing is overwritten.
        """
        ...

    async def compare_and_swap_schedule(
        self, record: ScheduleRecord, *, expected_revision: int
    ) -> bool:
        """Apply ``record`` only when the stored revision matches ``expected_revision``.

        Returns ``True`` on success. Returns ``False`` when the schedule changed
        underneath the caller (paused, resumed, replaced, deleted) or no longer
        exists; the caller re-reads instead of clobbering newer state.

        On success the stored record's ``revision`` becomes ``expected_revision + 1``.
        """
        ...

    async def get_occurrence(
        self, schedule_name: str, scheduled_for: datetime
    ) -> ScheduleOccurrence | None: ...

    async def has_unsettled_occurrence(
        self, schedule_name: str, *, now: datetime | None = None
    ) -> bool:
        """True when a predecessor occurrence is claimed by a *live* lease.

        Used by the ``SKIP`` overlap policy to decide whether a new occurrence
        should be suppressed. A claim whose lease already expired is not settled,
        but it is not *in flight* either: the previous scheduler is presumed dead,
        so it must neither block a retry nor be missed. Passing ``now`` therefore
        makes "unsettled" mean "another live scheduler still owns this", which is
        the only reading under which a crash mid-dispatch can be recovered while
        this store still protects ``SKIP``. Stores that cannot judge liveness may
        return ``False`` always; the claim's own lease check still refuses a
        second claim while a lease is live.

        ``now=None`` is the legacy reading — "claimed at all", regardless of
        liveness — kept only for callers with no clock to judge against. A
        scheduler must pass ``now``, or an expired claim would suppress the
        recovery of its own occurrence.
        """
        ...

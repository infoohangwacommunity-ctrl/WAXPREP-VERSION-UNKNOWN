"""In-memory schedule store (Stage 20) — development/test only.

This is the reference implementation of the :class:`~waxprep.scheduling.store.
ScheduleStore` contract. It is deliberately **not** durable: state lives in the
process and disappears on restart. The composition root refuses to select it
outside development/testing, so production cannot silently start with volatile
scheduling.

It still implements the full atomic contract — claim with a fencing token,
fence-checked finalisation and revision-checked schedule updates — with a single
``asyncio.Lock`` standing in for the database transaction a real adapter would
use. That makes it a genuine behavioural test double: the concurrency and
de-duplication tests exercise the same contract a PostgreSQL adapter must honour.

Lifecycle is enforced. Every operation other than ``start``/``stop`` refuses to
run before ``start()``, so a caller that materialises schedules before starting
the store fails loudly here instead of silently succeeding and then breaking
against a real database that needs its connection and schema ready first.

Occurrence records are bounded to avoid unbounded growth in long test runs;
finalised occurrences beyond the retention window are pruned oldest-first.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from waxprep.scheduling.errors import ScheduleStoreError
from waxprep.scheduling.models import (
    OccurrenceStatus,
    ScheduleOccurrence,
    ScheduleRecord,
    evolve,
)

_DEFAULT_RETENTION = 10_000
_EPOCH = datetime.min.replace(tzinfo=UTC)


def _key(schedule_name: str, scheduled_for: datetime) -> tuple[str, datetime]:
    return schedule_name, scheduled_for.astimezone(UTC)


class InMemoryScheduleStore:
    """Volatile, lock-protected, atomically-claiming schedule store."""

    def __init__(self, *, retention: int = _DEFAULT_RETENTION) -> None:
        if retention < 1:
            raise ValueError("retention must be at least 1")
        self._schedules: dict[str, ScheduleRecord] = {}
        # Deliberate deletions, so reconciliation does not resurrect a schedule a
        # contributor still declares. Kept in-process here; a durable adapter
        # persists the same marker (the ``is_deleted`` contract).
        self._deleted: set[str] = set()
        self._occurrences: dict[tuple[str, datetime], ScheduleOccurrence] = {}
        self._lock = asyncio.Lock()
        self._retention = retention
        self._started = False

    # ── lifecycle ───────────────────────────────────────────────────────────
    async def start(self) -> None:
        self._started = True

    async def stop(self) -> None:
        self._started = False

    @property
    def started(self) -> bool:
        return self._started

    @property
    def durable(self) -> bool:
        """False: this store's state lives in the process and dies with it."""
        return False

    @classmethod
    def started_for_testing(cls, **kwargs: Any) -> InMemoryScheduleStore:
        """Build a store that is already started.

        For synchronous test helpers that cannot ``await store.start()``. The
        lifecycle guard stays active for every other construction path.
        """
        store = cls(**kwargs)
        store._started = True
        return store

    def _require_started(self, operation: str) -> None:
        if not self._started:
            raise ScheduleStoreError(
                "The schedule store was used before it was started",
                context={"operation": operation},
            )

    # ── schedules ───────────────────────────────────────────────────────────
    async def save_schedule(self, record: ScheduleRecord) -> None:
        self._require_started("save_schedule")
        async with self._lock:
            self._schedules[record.name] = record
            # An explicit create after a delete is a deliberate revival, not a
            # resurrection by reconciliation, so the tombstone is cleared.
            self._deleted.discard(record.name)

    async def compare_and_swap_schedule(
        self, record: ScheduleRecord, *, expected_revision: int
    ) -> bool:
        self._require_started("compare_and_swap_schedule")
        async with self._lock:
            current = self._schedules.get(record.name)
            if current is None or current.revision != expected_revision:
                return False
            self._schedules[record.name] = evolve(record, revision=expected_revision + 1)
            return True

    async def get_schedule(self, name: str) -> ScheduleRecord | None:
        self._require_started("get_schedule")
        async with self._lock:
            return self._schedules.get(name)

    async def list_schedules(self) -> tuple[ScheduleRecord, ...]:
        self._require_started("list_schedules")
        async with self._lock:
            return tuple(self._schedules[name] for name in sorted(self._schedules))

    async def delete_schedule(self, name: str) -> bool:
        self._require_started("delete_schedule")
        async with self._lock:
            existed = self._schedules.pop(name, None) is not None
            for key in [key for key in self._occurrences if key[0] == name]:
                del self._occurrences[key]
            if existed:
                self._deleted.add(name)
            return existed

    async def is_deleted(self, name: str) -> bool:
        self._require_started("is_deleted")
        async with self._lock:
            return name in self._deleted

    # ── occurrences ─────────────────────────────────────────────────────────
    async def claim_occurrence(self, occurrence: ScheduleOccurrence) -> int | None:
        self._require_started("claim_occurrence")
        async with self._lock:
            # The store judges lease liveness from the claimer's own clock stamp
            # (``claimed_at``), never from ambient time. That keeps claim
            # atomicity a pure function of the data the runtime supplied, so the
            # same contract holds under a frozen test clock and in production.
            now = occurrence.claimed_at or _EPOCH
            key = _key(occurrence.schedule_name, occurrence.scheduled_for)
            existing = self._occurrences.get(key)
            previous_fence = 0
            if existing is not None:
                if existing.status in {OccurrenceStatus.DISPATCHED, OccurrenceStatus.SKIPPED}:
                    return None
                # A live, unexpired claim belongs to another scheduler: refuse.
                if (
                    existing.status is OccurrenceStatus.CLAIMED
                    and existing.lease_expires_at is not None
                    and existing.lease_expires_at > now
                ):
                    return None
                # Otherwise the previous claim is FAILED or its lease expired:
                # reclaim it, taking a strictly higher fence.
                previous_fence = existing.fence
            fence = previous_fence + 1
            self._occurrences[key] = evolve(occurrence, fence=fence)
            self._prune_locked()
            return fence

    async def finalise_occurrence(self, occurrence: ScheduleOccurrence) -> bool:
        self._require_started("finalise_occurrence")
        async with self._lock:
            key = _key(occurrence.schedule_name, occurrence.scheduled_for)
            existing = self._occurrences.get(key)
            if existing is None:
                raise KeyError(
                    f"occurrence {occurrence.schedule_name}@{occurrence.scheduled_for} "
                    "was never claimed"
                )
            # Stale owner: the claim was reclaimed, so a different fence owns it
            # now. Refusing here is what stops a slow scheduler from overwriting
            # a newer claim's state.
            if existing.fence != occurrence.fence:
                return False
            self._occurrences[key] = occurrence
            return True

    async def get_occurrence(
        self, schedule_name: str, scheduled_for: datetime
    ) -> ScheduleOccurrence | None:
        self._require_started("get_occurrence")
        async with self._lock:
            return self._occurrences.get(_key(schedule_name, scheduled_for))

    async def has_unsettled_occurrence(
        self, schedule_name: str, *, now: datetime | None = None
    ) -> bool:
        self._require_started("has_unsettled_occurrence")
        # Liveness is judged from the lease stamp the claim carries, exactly as
        # ``claim_occurrence`` does — the two must never disagree, or SKIP would
        # suppress a firing that the claim path would happily reclaim. A claim
        # left behind by a crashed scheduler therefore stops counting as in
        # flight once its lease lapses. ``None`` keeps the older "any claim at
        # all" reading for callers that do not supply a clock.
        instant = now or _EPOCH
        async with self._lock:
            return any(
                occurrence.schedule_name == schedule_name
                and occurrence.status is OccurrenceStatus.CLAIMED
                and (
                    now is None
                    or (
                        occurrence.lease_expires_at is not None
                        and occurrence.lease_expires_at > instant
                    )
                )
                for occurrence in self._occurrences.values()
            )

    def _prune_locked(self) -> None:
        if len(self._occurrences) <= self._retention:
            return
        terminal = sorted(
            (
                (key, occurrence)
                for key, occurrence in self._occurrences.items()
                if occurrence.terminal
            ),
            key=lambda item: item[0][1],
        )
        overflow = len(self._occurrences) - self._retention
        for key, _occurrence in terminal[:overflow]:
            del self._occurrences[key]

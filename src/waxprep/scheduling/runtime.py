"""Scheduling runtime for due-occurrence evaluation and dispatch.

The runtime answers one question, repeatedly and cheaply: *which occurrences are
due now, and what should happen to each?* It owns recurrence evaluation, the
policy decisions and the dispatch handoff. It does **not** own scheduling
expressions (``recurrence``), storage (``store``), background submission or process lifecycle; those are seams it is given.

Per schedule, one :meth:`SchedulingRuntime.tick` performs:

1. read the persisted record; skip anything not ``ACTIVE``;
2. if ``next_due_at`` is in the future, nothing is due;
3. otherwise gather due instants — the single due instant for ``SKIP`` misfire, or
   a bounded set of missed instants for ``CATCH_UP``;
4. apply the overlap policy and the occurrence ``expiration_seconds`` bound;
5. for each surviving instant: claim it (atomic, de-duplicating), then dispatch
   it through the background boundary, then finalise the outcome;
6. advance ``next_due_at`` to the next occurrence after the last instant consumed,
   or mark the schedule ``COMPLETED`` when recurrence has ended.

Every step is a separate await against a seam. With a durable
``ScheduleStore``, an interrupted tick is recoverable: the claim persists, the
cursor advances only after the outcome is recorded, and a crash leaves a
reclaimable claim rather than a lost occurrence. The shipped in-memory store does
not survive process restart, so this recovery guarantee requires a durable adapter
selected by composition. See :mod:`waxprep.scheduling.dispatch` for the handoff
argument.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import structlog

from waxprep.scheduling.clock import Clock, SystemClock
from waxprep.scheduling.dispatch import DueOccurrenceDispatcher, make_claim
from waxprep.scheduling.models import (
    MisfirePolicy,
    OccurrenceStatus,
    OverlapPolicy,
    ScheduleOccurrence,
    ScheduleRecord,
    ScheduleState,
    evolve,
)
from waxprep.scheduling.recurrence import next_occurrence, occurrences_between
from waxprep.scheduling.store import ScheduleStore

logger = structlog.get_logger()

_DEFAULT_LEASE_SECONDS = 300
# The lease is widened by this budget so a scheduler whose clock runs ahead
# cannot reclaim a claim that is still live. See ``store.py`` for the reasoning.
_DEFAULT_CLOCK_SKEW_SECONDS = 0


class SchedulingRuntime:
    """Evaluate due occurrences and dispatch them through the background boundary."""

    def __init__(
        self,
        *,
        store: ScheduleStore,
        dispatcher: DueOccurrenceDispatcher,
        clock: Clock | None = None,
        owner: str = "scheduler",
        lease_seconds: int = _DEFAULT_LEASE_SECONDS,
        clock_skew_seconds: int = _DEFAULT_CLOCK_SKEW_SECONDS,
    ) -> None:
        if lease_seconds < 1:
            raise ValueError("lease_seconds must be positive")
        if clock_skew_seconds < 0:
            raise ValueError("clock_skew_seconds must not be negative")
        self._store = store
        self._dispatcher = dispatcher
        self._clock: Clock = clock or SystemClock()
        self._owner = owner
        self._lease_seconds = lease_seconds
        self._clock_skew_seconds = clock_skew_seconds
        self._wake = asyncio.Event()
        self._stop = asyncio.Event()

    # ── control ─────────────────────────────────────────────────────────────
    def wake(self) -> None:
        """Ask the poll loop to evaluate immediately (a schedule was added)."""
        self._wake.set()

    def request_stop(self) -> None:
        self._stop.set()
        self._wake.set()

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    async def wait_for_work(self, poll_seconds: float) -> None:
        """Block until woken, stopped, or the poll interval elapses."""
        try:
            await asyncio.wait_for(self._wake.wait(), timeout=poll_seconds)
        except TimeoutError:
            pass
        finally:
            self._wake.clear()

    # ── one scheduling pass ─────────────────────────────────────────────────
    async def tick(self, *, now: datetime | None = None) -> tuple[ScheduleOccurrence, ...]:
        """Evaluate every persisted schedule once; return occurrences acted on.

        Exposed (rather than hidden inside a loop) so the whole scheduling
        decision — recurrence, policies, claim, dispatch, cursor advance — can be
        tested deterministically without a running process.
        """
        supplied_now = self._clock.now() if now is None else now
        if not isinstance(supplied_now, datetime) or supplied_now.utcoffset() is None:
            raise ValueError("tick now must be a timezone-aware datetime")
        instant = supplied_now.astimezone(UTC)
        acted: list[ScheduleOccurrence] = []
        for record in await self._store.list_schedules():
            if record.state is not ScheduleState.ACTIVE:
                continue
            due = self._due_instants(record, instant)
            if not due:
                # A schedule whose recurrence has ended but which consumed nothing
                # this tick (e.g. it was already past ``end_at`` at startup) must
                # still be closed out rather than left ACTIVE forever.
                if self._recurrence_finished(record, instant):
                    await self._mark_completed(record, instant)
                continue
            last_consumed = due[-1]
            for scheduled_for in due:
                outcome = await self._handle_instant(record, scheduled_for, instant)
                if outcome is not None:
                    acted.append(outcome)
            await self._advance(record, last_consumed, instant)
        return tuple(acted)

    def _recurrence_finished(self, record: ScheduleRecord, now: datetime) -> bool:
        """True when the schedule has no pending occurrence left to dispatch."""
        cursor = record.next_due_at
        if cursor is None:
            # No pending cursor: recurrence has already ended.
            return True
        if cursor > now:
            # Still scheduled in the future; not finished.
            return False
        return next_occurrence(record.definition, cursor - timedelta(microseconds=1)) is None

    async def _mark_completed(self, record: ScheduleRecord, now: datetime) -> None:
        if record.state is ScheduleState.COMPLETED:
            return
        completed = evolve(record, state=ScheduleState.COMPLETED, updated_at=now)
        if not await self._store.compare_and_swap_schedule(
            completed, expected_revision=record.revision
        ):
            logger.info(
                "schedule_completion_not_applied",
                schedule=record.name,
                expected_revision=record.revision,
            )
            return
        logger.info("schedule_completed", schedule=record.name)

    def _due_instants(self, record: ScheduleRecord, now: datetime) -> tuple[datetime, ...]:
        """Return the due instants to act on for one tick, honouring misfire policy.

        ``next_due_at`` is the stored cursor of the next occurrence to consume and
        is inclusive: ``occurrences_between`` is exclusive of its lower bound, so
        it is shifted back by one microsecond to make the stored instant eligible.
        """
        # A null cursor means "no pending occurrence". Falling back to a fresh
        # ``first_occurrence`` here would resurrect a consumed instant, so the
        # absence of a cursor is authoritative: nothing is due.
        cursor = record.next_due_at
        if cursor is None or cursor > now:
            return ()
        limit = record.policy.max_catch_up if record.policy.misfire is MisfirePolicy.CATCH_UP else 1
        return occurrences_between(
            record.definition,
            cursor - timedelta(microseconds=1),
            now,
            limit=limit,
        )

    async def _handle_instant(
        self, record: ScheduleRecord, scheduled_for: datetime, now: datetime
    ) -> ScheduleOccurrence | None:
        if self._expired(record, scheduled_for, now):
            return await self._record_skip(record, scheduled_for, now, "expired")
        if record.policy.overlap is OverlapPolicy.SKIP:
            # Only a *live* lease counts as in flight. An expired claim belongs to
            # a scheduler presumed dead; treating it as overlap would suppress
            # recovery of the very instant whose dispatch was interrupted.
            if await self._store.has_unsettled_occurrence(record.name, now=now):
                return await self._record_skip(record, scheduled_for, now, "overlap")
        claim = make_claim(
            record,
            scheduled_for,
            owner=self._owner,
            now=now,
            lease_seconds=self._lease_seconds,
            clock_skew_seconds=self._clock_skew_seconds,
        )
        fence = await self._store.claim_occurrence(claim)
        if fence is None:
            logger.debug(
                "schedule_occurrence_already_claimed",
                schedule=record.name,
                scheduled_for=scheduled_for.isoformat(),
            )
            return None
        held = evolve(claim, fence=fence)
        try:
            job_id = await self._dispatcher.dispatch(record, held)
        except Exception as exc:  # noqa: BLE001 - dispatch boundary records and re-raises
            failed = evolve(held, status=OccurrenceStatus.FAILED, last_error=type(exc).__name__)
            await self._finalise(record, failed)
            logger.error(
                "schedule_occurrence_dispatch_failed",
                schedule=record.name,
                scheduled_for=scheduled_for.isoformat(),
                error_type=type(exc).__name__,
            )
            raise
        dispatched = evolve(held, status=OccurrenceStatus.DISPATCHED, dispatched_job_id=job_id)
        await self._finalise(record, dispatched)
        return dispatched

    def _expired(self, record: ScheduleRecord, scheduled_for: datetime, now: datetime) -> bool:
        limit = record.policy.expiration_seconds
        return limit is not None and (now - scheduled_for) > timedelta(seconds=limit)

    async def _record_skip(
        self, record: ScheduleRecord, scheduled_for: datetime, now: datetime, reason: str
    ) -> ScheduleOccurrence | None:
        skipped = ScheduleOccurrence(
            schedule_name=record.name,
            scheduled_for=scheduled_for,
            status=OccurrenceStatus.SKIPPED,
            claimed_by=self._owner,
            claimed_at=now,
            last_error=f"skipped:{reason}",
        )
        fence = await self._store.claim_occurrence(skipped)
        if fence is None:
            return None
        await self._finalise(record, evolve(skipped, fence=fence))
        logger.info(
            "schedule_occurrence_skipped",
            schedule=record.name,
            scheduled_for=scheduled_for.isoformat(),
            reason=reason,
        )
        return skipped

    async def _finalise(self, record: ScheduleRecord, occurrence: ScheduleOccurrence) -> None:
        """Record a terminal outcome, tolerating a lost lease.

        ``False`` means another scheduler reclaimed this occurrence while we were
        dispatching (our lease expired). Our outcome is then stale by definition,
        so it is logged and dropped rather than written over the winner's state.
        """
        if not await self._store.finalise_occurrence(occurrence):
            logger.warning(
                "schedule_occurrence_fence_lost",
                schedule=record.name,
                scheduled_for=occurrence.scheduled_for.isoformat(),
                fence=occurrence.fence,
            )

    async def _advance(
        self, record: ScheduleRecord, last_consumed: datetime, now: datetime
    ) -> None:
        # ``next_occurrence`` already returns None once ``end_at`` excludes the
        # successor, so completion has a single source of truth here.
        following = next_occurrence(record.definition, last_consumed)
        state = ScheduleState.COMPLETED if following is None else record.state
        updated = evolve(
            record,
            next_due_at=following,
            last_occurrence_at=last_consumed,
            updated_at=now,
            state=state,
        )
        # Progress is compare-and-swap, not last-write-wins: if the record changed
        # while this tick ran (paused, replaced, deleted, or advanced by another
        # scheduler) the stale cursor is discarded instead of clobbering it.
        if not await self._store.compare_and_swap_schedule(
            updated, expected_revision=record.revision
        ):
            logger.info(
                "schedule_progress_not_advanced",
                schedule=record.name,
                expected_revision=record.revision,
            )
            return
        if state is ScheduleState.COMPLETED:
            logger.info("schedule_completed", schedule=record.name)

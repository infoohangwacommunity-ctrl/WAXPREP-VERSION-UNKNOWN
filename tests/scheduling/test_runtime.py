"""Stage 20 — scheduling runtime behaviour.

Covers the decision surface the runtime owns: due detection, misfire/overlap
policies, expiration, dispatch handoff, cursor advance and completion. The
Stage 19 boundary is satisfied by a small recording double that implements the
real ``BackgroundRuntime`` protocol, so dispatch is exercised through its true
seam rather than a mock of scheduling internals.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from waxprep.contracts.envelopes import MessageEnvelope
from waxprep.scheduling.clock import FrozenClock
from waxprep.scheduling.dispatch import DueOccurrenceDispatcher
from waxprep.scheduling.errors import DispatchError
from waxprep.scheduling.memory import InMemoryScheduleStore
from waxprep.scheduling.models import (
    MisfirePolicy,
    OccurrenceStatus,
    OverlapPolicy,
    ScheduleDefinition,
    ScheduleKind,
    SchedulePolicy,
    ScheduleState,
    ScheduleTarget,
)
from waxprep.scheduling.registry import ScheduleManager, ScheduleSpec
from waxprep.scheduling.runtime import SchedulingRuntime

pytestmark = pytest.mark.unit

START = datetime(2026, 1, 1, tzinfo=UTC)


class RecordingBackgroundRuntime:
    """Minimal real implementation of the Stage 19 submission boundary."""

    def __init__(self, *, fail_with: BaseException | None = None) -> None:
        self.submitted: list[MessageEnvelope[Any]] = []
        self.active = False
        self._fail_with = fail_with

    async def start(self) -> None:
        self.active = True

    async def stop(self) -> None:
        self.active = False

    async def submit(self, envelope: MessageEnvelope[Any]) -> str:
        if self._fail_with is not None:
            raise self._fail_with
        self.submitted.append(envelope)
        return f"job-{len(self.submitted)}"


def target() -> ScheduleTarget:
    return ScheduleTarget(task_name="waxprep.test.run")


def interval_spec(
    name: str = "waxprep.test.schedule",
    seconds: int = 3600,
    *,
    start: datetime = START,
    **policy,
) -> ScheduleSpec:
    return ScheduleSpec(
        name=name,
        definition=ScheduleDefinition(
            kind=ScheduleKind.INTERVAL, start_at=start, interval_seconds=seconds
        ),
        target=target(),
        policy=SchedulePolicy(**policy),
    )


def build(
    background: RecordingBackgroundRuntime,
    *,
    clock: FrozenClock,
    store: InMemoryScheduleStore | None = None,
    owner: str = "test-scheduler",
    lease_seconds: int = 300,
) -> tuple[SchedulingRuntime, InMemoryScheduleStore, ScheduleManager]:
    resolved_store = store or InMemoryScheduleStore()
    runtime = SchedulingRuntime(
        store=resolved_store,
        dispatcher=DueOccurrenceDispatcher(background),
        clock=clock,
        owner=owner,
        lease_seconds=lease_seconds,
    )
    manager = ScheduleManager(store=resolved_store, clock=clock)
    return runtime, resolved_store, manager


class TestDispatch:
    def test_due_occurrence_is_dispatched_through_stage19_boundary(self):
        clock = FrozenClock(START)
        background = RecordingBackgroundRuntime()

        async def scenario():
            runtime, _store, manager = build(background, clock=clock)
            await manager.create(interval_spec(seconds=60))
            acted = await runtime.tick(now=START)
            assert len(acted) == 1
            assert acted[0].status is OccurrenceStatus.DISPATCHED
            assert acted[0].dispatched_job_id == "job-1"
            assert len(background.submitted) == 1

        asyncio.run(scenario())

    def test_envelope_carries_stable_identity_and_task(self):
        clock = FrozenClock(START)

        async def scenario():
            background = RecordingBackgroundRuntime()
            runtime, _store, manager = build(background, clock=clock)
            await manager.create(interval_spec())
            await runtime.tick(now=START)
            envelope = background.submitted[0]
            assert envelope.message_type == "waxprep.test.run"
            assert envelope.metadata["x-schedule"] == "waxprep.test.schedule"
            assert envelope.metadata["x-scheduled-for"] == START.isoformat()

        asyncio.run(scenario())

    def test_future_occurrence_not_dispatched(self):
        clock = FrozenClock(START)
        background = RecordingBackgroundRuntime()

        async def scenario():
            runtime, _store, manager = build(background, clock=clock)
            await manager.create(interval_spec(start=START + timedelta(hours=2)))
            assert await runtime.tick(now=START) == ()
            assert background.submitted == []

        asyncio.run(scenario())

    def test_scheduler_does_not_execute_product_work(self):
        """The runtime only submits; it never imports or calls a business handler."""
        clock = FrozenClock(START)
        background = RecordingBackgroundRuntime()

        async def scenario():
            runtime, _store, manager = build(background, clock=clock)
            await manager.create(interval_spec())
            await runtime.tick(now=START)
            # Only submission happened; nothing was executed in this process.
            assert background.submitted and background.active is False

        asyncio.run(scenario())


class TestCursorAdvance:
    def test_next_due_advances_after_dispatch(self):
        clock = FrozenClock(START)

        async def scenario():
            background = RecordingBackgroundRuntime()
            runtime, store, manager = build(background, clock=clock)
            await manager.create(interval_spec(seconds=3600))
            await runtime.tick(now=START)
            record = await store.get_schedule("waxprep.test.schedule")
            assert record.next_due_at == START + timedelta(hours=1)
            assert record.last_occurrence_at == START

        asyncio.run(scenario())

    def test_repeated_ticks_do_not_redispatch_same_instant(self):
        clock = FrozenClock(START)

        async def scenario():
            background = RecordingBackgroundRuntime()
            runtime, _store, manager = build(background, clock=clock)
            await manager.create(interval_spec(seconds=3600))
            await runtime.tick(now=START)
            await runtime.tick(now=START)
            assert len(background.submitted) == 1

        asyncio.run(scenario())

    def test_one_time_schedule_completes_after_firing(self):
        clock = FrozenClock(START)

        async def scenario():
            background = RecordingBackgroundRuntime()
            runtime, store, manager = build(background, clock=clock)
            await manager.create(
                ScheduleSpec(
                    name="waxprep.test.once",
                    definition=ScheduleDefinition(kind=ScheduleKind.ONE_TIME, start_at=START),
                    target=target(),
                )
            )
            await runtime.tick(now=START)
            record = await store.get_schedule("waxprep.test.once")
            assert record.state is ScheduleState.COMPLETED

        asyncio.run(scenario())

    def test_one_time_already_past_is_created_completed(self):
        """A one-time instant already behind us has nothing to dispatch.

        Under the default SKIP misfire policy the schedule is created already
        ``COMPLETED`` rather than left ``ACTIVE`` with a null cursor (which would
        be indistinguishable from "not yet due").
        """
        clock = FrozenClock(START + timedelta(days=10))
        background = RecordingBackgroundRuntime()

        async def scenario():
            runtime, store, manager = build(background, clock=clock)
            record = await manager.create(
                ScheduleSpec(
                    name="waxprep.test.once",
                    definition=ScheduleDefinition(kind=ScheduleKind.ONE_TIME, start_at=START),
                    target=target(),
                )
            )
            assert record.state is ScheduleState.COMPLETED
            assert record.next_due_at is None
            # Nothing is dispatched, and a later tick does not resurrect it.
            assert await runtime.tick(now=START + timedelta(days=10)) == ()
            assert background.submitted == []
            assert (await store.get_schedule("waxprep.test.once")).state is (  # type: ignore[union-attr]
                ScheduleState.COMPLETED
            )

        asyncio.run(scenario())


class TestOverlap:
    def test_skip_policy_suppresses_when_previous_unsettled(self):
        clock = FrozenClock(START)
        background = RecordingBackgroundRuntime()

        async def scenario():
            runtime, store, manager = build(background, clock=clock)
            await manager.create(interval_spec(seconds=60, overlap=OverlapPolicy.SKIP))
            # Simulate a still-claimed predecessor from another dispatcher.
            from waxprep.scheduling.dispatch import make_claim

            record = await store.get_schedule("waxprep.test.schedule")
            assert record is not None
            await store.claim_occurrence(
                make_claim(record, START - timedelta(minutes=1), owner="other", now=START)
            )
            acted = await runtime.tick(now=START)
            assert acted[0].status is OccurrenceStatus.SKIPPED
            assert acted[0].last_error == "skipped:overlap"
            assert background.submitted == []

        asyncio.run(scenario())

    def test_allow_policy_dispatches_even_with_unsettled_predecessor(self):
        clock = FrozenClock(START)

        async def scenario():
            background = RecordingBackgroundRuntime()
            runtime, store, manager = build(background, clock=clock)
            await manager.create(interval_spec(seconds=60, overlap=OverlapPolicy.ALLOW))
            from waxprep.scheduling.dispatch import make_claim

            record = await store.get_schedule("waxprep.test.schedule")
            assert record is not None
            await store.claim_occurrence(
                make_claim(record, START - timedelta(minutes=1), owner="other", now=START)
            )
            acted = await runtime.tick(now=START)
            assert acted[0].status is OccurrenceStatus.DISPATCHED
            assert len(background.submitted) == 1

        asyncio.run(scenario())


class TestMisfire:
    def test_skip_misfire_consumes_only_the_cursor(self):
        clock = FrozenClock(START)

        async def scenario():
            background = RecordingBackgroundRuntime()
            runtime, store, manager = build(background, clock=clock)
            await manager.create(interval_spec(seconds=60))
            # Six minutes late: SKIP still fires only the earliest occurrence.
            await runtime.tick(now=START + timedelta(minutes=6))
            assert len(background.submitted) == 1
            record = await store.get_schedule("waxprep.test.schedule")
            assert record.last_occurrence_at == START

        asyncio.run(scenario())

    def test_catch_up_recovers_bounded_number_of_missed_occurrences(self):
        clock = FrozenClock(START)

        async def scenario():
            background = RecordingBackgroundRuntime()
            runtime, _store, manager = build(background, clock=clock)
            await manager.create(
                interval_spec(seconds=60, misfire=MisfirePolicy.CATCH_UP, max_catch_up=3)
            )
            await runtime.tick(now=START + timedelta(minutes=10))
            assert len(background.submitted) == 3

        asyncio.run(scenario())

    def test_catch_up_is_bounded_so_it_cannot_storm(self):
        clock = FrozenClock(START)

        async def scenario():
            background = RecordingBackgroundRuntime()
            runtime, _store, manager = build(background, clock=clock)
            await manager.create(
                interval_spec(seconds=1, misfire=MisfirePolicy.CATCH_UP, max_catch_up=5)
            )
            # 10000 missed seconds, but only 5 may be recovered per tick.
            await runtime.tick(now=START + timedelta(seconds=10_000))
            assert len(background.submitted) == 5

        asyncio.run(scenario())


class TestExpiration:
    def test_expired_occurrence_is_skipped(self):
        clock = FrozenClock(START)

        async def scenario():
            background = RecordingBackgroundRuntime()
            runtime, _store, manager = build(background, clock=clock)
            await manager.create(interval_spec(seconds=60, expiration_seconds=30))
            acted = await runtime.tick(now=START + timedelta(minutes=5))
            assert len(acted) == 1
            assert acted[0].status is OccurrenceStatus.SKIPPED
            assert acted[0].last_error == "skipped:expired"
            assert background.submitted == []

        asyncio.run(scenario())

    def test_unexpired_occurrence_dispatches(self):
        clock = FrozenClock(START)

        async def scenario():
            background = RecordingBackgroundRuntime()
            runtime, _store, manager = build(background, clock=clock)
            await manager.create(interval_spec(seconds=60, expiration_seconds=3600))
            await runtime.tick(now=START)
            assert len(background.submitted) == 1

        asyncio.run(scenario())


class TestDispatchFailure:
    def test_dispatch_failure_marks_occurrence_failed_and_raises(self):
        clock = FrozenClock(START)
        background = RecordingBackgroundRuntime(fail_with=RuntimeError("broker down"))

        async def scenario():
            runtime, store, manager = build(background, clock=clock)
            await manager.create(interval_spec())
            with pytest.raises(DispatchError):
                await runtime.tick(now=START)
            stored = await store.get_occurrence("waxprep.test.schedule", START)
            assert stored is not None
            assert stored.status is OccurrenceStatus.FAILED
            assert stored.last_error == "DispatchError"

        asyncio.run(scenario())

    def test_failed_occurrence_is_recovered_on_next_tick(self):
        clock = FrozenClock(START)

        async def scenario():
            background = RecordingBackgroundRuntime(fail_with=RuntimeError("broker down"))
            runtime, store, manager = build(background, clock=clock)
            await manager.create(interval_spec(seconds=60))
            with pytest.raises(DispatchError):
                await runtime.tick(now=START)
            # Broker recovers; the same occurrence is re-claimable and dispatches.
            background._fail_with = None
            await runtime.tick(now=START)
            stored = await store.get_occurrence("waxprep.test.schedule", START)
            assert stored is not None
            assert stored.status is OccurrenceStatus.DISPATCHED
            assert len(background.submitted) == 1

        asyncio.run(scenario())


class TestConcurrency:
    def test_two_schedulers_do_not_double_dispatch(self):
        clock = FrozenClock(START)

        async def scenario():
            store = InMemoryScheduleStore()
            first_bg = RecordingBackgroundRuntime()
            second_bg = RecordingBackgroundRuntime()
            first, _s, manager = build(first_bg, clock=clock, store=store, owner="scheduler-a")
            second, _s2, _m = build(second_bg, clock=clock, store=store, owner="scheduler-b")
            await manager.create(interval_spec(seconds=60))
            await asyncio.gather(
                first.tick(now=START),
                second.tick(now=START),
            )
            assert len(first_bg.submitted) + len(second_bg.submitted) == 1

        asyncio.run(scenario())

    def test_duplicate_occurrence_identity_is_deterministic(self):
        from waxprep.scheduling.models import derive_occurrence_id

        assert derive_occurrence_id("a.b", START) == derive_occurrence_id("a.b", START)


class TestControl:
    def test_stop_and_wake_signals(self):
        async def scenario():
            clock = FrozenClock(START)
            runtime, _store, _manager = build(RecordingBackgroundRuntime(), clock=clock)
            assert runtime.stopping is False
            runtime.wake()
            await asyncio.wait_for(runtime.wait_for_work(1), timeout=1)
            runtime.request_stop()
            assert runtime.stopping is True
            await asyncio.wait_for(runtime.wait_for_work(1), timeout=1)

        asyncio.run(scenario())

    def test_wait_for_work_times_out(self):
        async def scenario():
            runtime, _store, _manager = build(
                RecordingBackgroundRuntime(), clock=FrozenClock(START)
            )
            await runtime.wait_for_work(0.01)

        asyncio.run(scenario())

    def test_lease_seconds_must_be_positive(self):
        with pytest.raises(ValueError, match="lease_seconds"):
            SchedulingRuntime(
                store=InMemoryScheduleStore(),
                dispatcher=DueOccurrenceDispatcher(RecordingBackgroundRuntime()),
                lease_seconds=0,
            )

    def test_paused_schedule_is_not_evaluated(self):
        clock = FrozenClock(START)
        background = RecordingBackgroundRuntime()

        async def scenario():
            runtime, _store, manager = build(background, clock=clock)
            await manager.create(interval_spec())
            await manager.pause("waxprep.test.schedule")
            assert await runtime.tick(now=START) == ()
            assert background.submitted == []

        asyncio.run(scenario())

    def test_inactive_schedules_are_skipped(self):
        clock = FrozenClock(START)

        async def scenario():
            runtime, _store, manager = build(RecordingBackgroundRuntime(), clock=clock)
            await manager.create(interval_spec())
            await manager.pause("waxprep.test.schedule")
            # Even at a later instant a paused record produces nothing.
            assert await runtime.tick(now=START + timedelta(days=1)) == ()

        asyncio.run(scenario())

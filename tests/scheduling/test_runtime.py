"""Stage 20 — scheduling runtime behaviour.

Covers the decision surface the runtime owns: due detection, misfire/overlap
policies, expiration, dispatch handoff, cursor advance and completion. The
Stage 19 boundary is satisfied by a small recording double that implements the
real ``BackgroundRuntime`` protocol, so dispatch is exercised through its true
seam rather than a mock of scheduling internals.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from tests.support.stores import started_store
from waxprep.background.registry import JobHandler, JobRegistry
from waxprep.contracts.envelopes import MessageEnvelope
from waxprep.contracts.models.result import OperationResult, OperationStatus, OperationSuccess
from waxprep.contracts.models.schedule import ScheduledInvocation
from waxprep.contracts.validation import dump_contract, validate_contract
from waxprep.scheduling.clock import FrozenClock
from waxprep.scheduling.dispatch import DueOccurrenceDispatcher, make_claim
from waxprep.scheduling.errors import DispatchError
from waxprep.scheduling.memory import InMemoryScheduleStore
from waxprep.scheduling.models import (
    MisfirePolicy,
    OccurrenceStatus,
    OverlapPolicy,
    ScheduleDefinition,
    ScheduleKind,
    ScheduleOccurrence,
    SchedulePolicy,
    ScheduleState,
    ScheduleTarget,
    evolve,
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
    resolved_store = store or started_store(InMemoryScheduleStore)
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

    def test_declared_target_payload_reaches_the_dispatched_envelope(self):
        """The regression this guards: ``ScheduleTarget.payload`` used to be dropped.

        The envelope carried a generic success stub, so a schedule declaring
        parameters delivered none of them.
        """
        clock = FrozenClock(START)

        async def scenario():
            background = RecordingBackgroundRuntime()
            runtime, _store, manager = build(background, clock=clock)
            await manager.create(
                ScheduleSpec(
                    name="waxprep.test.schedule",
                    definition=ScheduleDefinition(
                        kind=ScheduleKind.INTERVAL, start_at=START, interval_seconds=3600
                    ),
                    target=ScheduleTarget(
                        task_name="waxprep.test.run",
                        payload={"student_id": "s-1", "attempts": 3},
                    ),
                )
            )
            await runtime.tick(now=START)
            payload = background.submitted[0].payload
            assert isinstance(payload, ScheduledInvocation)
            assert payload.task_name == "waxprep.test.run"
            assert payload.schedule_name == "waxprep.test.schedule"
            assert payload.scheduled_for == START
            assert dict(payload.parameters) == {"student_id": "s-1", "attempts": 3}

        asyncio.run(scenario())

    def test_scheduled_wrapper_reaches_a_registry_handler_as_declared(self):
        clock = FrozenClock(START)
        background = RecordingBackgroundRuntime()
        handled = []

        async def handler(envelope):
            await asyncio.sleep(0)
            assert isinstance(envelope.payload, ScheduledInvocation)
            handled.append((envelope.payload.task_name, dict(envelope.payload.parameters)))
            return OperationResult(
                OperationSuccess(status=OperationStatus.SUCCESS, detail="handled")
            )

        async def scenario():
            runtime, _store, manager = build(background, clock=clock)
            await manager.create(
                ScheduleSpec(
                    name="waxprep.test.schedule",
                    definition=ScheduleDefinition(
                        kind=ScheduleKind.INTERVAL, start_at=START, interval_seconds=3600
                    ),
                    target=ScheduleTarget(
                        task_name="waxprep.test.run", payload={"student_id": "s-1"}
                    ),
                )
            )
            await runtime.tick(now=START)
            registry = JobRegistry()
            registry.register(
                JobHandler(
                    task_name="waxprep.test.run",
                    payload_type=ScheduledInvocation,
                    handler=handler,
                )
            )
            raw = dump_contract(type(background.submitted[0]), background.submitted[0])
            result = await registry.execute(json.loads(raw))
            assert result.status is OperationStatus.SUCCESS

        asyncio.run(scenario())
        assert handled == [("waxprep.test.run", {"student_id": "s-1"})]

    def test_payload_round_trips_through_the_background_registry(self):
        """The payload survives JSON serialisation and strict re-validation.

        A broker transports JSON, so a payload that only exists as a Python object
        would be lost in a real deployment.
        """
        clock = FrozenClock(START)

        async def scenario():
            background = RecordingBackgroundRuntime()
            runtime, _store, manager = build(background, clock=clock)
            await manager.create(
                ScheduleSpec(
                    name="waxprep.test.schedule",
                    definition=ScheduleDefinition(
                        kind=ScheduleKind.INTERVAL, start_at=START, interval_seconds=3600
                    ),
                    target=ScheduleTarget(
                        task_name="waxprep.test.run", payload={"student_id": "s-1"}
                    ),
                )
            )
            await runtime.tick(now=START)
            text = dump_contract(MessageEnvelope[ScheduledInvocation], background.submitted[0])
            restored = validate_contract(MessageEnvelope[ScheduledInvocation], text)
            assert dict(restored.payload.parameters) == {"student_id": "s-1"}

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

    def test_skip_policy_does_not_starve_recovery_of_an_expired_claim(self):
        # A predecessor claimed by a scheduler that then died must not suppress
        # the next firing forever: once its lease lapses it is not in flight, so
        # SKIP overlap lets this occurrence dispatch (and the dead claim stays
        # reclaimable on its own turn).
        clock = FrozenClock(START)

        async def scenario():
            background = RecordingBackgroundRuntime()
            runtime, store, manager = build(background, clock=clock)
            await manager.create(interval_spec(seconds=60, overlap=OverlapPolicy.SKIP))
            from waxprep.scheduling.dispatch import make_claim

            record = await store.get_schedule("waxprep.test.schedule")
            assert record is not None
            # Lease already lapsed relative to the tick's ``now``.
            await store.claim_occurrence(
                make_claim(record, START - timedelta(minutes=10), owner="dead", now=START)
            )
            clock.advance(3600)
            acted = await runtime.tick()
            assert acted[0].status is OccurrenceStatus.DISPATCHED
            assert acted[0].last_error != "skipped:overlap"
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


class TestLostLease:
    def test_a_lost_fence_does_not_overwrite_the_winner(self):
        """A scheduler whose lease expired must not settle the occurrence.

        The reclaim path is what makes this real: another scheduler takes the
        occurrence with a higher fence while the first is still dispatching.
        """

        class ReclaimingStore(InMemoryScheduleStore):
            async def finalise_occurrence(self, occurrence: ScheduleOccurrence) -> bool:
                # Pretend the lease expired and a rival reclaimed it. The
                # reclaim stamp must be later than our lease, or the store
                # rightly refuses the rival's claim.
                reclaimed_at = (occurrence.claimed_at or START) + timedelta(minutes=10)
                await self.claim_occurrence(
                    ScheduleOccurrence(
                        schedule_name=occurrence.schedule_name,
                        scheduled_for=occurrence.scheduled_for,
                        status=OccurrenceStatus.CLAIMED,
                        claimed_by="rival",
                        claimed_at=reclaimed_at,
                        lease_expires_at=reclaimed_at + timedelta(minutes=5),
                    )
                )
                return await super().finalise_occurrence(occurrence)

        async def scenario():
            clock = FrozenClock(START)
            store = started_store(ReclaimingStore)
            runtime, _s, manager = build(RecordingBackgroundRuntime(), clock=clock, store=store)
            await manager.create(interval_spec())
            acted = await runtime.tick(now=START)
            # The tick still reports what it tried to do...
            assert len(acted) == 1
            # ...but the persisted occurrence belongs to the winner now.
            stored = await store.get_occurrence("waxprep.test.schedule", START)
            assert stored is not None
            assert stored.claimed_by == "rival"

        asyncio.run(scenario())


class TestClockSkewBudget:
    def test_the_lease_absorbs_a_forward_skewed_rival_clock(self):
        """A rival running ahead must not reclaim a lease that is still live.

        The rival decides "expired" from its own clock, so a rival 301s ahead
        would reclaim a 300s lease. Budgeting 60s of skew pushes the deadline
        past that rival's view, so the claim stays owned.
        """

        async def scenario():
            _runtime, store, manager = build(RecordingBackgroundRuntime(), clock=FrozenClock(START))
            await manager.create(interval_spec())
            record = await store.get_schedule("waxprep.test.schedule")
            assert record is not None
            claim = make_claim(
                record,
                START,
                owner="a",
                now=START,
                lease_seconds=300,
                clock_skew_seconds=60,
            )
            assert claim.lease_expires_at == START + timedelta(seconds=360)
            assert await store.claim_occurrence(claim) == 1
            # A rival whose clock is 301s ahead: unbudgeted this would reclaim.
            rival_now = START + timedelta(seconds=301)
            assert rival_now > START + timedelta(seconds=300)
            rival = evolve(
                claim,
                claimed_by="rival",
                claimed_at=rival_now,
                lease_expires_at=rival_now + timedelta(seconds=300),
            )
            assert await store.claim_occurrence(rival) is None

        asyncio.run(scenario())

    def test_a_non_positive_lease_is_rejected(self):
        async def scenario():
            _runtime, store, manager = build(RecordingBackgroundRuntime(), clock=FrozenClock(START))
            await manager.create(interval_spec())
            record = await store.get_schedule("waxprep.test.schedule")
            assert record is not None
            with pytest.raises(ValueError, match="lease_seconds"):
                make_claim(record, START, owner="a", now=START, lease_seconds=0)

        asyncio.run(scenario())

    def test_the_runtime_rejects_a_negative_skew_budget(self):
        store = started_store(InMemoryScheduleStore)
        with pytest.raises(ValueError, match="clock_skew_seconds"):
            SchedulingRuntime(
                store=store,
                dispatcher=DueOccurrenceDispatcher(RecordingBackgroundRuntime()),
                clock=FrozenClock(START),
                clock_skew_seconds=-1,
            )

    def test_a_negative_skew_budget_is_rejected(self):
        async def scenario():
            _runtime, store, manager = build(RecordingBackgroundRuntime(), clock=FrozenClock(START))
            await manager.create(interval_spec())
            record = await store.get_schedule("waxprep.test.schedule")
            assert record is not None
            with pytest.raises(ValueError, match="clock_skew_seconds"):
                make_claim(record, START, owner="a", now=START, clock_skew_seconds=-1)

        asyncio.run(scenario())


class TestConcurrentProgress:
    def test_a_cursor_advanced_underneath_us_is_not_clobbered(self):
        """Two schedulers ticked the same record; the loser must not rewind it.

        The dispatch itself happened, but the cursor write is compare-and-swap, so
        a record that moved on (paused, replaced, or advanced elsewhere) keeps its
        newer state.
        """

        class RacingStore(InMemoryScheduleStore):
            async def compare_and_swap_schedule(self, record, *, expected_revision):
                return False

        async def scenario():
            clock = FrozenClock(START)
            store = started_store(RacingStore)
            runtime, _s, manager = build(RecordingBackgroundRuntime(), clock=clock, store=store)
            await manager.create(interval_spec())
            await runtime.tick(now=START)
            record = await manager.get("waxprep.test.schedule")
            assert record is not None
            # The cursor was not advanced by the losing writer.
            assert record.next_due_at == START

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
            await store.start()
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

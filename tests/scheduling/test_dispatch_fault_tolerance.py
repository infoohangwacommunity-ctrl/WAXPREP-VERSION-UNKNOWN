"""Stage 20 — competing schedulers, lease expiry and fence loss.

These are the race conditions Phase 4 deliberately deferred. Every test is
deterministic: two real ``SchedulingRuntime`` instances share one in-memory store
and one ``FrozenClock``; nothing sleeps and no thread is started.

Contract under test (``docs/SCHEDULING.md`` / ``dispatch.py``):

* claim-before-submit, so a crash between submit and finalise is *recoverable*;
* a live lease refuses a rival claim; only an expired lease may be reclaimed;
* a reclaim issues a strictly higher fence, and the old holder cannot finalise
  over the winner (stale finalisation returns ``False``);
* delivery is **at-least-once** — a repeated submission after a lost finalise is
  allowed and must not be reported as exactly-once.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from waxprep.contracts.envelopes import MessageEnvelope
from waxprep.scheduling.clock import FrozenClock
from waxprep.scheduling.dispatch import DueOccurrenceDispatcher, make_claim
from waxprep.scheduling.errors import DispatchError
from waxprep.scheduling.memory import InMemoryScheduleStore
from waxprep.scheduling.models import (
    OccurrenceStatus,
    ScheduleDefinition,
    ScheduleKind,
    ScheduleTarget,
    evolve,
)
from waxprep.scheduling.registry import ScheduleManager, ScheduleSpec
from waxprep.scheduling.runtime import SchedulingRuntime

pytestmark = pytest.mark.unit

START = datetime(2026, 1, 1, tzinfo=UTC)
NAME = "waxprep.fault.schedule"


class RecordingBackground:
    """Real Stage 19 boundary double; can fail on the first submit."""

    def __init__(self, *, fail_first: bool = False) -> None:
        self.submitted: list[MessageEnvelope[object]] = []
        self.active = False
        self.fail_first = fail_first
        self.failed_once = False

    async def start(self) -> None:
        self.active = True

    async def stop(self) -> None:
        self.active = False

    async def submit(self, envelope: MessageEnvelope[object]) -> str:
        if self.fail_first and not self.failed_once:
            self.failed_once = True
            raise RuntimeError("broker unavailable")
        self.submitted.append(envelope)
        return f"job-{len(self.submitted)}"


def _store() -> InMemoryScheduleStore:
    return InMemoryScheduleStore.started_for_testing()


def _runtime(
    store: InMemoryScheduleStore,
    clock: FrozenClock,
    background: RecordingBackground,
    owner: str,
) -> SchedulingRuntime:
    return SchedulingRuntime(
        store=store,
        dispatcher=DueOccurrenceDispatcher(background),
        clock=clock,
        owner=owner,
        lease_seconds=300,
    )


async def _create(store: InMemoryScheduleStore, clock: FrozenClock) -> None:
    manager = ScheduleManager(store=store, clock=clock)
    await manager.create(
        ScheduleSpec(
            name=NAME,
            definition=ScheduleDefinition(
                kind=ScheduleKind.INTERVAL,
                start_at=START - timedelta(seconds=60),
                interval_seconds=60,
            ),
            target=ScheduleTarget(task_name="waxprep.fault.run"),
        )
    )


# ── Competing schedulers ────────────────────────────────────────────────────


def test_two_schedulers_never_both_dispatch_one_occurrence() -> None:
    class YieldingStore(InMemoryScheduleStore):
        """Force both claims to be prepared before either is applied."""

        async def claim_occurrence(self, occurrence):  # type: ignore[override]
            await asyncio.sleep(0)
            return await super().claim_occurrence(occurrence)

    async def scenario() -> None:
        store, clock = YieldingStore.started_for_testing(), FrozenClock(START)
        await _create(store, clock)
        one, two = RecordingBackground(), RecordingBackground()
        first = _runtime(store, clock, one, "scheduler-a")
        second = _runtime(store, clock, two, "scheduler-b")

        # Interleaved, not sequential: the yield makes both ticks reach the claim
        # before either records it, so they contend for real. Exactly one wins.
        await asyncio.gather(first.tick(), second.tick())

        assert len(one.submitted) + len(two.submitted) == 1
        occurrence = await store.get_occurrence(NAME, START)
        assert occurrence is not None
        assert occurrence.status is OccurrenceStatus.DISPATCHED

    asyncio.run(scenario())


def test_live_lease_refuses_a_rival_claim() -> None:
    async def scenario() -> None:
        store, clock = _store(), FrozenClock(START)
        await _create(store, clock)
        background = RecordingBackground()
        runtime = _runtime(store, clock, background, "scheduler-a")

        # A *different* scheduler already holds an unexpired claim.
        record = await store.get_schedule(NAME)
        assert record is not None
        claim = make_claim(record, START, owner="scheduler-b", now=START, lease_seconds=300)
        fence = await store.claim_occurrence(claim)
        assert fence is not None

        # The lease is still live, so the rival's claim is refused — it neither
        # submits nor overwrites the holder's occurrence.
        await runtime.tick()
        assert background.submitted == []
        occurrence = await store.get_occurrence(NAME, START)
        assert occurrence is not None
        assert occurrence.status is OccurrenceStatus.CLAIMED
        assert occurrence.claimed_by == "scheduler-b"
        assert occurrence.fence == fence

    asyncio.run(scenario())


def test_expired_lease_is_reclaimed_with_a_higher_fence() -> None:
    async def scenario() -> None:
        store, clock = _store(), FrozenClock(START)
        await _create(store, clock)
        record = await store.get_schedule(NAME)
        assert record is not None

        first_claim = make_claim(record, START, owner="scheduler-a", now=START, lease_seconds=300)
        assert await store.claim_occurrence(first_claim) == 1

        clock.advance(3600)
        second_claim = make_claim(
            record, START, owner="scheduler-b", now=clock.now(), lease_seconds=300
        )
        assert await store.claim_occurrence(second_claim) == 2  # strictly higher

    asyncio.run(scenario())


# ── Fence loss: the slow scheduler cannot overwrite the winner ──────────────


def test_stale_holder_cannot_finalise_over_the_winner() -> None:
    async def scenario() -> None:
        store, clock = _store(), FrozenClock(START)
        await _create(store, clock)
        record = await store.get_schedule(NAME)
        assert record is not None

        slow = make_claim(record, START, owner="slow", now=START, lease_seconds=300)
        slow_fence = await store.claim_occurrence(slow)
        assert slow_fence is not None
        slow_held = evolve(slow, fence=slow_fence)

        clock.advance(3600)
        fast = make_claim(record, START, owner="fast", now=clock.now(), lease_seconds=300)
        fast_fence = await store.claim_occurrence(fast)
        assert fast_fence is not None
        await store.finalise_occurrence(
            evolve(fast, fence=fast_fence, status=OccurrenceStatus.DISPATCHED)
        )

        # The slow, stale holder now tries to record its own outcome: refused.
        stale_written = await store.finalise_occurrence(
            evolve(slow_held, status=OccurrenceStatus.FAILED, last_error="stale")
        )
        assert stale_written is False

        occurrence = await store.get_occurrence(NAME, START)
        assert occurrence is not None
        assert occurrence.status is OccurrenceStatus.DISPATCHED
        assert occurrence.claimed_by == "fast"

    asyncio.run(scenario())


# ── Crash between submit and finalise: at-least-once, never lost ────────────


def test_crash_after_submit_reclaims_and_resubmits_at_least_once() -> None:
    async def scenario() -> None:
        store, clock = _store(), FrozenClock(START)
        await _create(store, clock)
        received: list[str] = []

        class CountingBackground(RecordingBackground):
            async def submit(self, envelope: MessageEnvelope[object]) -> str:
                received.append(str(envelope.message_id))
                return await super().submit(envelope)

        # Simulate a crash: claim, submit, but never finalise.
        record = await store.get_schedule(NAME)
        assert record is not None
        crash_claim = make_claim(record, START, owner="crashed", now=START, lease_seconds=300)
        fence = await store.claim_occurrence(crash_claim)
        assert fence is not None
        await DueOccurrenceDispatcher(CountingBackground()).dispatch(
            record, evolve(crash_claim, fence=fence)
        )

        # The runtime restarts after the lease expires and recovers the claim.
        clock.advance(3600)
        restart_bg = CountingBackground()
        runtime = _runtime(store, clock, restart_bg, "restarted")
        await runtime.tick()

        # At-least-once: delivered again, with the same stable message identity.
        assert len(received) == 2
        assert received[0] == received[1]
        assert len(restart_bg.submitted) == 1
        assert str(restart_bg.submitted[0].message_id) == received[0]
        occurrence = await store.get_occurrence(NAME, START)
        assert occurrence is not None
        assert occurrence.status is OccurrenceStatus.DISPATCHED

    asyncio.run(scenario())


# ── Fault at the dispatch boundary ──────────────────────────────────────────


def test_dispatch_failure_is_recorded_and_reraised() -> None:
    async def scenario() -> None:
        store, clock = _store(), FrozenClock(START)
        await _create(store, clock)
        runtime = _runtime(store, clock, RecordingBackground(fail_first=True), "scheduler")

        with pytest.raises(DispatchError) as raised:
            await runtime.tick()
        assert isinstance(raised.value.__cause__, RuntimeError)

        occurrence = await store.get_occurrence(NAME, START)
        assert occurrence is not None
        assert occurrence.status is OccurrenceStatus.FAILED
        # The boundary error is recorded (with the broker cause chained), so an
        # operator can tell a transient broker outage from a dispatch defect.
        assert occurrence.last_error == "DispatchError"
        assert isinstance(raised.value.__cause__, RuntimeError)

        # The next tick retries and succeeds — a transient broker failure is
        # recovered, not lost.
        await runtime.tick()
        recovered = await store.get_occurrence(NAME, START)
        assert recovered is not None
        assert recovered.status is OccurrenceStatus.DISPATCHED

    asyncio.run(scenario())

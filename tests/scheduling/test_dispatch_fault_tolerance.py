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

from tests.support.faults import (
    FaultInjectingRuntime,
    SubmissionRejectedError,
    default_registry,
    plan_from_names,
)
from tests.support.stores import started_store
from waxprep.contracts.envelopes import MessageEnvelope
from waxprep.scheduling.clock import FrozenClock
from waxprep.scheduling.dispatch import DueOccurrenceDispatcher, make_claim
from waxprep.scheduling.errors import DispatchError
from waxprep.scheduling.memory import InMemoryScheduleStore
from waxprep.scheduling.models import (
    OccurrenceStatus,
    OverlapPolicy,
    ScheduleDefinition,
    ScheduleKind,
    SchedulePolicy,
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
    return started_store(InMemoryScheduleStore)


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


async def _create(
    store: InMemoryScheduleStore,
    clock: FrozenClock,
    *,
    overlap: OverlapPolicy = OverlapPolicy.SKIP,
) -> None:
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
            policy=SchedulePolicy(overlap=overlap),
        )
    )


# ── Competing schedulers ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "start_order",
    [("scheduler-a", "scheduler-b"), ("scheduler-b", "scheduler-a")],
)
def test_two_schedulers_never_both_dispatch_one_occurrence(
    start_order: tuple[str, str],
) -> None:
    class RendezvousStore(InMemoryScheduleStore):
        """Release both claimers only after each has reached the claim boundary."""

        def __init__(self) -> None:
            super().__init__()
            self.claim_arrivals = 0
            self.both_claimers_ready = asyncio.Event()

        async def claim_occurrence(self, occurrence):  # type: ignore[override]
            self.claim_arrivals += 1
            if self.claim_arrivals == 2:
                self.both_claimers_ready.set()
            await asyncio.wait_for(self.both_claimers_ready.wait(), timeout=5.0)
            return await super().claim_occurrence(occurrence)

    async def scenario() -> None:
        store, clock = started_store(RendezvousStore), FrozenClock(START)
        await _create(store, clock)
        one, two = RecordingBackground(), RecordingBackground()
        first = _runtime(store, clock, one, "scheduler-a")
        second = _runtime(store, clock, two, "scheduler-b")

        # Interleaved, not sequential: the yield makes both ticks reach the claim
        # before either records it, so they contend for real. Exactly one wins.
        ticks = {
            "scheduler-a": first.tick(),
            "scheduler-b": second.tick(),
        }
        await asyncio.wait_for(
            asyncio.gather(*(ticks[owner] for owner in start_order)), timeout=10.0
        )

        assert store.claim_arrivals == 2
        assert len(one.submitted) + len(two.submitted) == 1
        occurrence = await store.get_occurrence(NAME, START)
        assert occurrence is not None
        assert occurrence.status is OccurrenceStatus.DISPATCHED

    asyncio.run(scenario())


def test_live_lease_refuses_a_rival_claim() -> None:
    async def scenario() -> None:
        store, clock = _store(), FrozenClock(START)
        # ALLOW, deliberately: SKIP would short-circuit at the overlap check
        # before the claim is ever attempted, so it would not exercise the
        # claim guard this test is about.
        await _create(store, clock, overlap=OverlapPolicy.ALLOW)
        background = RecordingBackground()
        runtime = _runtime(store, clock, background, "scheduler-a")

        # A *different* scheduler already holds an unexpired claim.
        record = await store.get_schedule(NAME)
        assert record is not None
        claim = make_claim(record, START, owner="scheduler-b", now=START, lease_seconds=300)
        fence = await store.claim_occurrence(claim)
        assert fence is not None

        # The rival's claim is asked of the store directly...
        rival = make_claim(record, START, owner="scheduler-a", now=START, lease_seconds=300)
        assert await store.claim_occurrence(rival) is None
        # ...and the runtime's whole tick is refused too: it neither submits nor
        # overwrites the holder's occurrence.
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


def test_connection_interruption_is_recorded_and_recoverable() -> None:
    """A dropped connection fails safely and the pending occurrence can recover."""

    async def scenario() -> None:
        store, clock = _store(), FrozenClock(START)
        await _create(store, clock)
        inner = RecordingBackground()
        background = FaultInjectingRuntime(
            inner, plan_from_names(default_registry(), ["connection_interrupted", "none"])
        )
        runtime = _runtime(store, clock, background, "scheduler")

        with pytest.raises(DispatchError) as raised:
            await runtime.tick()
        assert isinstance(raised.value.__cause__, ConnectionError)
        assert inner.submitted == []

        failed = await store.get_occurrence(NAME, START)
        assert failed is not None
        assert failed.status is OccurrenceStatus.FAILED
        assert failed.last_error == "DispatchError"

        await runtime.tick()
        recovered = await store.get_occurrence(NAME, START)
        assert recovered is not None
        assert recovered.status is OccurrenceStatus.DISPATCHED
        assert len(inner.submitted) == 1

    asyncio.run(scenario())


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


# ── Cancellation inside the tick (§7.8: "cancellation at different await points")


def test_cancelling_during_submit_leaves_a_reclaimable_claim() -> None:
    """A tick cancelled at the submit await must not lose the occurrence.

    Cancellation is not a broker failure, so it must not be recorded as one. The
    claim was already durable before submit, so the occurrence stays CLAIMED with
    a live lease; after the lease lapses the next tick recovers it. This is the
    claim-before-submit ordering doing its job under cancellation.
    """

    class BlockingBackground(RecordingBackground):
        def __init__(self) -> None:
            super().__init__()
            self.entered = asyncio.Event()
            self.release = asyncio.Event()

        async def submit(self, envelope: MessageEnvelope[object]) -> str:
            self.entered.set()
            await self.release.wait()
            return await super().submit(envelope)

    async def scenario() -> None:
        store, clock = _store(), FrozenClock(START)
        await _create(store, clock)
        background = BlockingBackground()
        runtime = _runtime(store, clock, background, "scheduler-a")

        tick = asyncio.create_task(runtime.tick())
        await background.entered.wait()
        tick.cancel()
        with pytest.raises(asyncio.CancelledError):
            await tick

        # Claimed and in flight, but not marked dispatched or failed.
        occurrence = await store.get_occurrence(NAME, START)
        assert occurrence is not None
        assert occurrence.status is OccurrenceStatus.CLAIMED
        assert occurrence.dispatched_job_id is None
        assert background.submitted == []

        # The lease lapses with the cancelled scheduler; recovery is allowed.
        clock.advance(3600)
        recovery = RecordingBackground()
        await _runtime(store, clock, recovery, "scheduler-b").tick()
        recovered = await store.get_occurrence(NAME, START)
        assert recovered is not None
        assert recovered.status is OccurrenceStatus.DISPATCHED
        assert len(recovery.submitted) == 1

    asyncio.run(scenario())


def test_a_crash_at_the_finalise_await_does_not_lose_the_occurrence() -> None:
    """§7.8 "worker crash during a state transition", at the scheduling seam.

    ``ProcessTerminated`` is a ``BaseException`` on purpose, so it models a
    process dying rather than an operation failing. The dispatch is killed at the
    finalise await — after Stage 19 accepted the message, before DISPATCHED is
    recorded. The claim survives and is redelivered after the lease, which is the
    at-least-once bubble the design documents.
    """
    from tests.support.faults import ProcessTerminated

    class CrashOnFinaliseStore(InMemoryScheduleStore):
        """Dies once, mid-transition; the restarted process behaves normally."""

        def __init__(self) -> None:
            super().__init__()
            self.crashed = False

        async def finalise_occurrence(self, occurrence):  # type: ignore[override]
            if not self.crashed:
                self.crashed = True
                raise ProcessTerminated("process died during the state transition")
            return await super().finalise_occurrence(occurrence)

    async def scenario() -> None:
        store, clock = started_store(CrashOnFinaliseStore), FrozenClock(START)
        await _create(store, clock)
        background = RecordingBackground()
        runtime = _runtime(store, clock, background, "scheduler-a")

        with pytest.raises(ProcessTerminated):
            await runtime.tick()

        # Stage 19 accepted the message, but the transition never committed.
        assert len(background.submitted) == 1
        occurrence = await store.get_occurrence(NAME, START)
        assert occurrence is not None
        assert occurrence.status is OccurrenceStatus.CLAIMED

        # The restarted scheduler reclaims after the lease and delivers again.
        clock.advance(3600)
        recovery = RecordingBackground()
        await _runtime(store, clock, recovery, "scheduler-b").tick()
        recovered = await store.get_occurrence(NAME, START)
        assert recovered is not None
        assert recovered.status is OccurrenceStatus.DISPATCHED

    asyncio.run(scenario())


# ── The open fault catalogue, applied at the same seam ─────────────────────


def test_rejected_submission_is_recorded_as_failed_and_stays_claimable() -> None:
    """A broker that connects and then refuses is not the same as one that is down.

    Same boundary, different fault model, chosen by name from the registry — the
    extension point §7.7 asks for. The occurrence must be recorded ``FAILED``
    (with the cause chained) and remain reclaimable, not silently dropped.
    """

    async def scenario() -> None:
        store, clock = _store(), FrozenClock(START)
        await _create(store, clock)
        inner = RecordingBackground()
        background = FaultInjectingRuntime(
            inner, plan_from_names(default_registry(), ["rejected_submission"])
        )
        runtime = _runtime(store, clock, background, "scheduler")

        with pytest.raises(DispatchError) as raised:
            await runtime.tick()
        assert isinstance(raised.value.__cause__, SubmissionRejectedError)

        occurrence = await store.get_occurrence(NAME, START)
        assert occurrence is not None
        assert occurrence.status is OccurrenceStatus.FAILED
        assert occurrence.last_error == "DispatchError"
        assert inner.submitted == []  # rejected, never accepted

        # The plan's sticky tail keeps rejecting; the occurrence is still
        # claimable, so nothing was lost — it fails again rather than vanishing.
        with pytest.raises(DispatchError):
            await runtime.tick()

    asyncio.run(scenario())


def test_duplicate_delivery_is_tolerated_at_the_same_seam() -> None:
    """At-least-once: a redelivery is the *same* occurrence, not a new one.

    The boundary delivers twice. What the scheduler guarantees is that both
    deliveries carry one stable message identity — so a handler that records
    that identity once is naturally idempotent. (This asserts identity, which is
    the scheduler's contract; handler idempotency is the handler's job.)
    """

    async def scenario() -> None:
        store, clock = _store(), FrozenClock(START)
        await _create(store, clock)
        inner = RecordingBackground()
        background = FaultInjectingRuntime(
            inner, plan_from_names(default_registry(), ["duplicate_delivery", "none"])
        )
        runtime = _runtime(store, clock, background, "scheduler")

        await runtime.tick()

        # Two submissions, one outcome — the second delivery is a redelivery of
        # the same occurrence identity, not a new occurrence.
        assert len(inner.submitted) == 2
        assert inner.submitted[0].message_id == inner.submitted[1].message_id
        occurrence = await store.get_occurrence(NAME, START)
        assert occurrence is not None
        assert occurrence.status is OccurrenceStatus.DISPATCHED

    asyncio.run(scenario())

"""Stage 20 — schedule models, identity stability and the in-memory store contract."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from waxprep.scheduling.clock import FrozenClock, SystemClock
from waxprep.scheduling.errors import ScheduleDefinitionError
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

pytestmark = pytest.mark.unit

START = datetime(2026, 1, 1, tzinfo=UTC)


def definition(**kwargs) -> ScheduleDefinition:
    values = {"kind": ScheduleKind.INTERVAL, "start_at": START, "interval_seconds": 3600}
    values.update(kwargs)
    return ScheduleDefinition(**values)


def target() -> ScheduleTarget:
    return ScheduleTarget(task_name="waxprep.test.run", payload={"k": "v"})


def record(name: str = "waxprep.test.schedule", **kwargs) -> ScheduleRecord:
    values = {
        "name": name,
        "definition": definition(),
        "target": target(),
        "created_at": START,
        "updated_at": START,
        "next_due_at": START,
    }
    values.update(kwargs)
    return ScheduleRecord(**values)


def occurrence(scheduled_for: datetime, **kwargs) -> ScheduleOccurrence:
    values = {"schedule_name": "waxprep.test.schedule", "scheduled_for": scheduled_for}
    values.update(kwargs)
    return ScheduleOccurrence(**values)


class TestDefinitionValidation:
    def test_naive_start_at_rejected(self):
        with pytest.raises(ScheduleDefinitionError, match="timezone-aware"):
            ScheduleDefinition(kind=ScheduleKind.ONE_TIME, start_at=datetime(2026, 1, 1))

    def test_end_before_start_rejected(self):
        with pytest.raises(ValidationError, match="end_at"):
            definition(end_at=datetime(2025, 12, 31, tzinfo=UTC))

    def test_interval_requires_interval_seconds(self):
        with pytest.raises(ValidationError, match="interval_seconds"):
            ScheduleDefinition(kind=ScheduleKind.INTERVAL, start_at=START)

    def test_interval_rejects_cron(self):
        with pytest.raises(ValidationError, match="must not set cron_expression"):
            definition(cron_expression="* * * * *")

    def test_cron_requires_expression(self):
        with pytest.raises(ValidationError, match="cron_expression"):
            ScheduleDefinition(kind=ScheduleKind.CRON, start_at=START)

    def test_cron_rejects_interval(self):
        with pytest.raises(ValidationError, match="must not set interval_seconds"):
            ScheduleDefinition(
                kind=ScheduleKind.CRON,
                start_at=START,
                cron_expression="* * * * *",
                interval_seconds=60,
            )

    def test_cron_rejects_invalid_timezone(self):
        with pytest.raises(ScheduleDefinitionError, match="IANA"):
            ScheduleDefinition(
                kind=ScheduleKind.CRON,
                start_at=START,
                cron_expression="* * * * *",
                timezone="Not/AZone",
            )

    def test_one_time_rejects_extra_timing(self):
        with pytest.raises(ValidationError, match="neither interval nor cron"):
            ScheduleDefinition(kind=ScheduleKind.ONE_TIME, start_at=START, interval_seconds=60)

    def test_extra_fields_forbidden(self):
        with pytest.raises(ValidationError):
            ScheduleDefinition(
                kind=ScheduleKind.ONE_TIME,
                start_at=START,
                surprise="x",  # type: ignore[call-arg]
            )

    def test_non_utc_instant_is_normalised(self):
        lagos = datetime(2026, 1, 1, 13, 0, tzinfo=zone_lagos())
        built = ScheduleDefinition(kind=ScheduleKind.ONE_TIME, start_at=lagos)
        assert built.start_at == datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
        assert built.start_at.tzinfo == UTC


def zone_lagos():
    from zoneinfo import ZoneInfo

    return ZoneInfo("Africa/Lagos")


class TestPolicyValidation:
    def test_defaults_are_skip_catch_up_one(self):
        policy = SchedulePolicy()
        assert policy.overlap is OverlapPolicy.SKIP
        assert policy.misfire is MisfirePolicy.SKIP
        assert policy.max_catch_up == 1

    def test_catch_up_requires_a_bound(self):
        with pytest.raises(ValidationError, match="max_catch_up"):
            SchedulePolicy(misfire=MisfirePolicy.CATCH_UP, max_catch_up=0)

    def test_negative_expiration_rejected(self):
        with pytest.raises(ValidationError):
            SchedulePolicy(expiration_seconds=0)


class TestTargetValidation:
    def test_task_name_must_be_dotted_identity(self):
        with pytest.raises(ValidationError):
            ScheduleTarget(task_name="single")

    def test_non_json_payload_rejected(self):
        with pytest.raises(ValidationError, match="JSON-serialisable"):
            ScheduleTarget(task_name="waxprep.test.run", payload={"x": object()})

    def test_nan_rejected(self):
        with pytest.raises(ValidationError):
            ScheduleTarget(task_name="waxprep.test.run", payload={"x": float("nan")})


class TestIdentity:
    def test_schedule_id_is_stable_and_name_derived(self):
        first = derive_schedule_id("waxprep.test.schedule")
        second = derive_schedule_id("waxprep.test.schedule")
        assert first == second
        assert first != derive_schedule_id("waxprep.test.other")

    def test_occurrence_id_depends_on_instant(self):
        a = derive_occurrence_id("s.x", datetime(2026, 1, 1, tzinfo=UTC))
        b = derive_occurrence_id("s.x", datetime(2026, 1, 2, tzinfo=UTC))
        assert a != b

    def test_occurrence_id_normalises_timezone(self):
        utc = derive_occurrence_id("s.x", datetime(2026, 1, 1, 12, tzinfo=UTC))
        lagos = derive_occurrence_id("s.x", datetime(2026, 1, 1, 13, tzinfo=zone_lagos()))
        assert utc == lagos

    def test_occurrence_model_exposes_identity(self):
        assert occurrence(START).occurrence_id == derive_occurrence_id(
            "waxprep.test.schedule", START
        )

    def test_record_exposes_schedule_id(self):
        assert record().schedule_id == derive_schedule_id("waxprep.test.schedule")


class TestOccurrenceStatus:
    @pytest.mark.parametrize(
        ("status", "terminal"),
        [
            (OccurrenceStatus.CLAIMED, False),
            (OccurrenceStatus.FAILED, False),
            (OccurrenceStatus.DISPATCHED, True),
            (OccurrenceStatus.SKIPPED, True),
        ],
    )
    def test_terminal_classification(self, status, terminal):
        assert occurrence(START, status=status).terminal is terminal


class TestRecord:
    def test_naive_instant_rejected(self):
        with pytest.raises(ScheduleDefinitionError, match="timezone-aware"):
            record(created_at=datetime(2026, 1, 1))

    def test_instants_normalised_to_utc(self):
        built = record(created_at=datetime(2026, 1, 1, 13, tzinfo=zone_lagos()))
        assert built.created_at == datetime(2026, 1, 1, 12, tzinfo=UTC)


class TestInMemoryStoreContract:
    def _store(self) -> InMemoryScheduleStore:
        return InMemoryScheduleStore()

    def test_save_get_list_delete(self):
        async def scenario():
            store = self._store()
            await store.save_schedule(record("a.b"))
            await store.save_schedule(record("c.d"))
            assert (await store.get_schedule("a.b")) is not None
            assert [r.name for r in await store.list_schedules()] == ["a.b", "c.d"]
            assert await store.delete_schedule("a.b") is True
            assert await store.delete_schedule("a.b") is False
            assert await store.get_schedule("a.b") is None

        asyncio.run(scenario())

    def test_save_replaces_by_identity(self):
        async def scenario():
            store = self._store()
            await store.save_schedule(record("a.b"))
            await store.save_schedule(record("a.b", state=ScheduleState.PAUSED))
            assert (await store.get_schedule("a.b")).state is ScheduleState.PAUSED  # type: ignore[union-attr]
            assert len(await store.list_schedules()) == 1

        asyncio.run(scenario())

    def test_claim_is_atomic_first_writer_wins(self):
        async def scenario():
            store = self._store()
            now = START
            first = occurrence(now, claimed_at=now, lease_expires_at=now + timedelta(minutes=5))
            second = occurrence(now, claimed_at=now, lease_expires_at=now + timedelta(minutes=5))
            assert await store.claim_occurrence(first) is True
            assert await store.claim_occurrence(second) is False

        asyncio.run(scenario())

    def test_concurrent_claims_only_one_wins(self):
        async def scenario():
            store = self._store()
            now = START
            made = [
                occurrence(now, claimed_at=now, lease_expires_at=now + timedelta(minutes=5))
                for _ in range(20)
            ]
            results = await asyncio.gather(*(store.claim_occurrence(o) for o in made))
            assert sum(results) == 1

        asyncio.run(scenario())

    def test_expired_lease_is_reclaimable(self):
        async def scenario():
            store = self._store()
            first = occurrence(
                START, claimed_at=START, lease_expires_at=START + timedelta(minutes=1)
            )
            assert await store.claim_occurrence(first) is True
            later = START + timedelta(minutes=5)
            again = occurrence(
                START, claimed_at=later, lease_expires_at=later + timedelta(minutes=5)
            )
            assert await store.claim_occurrence(again) is True

        asyncio.run(scenario())

    def test_dispatched_occurrence_is_never_reclaimable(self):
        async def scenario():
            store = self._store()
            claimed = occurrence(
                START, claimed_at=START, lease_expires_at=START + timedelta(minutes=1)
            )
            await store.claim_occurrence(claimed)
            await store.finalise_occurrence(
                claimed.model_copy(update={"status": OccurrenceStatus.DISPATCHED})
            )
            far = START + timedelta(days=30)
            assert await store.claim_occurrence(occurrence(START, claimed_at=far)) is False

        asyncio.run(scenario())

    def test_failed_occurrence_is_reclaimable_immediately(self):
        async def scenario():
            store = self._store()
            claimed = occurrence(
                START, claimed_at=START, lease_expires_at=START + timedelta(minutes=5)
            )
            await store.claim_occurrence(claimed)
            await store.finalise_occurrence(
                claimed.model_copy(update={"status": OccurrenceStatus.FAILED})
            )
            assert (
                await store.claim_occurrence(
                    occurrence(
                        START, claimed_at=START, lease_expires_at=START + timedelta(minutes=5)
                    )
                )
                is True
            )

        asyncio.run(scenario())

    def test_finalise_requires_a_prior_claim(self):
        async def scenario():
            store = self._store()
            with pytest.raises(KeyError):
                await store.finalise_occurrence(occurrence(START))

        asyncio.run(scenario())

    def test_unsettled_detection(self):
        async def scenario():
            store = self._store()
            claimed = occurrence(
                START, claimed_at=START, lease_expires_at=START + timedelta(minutes=5)
            )
            await store.claim_occurrence(claimed)
            assert await store.has_unsettled_occurrence("waxprep.test.schedule") is True
            await store.finalise_occurrence(
                claimed.model_copy(update={"status": OccurrenceStatus.DISPATCHED})
            )
            assert await store.has_unsettled_occurrence("waxprep.test.schedule") is False

        asyncio.run(scenario())

    def test_delete_removes_occurrences(self):
        async def scenario():
            store = self._store()
            await store.save_schedule(record("a.b"))
            claimed = occurrence(
                START, claimed_at=START, lease_expires_at=START + timedelta(minutes=5)
            )
            await store.claim_occurrence(claimed)
            await store.delete_schedule("waxprep.test.schedule")
            assert await store.get_occurrence("waxprep.test.schedule", START) is None

        asyncio.run(scenario())

    def test_retention_prunes_terminal_occurrences(self):
        async def scenario():
            store = InMemoryScheduleStore(retention=3)
            for hour in range(6):
                instant = START + timedelta(hours=hour)
                claimed = occurrence(
                    instant, claimed_at=instant, lease_expires_at=instant + timedelta(minutes=5)
                )
                await store.claim_occurrence(claimed)
                await store.finalise_occurrence(
                    claimed.model_copy(update={"status": OccurrenceStatus.DISPATCHED})
                )
            assert await store.get_occurrence("waxprep.test.schedule", START) is None

        asyncio.run(scenario())

    def test_retention_must_be_positive(self):
        with pytest.raises(ValueError, match="retention"):
            InMemoryScheduleStore(retention=0)

    def test_start_stop_tracked(self):
        async def scenario():
            store = self._store()
            assert store.started is False
            await store.start()
            assert store.started is True
            await store.stop()
            assert store.started is False

        asyncio.run(scenario())


class TestClock:
    def test_system_clock_returns_aware_utc(self):
        now = SystemClock().now()
        assert now.tzinfo is not None and now.utcoffset() == timedelta(0)

    def test_frozen_clock_advance_and_set(self):
        clock = FrozenClock(START)
        assert clock.now() == START
        assert clock.advance(60) == START + timedelta(minutes=1)
        assert clock.set(START) == START

    def test_frozen_clock_rejects_naive(self):
        with pytest.raises(ValueError, match="timezone-aware"):
            FrozenClock(datetime(2026, 1, 1))

    def test_frozen_clock_set_rejects_naive(self):
        with pytest.raises(ValueError, match="timezone-aware"):
            FrozenClock(START).set(datetime(2026, 1, 1))

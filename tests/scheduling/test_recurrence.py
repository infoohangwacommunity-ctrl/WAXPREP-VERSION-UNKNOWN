"""Stage 20 — recurrence correctness: kinds, cron, timezones and DST.

Expected values are worked examples from the cron/zone semantics documented in
``waxprep.scheduling.recurrence``, not recomputed the same way the code computes
them.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from waxprep.scheduling.errors import ScheduleDefinitionError
from waxprep.scheduling.models import ScheduleDefinition, ScheduleKind
from waxprep.scheduling.recurrence import (
    RecurrenceRegistry,
    next_cron_occurrence,
    next_interval_occurrence,
    next_occurrence,
    occurrences_between,
    parse_cron,
    zone_for,
)

pytestmark = pytest.mark.unit

NEW_YORK = "America/New_York"


def cron(expression: str, tz: str = "UTC", **kwargs) -> ScheduleDefinition:
    return ScheduleDefinition(
        kind=ScheduleKind.CRON,
        timezone=tz,
        start_at=kwargs.pop("start_at", datetime(2026, 1, 1, tzinfo=UTC)),
        cron_expression=expression,
        **kwargs,
    )


def interval(seconds: int, start: datetime | None = None, **kwargs) -> ScheduleDefinition:
    return ScheduleDefinition(
        kind=ScheduleKind.INTERVAL,
        start_at=start or datetime(2026, 1, 1, tzinfo=UTC),
        interval_seconds=seconds,
        **kwargs,
    )


class TestCronParsing:
    @pytest.mark.parametrize(
        "expression",
        ["* * * *", "* * * * * *", "", "60 * * * *", "* 24 * * *", "0 0 32 * *", "0 0 * 13 *"],
    )
    def test_malformed_expressions_are_rejected(self, expression):
        with pytest.raises(ScheduleDefinitionError):
            parse_cron(expression)

    @pytest.mark.parametrize(
        "expression", ["*/5 * * * *", "0 8 * * 1-5", "0,30 * * * *", "5/10 * * * *"]
    )
    def test_supported_syntax_parses(self, expression):
        assert parse_cron(expression).source == expression

    @pytest.mark.parametrize(
        "expression",
        [
            "- * * * *",
            "-5 * * * *",
            "5- * * * *",
            "1--2 * * * *",
            "1//2 * * * *",
            "1/2/3 * * * *",
            "/1 * * * *",
            "*/ * * * *",
            "-- * * * *",
            "5-1 * * * *",
        ],
    )
    def test_malformed_range_syntax_raises_typed_definition_error(self, expression):
        with pytest.raises(ScheduleDefinitionError):
            parse_cron(expression)

    def test_step_from_value_extends_to_maximum(self):
        expression = parse_cron("5/10 * * * *")
        # 5,15,25,35,45,55 — the last value below 60.
        assert expression.matches_local(datetime(2026, 1, 1, 0, 55))

    def test_range_and_list(self):
        expression = parse_cron("0,30 9-10 * * *")
        assert expression.matches_local(datetime(2026, 1, 1, 9, 0))
        assert expression.matches_local(datetime(2026, 1, 1, 10, 30))
        assert not expression.matches_local(datetime(2026, 1, 1, 11, 0))


class TestCronMatching:
    def test_weekday_mapping_matches_cron_convention(self):
        # 2026-01-05 is a Monday. Cron weekday 1 == Monday.
        monday = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
        assert parse_cron("0 9 * * 1").matches_local(monday)
        assert not parse_cron("0 9 * * 0").matches_local(monday)

    def test_sunday_is_zero(self):
        # 2026-01-04 is a Sunday.
        assert parse_cron("0 9 * * 0").matches_local(datetime(2026, 1, 4, 9, 0, tzinfo=UTC))

    def test_restricted_dom_or_dow_semantics(self):
        # 2026-01-01 is a Thursday (dow 4). dom=1 and dow=4 both restricted -> OR.
        expression = parse_cron("0 0 1 * 4")
        assert expression.matches_local(datetime(2026, 1, 1))
        assert expression.matches_local(datetime(2026, 2, 5))  # a Thursday
        assert not expression.matches_local(datetime(2026, 1, 6))

    def test_unrestricted_dom_requires_dow_only(self):
        expression = parse_cron("0 0 * * 4")
        assert expression.matches_local(datetime(2026, 1, 1))
        assert not expression.matches_local(datetime(2026, 1, 2))

    def test_non_zero_seconds_is_not_an_occurrence(self):
        """A cron occurrence is a whole minute.

        Regression: a moment at 08:00:30 used to satisfy ``0 8 * * *``, so the
        scheduler recorded 08:00:30 as the occurrence and treated 08:00:00 as
        never having passed.
        """
        expression = parse_cron("0 8 * * *")
        assert expression.matches_local(datetime(2026, 1, 1, 8, 0, 0))
        assert not expression.matches_local(datetime(2026, 1, 1, 8, 0, 30))
        assert not expression.matches_local(datetime(2026, 1, 1, 8, 0, 0, 1))

    def test_explicit_full_range_is_a_restriction_not_a_wildcard(self):
        """``1-31`` expands to every day but is still a restriction.

        Regression: wildcard status was inferred from the expanded value set, so
        ``1-31`` was treated as ``*`` and the day-of-month/day-of-week AND rule
        applied where the OR rule should.
        """
        expression = parse_cron("0 0 1-31 * 1")
        # 2026-01-05 is a Monday. Both fields are restricted, so either matches.
        assert expression.matches_local(datetime(2026, 1, 5, 0, 0))
        # 2026-01-06 is a Tuesday: dom matches via 1-31, so OR still matches.
        assert expression.matches_local(datetime(2026, 1, 6, 0, 0))

    def test_zero_step_full_range_keeps_wildcard_semantics(self):
        """A literal ``*`` still ANDs with a restricted weekday field."""
        expression = parse_cron("0 0 * * 1")
        assert expression.matches_local(datetime(2026, 1, 5, 0, 0))
        assert not expression.matches_local(datetime(2026, 1, 6, 0, 0))


class TestStrategyRegistry:
    """A new recurrence kind must be addable without editing the runtime."""

    class EverySecondWeekStrategy:
        kind = "fortnightly"

        def validate(self, definition):
            if definition.interval_seconds is None:
                raise ValueError("fortnightly schedules require interval_seconds")

        def next_after(self, definition, after):
            from waxprep.scheduling.recurrence import next_interval_occurrence

            return next_interval_occurrence(definition.start_at, definition.interval_seconds, after)

        def first_at_or_after(self, definition, at):
            return self.next_after(definition, at - timedelta(microseconds=1))

    def test_a_registered_strategy_makes_a_new_kind_usable(self):
        registry = RecurrenceRegistry.default()
        registry.register(self.EverySecondWeekStrategy())
        definition = ScheduleDefinition.model_construct(
            kind="fortnightly",
            timezone="UTC",
            start_at=datetime(2026, 1, 1, tzinfo=UTC),
            end_at=None,
            interval_seconds=14 * 24 * 3600,
            cron_expression=None,
        )
        registry.validate(definition)
        assert registry.strategy_for("fortnightly").kind == "fortnightly"
        following = registry.strategy_for(definition.kind).next_after(
            definition, datetime(2026, 1, 1, tzinfo=UTC)
        )
        assert following == datetime(2026, 1, 15, tzinfo=UTC)

    def test_an_unregistered_kind_is_rejected_with_a_typed_error(self):
        registry = RecurrenceRegistry.default()
        definition = ScheduleDefinition.model_construct(
            kind="not_registered",
            timezone="UTC",
            start_at=datetime(2026, 1, 1, tzinfo=UTC),
            end_at=None,
            interval_seconds=60,
            cron_expression=None,
        )
        with pytest.raises(ScheduleDefinitionError, match="No recurrence strategy"):
            registry.validate(definition)

    def test_builtin_strategies_are_registered_by_default(self):
        registry = RecurrenceRegistry.default()
        for kind in ("one_time", "interval", "cron"):
            assert registry.strategy_for(kind) is not None


class TestCronNext:
    def test_daily_at_local_eight_am_projects_to_utc(self):
        # Africa/Lagos is UTC+1 with no DST: 08:00 local == 07:00 UTC.
        definition = cron("0 8 * * *", tz="Africa/Lagos")
        assert next_occurrence(definition, datetime(2026, 1, 1, tzinfo=UTC)) == datetime(
            2026, 1, 1, 7, 0, tzinfo=UTC
        )

    def test_strictly_after_is_respected(self):
        definition = cron("0 8 * * *")
        exact = datetime(2026, 1, 1, 8, 0, tzinfo=UTC)
        assert next_occurrence(definition, exact) == datetime(2026, 1, 2, 8, 0, tzinfo=UTC)

    def test_end_at_bounds_recurrence(self):
        definition = cron(
            "0 8 * * *",
            start_at=datetime(2026, 1, 1, tzinfo=UTC),
            end_at=datetime(2026, 1, 2, 7, 0, tzinfo=UTC),
        )
        # The 2026-01-02 08:00 occurrence is past end_at, so recurrence has ended.
        assert next_occurrence(definition, datetime(2026, 1, 1, 9, tzinfo=UTC)) is None

    def test_impossible_expression_terminates_with_none(self):
        # 31 February never exists.
        definition = cron("0 0 31 2 *")
        assert (
            next_cron_occurrence(
                parse_cron("0 0 31 2 *"), zone_for("UTC"), datetime(2026, 1, 1, tzinfo=UTC)
            )
            is None
        )
        assert next_occurrence(definition, datetime(2026, 1, 1, tzinfo=UTC)) is None

    def test_result_is_minute_aligned(self):
        definition = cron("* * * * *")
        after = datetime(2026, 1, 1, 10, 30, 45, tzinfo=UTC)
        result = next_occurrence(definition, after)
        assert result == datetime(2026, 1, 1, 10, 31, tzinfo=UTC)


class TestDaylightSaving:
    """America/New_York 2026: spring forward 8 Mar, fall back 1 Nov."""

    def test_nonexistent_local_time_is_skipped(self):
        # 02:30 local does not exist on 2026-03-08 (clocks jump 02:00 -> 03:00).
        definition = cron("30 2 * * *", tz=NEW_YORK)
        after = datetime(2026, 3, 7, 12, 0, tzinfo=UTC)
        result = next_occurrence(definition, after)
        # The 8th supplies no 02:30, so the next valid one is 9 March 02:30 EDT
        # = 06:30 UTC (EDT is UTC-4).
        assert result == datetime(2026, 3, 9, 6, 30, tzinfo=UTC)

    def test_repeated_local_time_yields_both_instants(self):
        # 01:30 local happens twice on 2026-11-01 (EDT then EST).
        definition = cron("30 1 * * *", tz=NEW_YORK)
        after = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)
        first = next_occurrence(definition, after)
        second = next_occurrence(definition, first)
        # 01:30 EDT == 05:30 UTC; 01:30 EST == 06:30 UTC.
        assert first == datetime(2026, 11, 1, 5, 30, tzinfo=UTC)
        assert second == datetime(2026, 11, 1, 6, 30, tzinfo=UTC)
        # Two distinct instants => two distinct occurrence identities downstream.
        assert first != second

    def test_standard_local_time_after_fall_back(self):
        definition = cron("0 8 * * *", tz=NEW_YORK)
        result = next_occurrence(definition, datetime(2026, 11, 2, 0, 0, tzinfo=UTC))
        # 08:00 EST == 13:00 UTC.
        assert result == datetime(2026, 11, 2, 13, 0, tzinfo=UTC)


class TestInterval:
    def test_anchor_is_inclusive_when_after_precedes_it(self):
        anchor = datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
        assert (
            next_interval_occurrence(anchor, 3600, datetime(2026, 1, 1, 8, 0, tzinfo=UTC)) == anchor
        )

    def test_interval_is_arithmetic_from_anchor_not_accumulated(self):
        anchor = datetime(2026, 1, 1, tzinfo=UTC)
        # 90 minutes after 10h33m lands on the next 90-minute grid point.
        result = next_interval_occurrence(anchor, 5400, datetime(2026, 1, 1, 10, 33, tzinfo=UTC))
        assert result == datetime(2026, 1, 1, 10, 30, tzinfo=UTC) + timedelta(minutes=90)
        assert (result - anchor).total_seconds() % 5400 == 0

    def test_negative_interval_rejected(self):
        with pytest.raises(ScheduleDefinitionError):
            next_interval_occurrence(
                datetime(2026, 1, 1, tzinfo=UTC), 0, datetime(2026, 1, 2, tzinfo=UTC)
            )

    def test_interval_respects_end_at(self):
        definition = interval(3600, end_at=datetime(2026, 1, 1, 2, 0, tzinfo=UTC))
        assert next_occurrence(definition, datetime(2026, 1, 1, 1, 30, tzinfo=UTC)) == datetime(
            2026, 1, 1, 2, 0, tzinfo=UTC
        )
        assert next_occurrence(definition, datetime(2026, 1, 1, 2, 0, tzinfo=UTC)) is None


class TestOneTime:
    def test_one_time_fires_once_at_start(self):
        definition = ScheduleDefinition(
            kind=ScheduleKind.ONE_TIME, start_at=datetime(2026, 5, 1, 12, 0, tzinfo=UTC)
        )
        assert next_occurrence(definition, datetime(2026, 5, 1, 11, 0, tzinfo=UTC)) == datetime(
            2026, 5, 1, 12, 0, tzinfo=UTC
        )
        assert next_occurrence(definition, datetime(2026, 5, 1, 12, 0, tzinfo=UTC)) is None


class TestOccurrencesBetween:
    def test_bounded_by_limit(self):
        definition = interval(3600)
        found = occurrences_between(
            definition,
            datetime(2026, 1, 1, 0, 0, tzinfo=UTC),
            datetime(2026, 1, 1, 10, 0, tzinfo=UTC),
            limit=3,
        )
        assert found == (
            datetime(2026, 1, 1, 1, 0, tzinfo=UTC),
            datetime(2026, 1, 1, 2, 0, tzinfo=UTC),
            datetime(2026, 1, 1, 3, 0, tzinfo=UTC),
        )

    def test_limit_must_be_positive(self):
        with pytest.raises(ScheduleDefinitionError):
            occurrences_between(
                interval(60),
                datetime(2026, 1, 1, tzinfo=UTC),
                datetime(2026, 1, 2, tzinfo=UTC),
                limit=0,
            )

    def test_naive_after_is_rejected(self):
        with pytest.raises(ScheduleDefinitionError):
            next_occurrence(interval(60), datetime(2026, 1, 1))


class TestTimezones:
    @pytest.mark.parametrize("name", ["Not/AZone", "", "../../etc/passwd"])
    def test_invalid_zone_rejected(self, name):
        with pytest.raises(ScheduleDefinitionError):
            zone_for(name)

    def test_valid_zone_resolves(self):
        assert str(zone_for("Africa/Lagos")) == "Africa/Lagos"

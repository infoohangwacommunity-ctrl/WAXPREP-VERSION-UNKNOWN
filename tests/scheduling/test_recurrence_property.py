"""Phase 3 — recurrence properties (spec §7.1 "recurrence and identity").

These are contract properties of ``next_interval_occurrence`` and
``next_occurrence``, not restatements of their implementation:

* every occurrence is strictly after the requested instant;
* consecutive occurrences differ by exactly one interval;
* the sequence is monotonic and never repeats;
* a definition that has ended never yields another occurrence.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from waxprep.scheduling.errors import ScheduleDefinitionError
from waxprep.scheduling.models import ScheduleDefinition, ScheduleKind
from waxprep.scheduling.recurrence import next_interval_occurrence, next_occurrence

pytestmark = pytest.mark.unit

ANCHOR = datetime(2026, 1, 1, tzinfo=UTC)
INTERVALS = st.integers(min_value=1, max_value=86_400)


@given(interval=INTERVALS, offset=st.integers(min_value=0, max_value=10_000_000))
def test_next_interval_occurrence_is_strictly_after_the_request(interval: int, offset: int) -> None:
    after = ANCHOR + timedelta(seconds=offset)

    occurrence = next_interval_occurrence(ANCHOR, interval, after)

    assert occurrence is not None
    assert occurrence > after


@given(interval=INTERVALS, offset=st.integers(min_value=0, max_value=10_000_000))
def test_successive_interval_occurrences_differ_by_exactly_one_interval(
    interval: int, offset: int
) -> None:
    first = next_interval_occurrence(ANCHOR, interval, ANCHOR + timedelta(seconds=offset))
    assert first is not None

    second = next_interval_occurrence(ANCHOR, interval, first)

    assert second is not None
    assert (second - first) == timedelta(seconds=interval)


@given(interval=INTERVALS, offset=st.integers(min_value=0, max_value=10_000_000))
def test_occurrences_are_monotonic_under_repeated_requests(interval: int, offset: int) -> None:
    cursor = ANCHOR + timedelta(seconds=offset)
    previous = cursor
    for _ in range(5):
        occurrence = next_interval_occurrence(ANCHOR, interval, cursor)
        assert occurrence is not None
        assert occurrence > previous
        previous = occurrence
        cursor = occurrence


@given(interval=st.integers(max_value=0))
def test_non_positive_interval_is_rejected(interval: int) -> None:
    with pytest.raises(ScheduleDefinitionError, match="interval_seconds must be positive"):
        next_interval_occurrence(ANCHOR, interval, ANCHOR)


@given(interval=INTERVALS, beyond=st.integers(min_value=1, max_value=1_000_000))
def test_an_ended_definition_yields_no_occurrence(interval: int, beyond: int) -> None:
    # ``end_at`` before the first candidate: the schedule has ended.
    end_at = ANCHOR + timedelta(seconds=max(0, interval - 1))
    definition = ScheduleDefinition(
        kind=ScheduleKind.INTERVAL,
        timezone="UTC",
        start_at=ANCHOR,
        interval_seconds=interval,
        end_at=end_at,
    )
    after = end_at + timedelta(seconds=beyond)

    assert next_occurrence(definition, after) is None

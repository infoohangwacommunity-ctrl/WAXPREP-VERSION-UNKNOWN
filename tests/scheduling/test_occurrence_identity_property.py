"""Occurrence identity is stable, instant-derived and timezone-normalised."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

import pytest
from hypothesis import given
from hypothesis import strategies as st

from waxprep.scheduling.models import derive_occurrence_id

pytestmark = pytest.mark.unit

NAMES = st.from_regex(r"[a-z][a-z0-9_-]{0,20}", fullmatch=True)
SECONDS = st.integers(min_value=0, max_value=2_000_000_000)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@given(name=NAMES, seconds=SECONDS)
def test_same_instant_same_identity(name: str, seconds: int) -> None:
    instant = _EPOCH + timedelta(seconds=seconds)
    assert derive_occurrence_id(name, instant) == derive_occurrence_id(name, instant)


@given(name=NAMES, seconds=SECONDS)
def test_equivalent_timezone_forms_share_identity(name: str, seconds: int) -> None:
    # The same moment expressed in UTC and in UTC+5 must derive one identity.
    utc = _EPOCH + timedelta(seconds=seconds)
    shifted = utc.astimezone(timezone(timedelta(hours=5)))
    assert derive_occurrence_id(name, utc) == derive_occurrence_id(name, shifted)


@given(name=NAMES, start=st.integers(0, 1_000_000), delta=st.integers(1, 86_400))
def test_different_instants_differ(name: str, start: int, delta: int) -> None:
    first = _EPOCH + timedelta(seconds=start)
    second = first + timedelta(seconds=delta)
    assert derive_occurrence_id(name, first) != derive_occurrence_id(name, second)


@given(first=NAMES, second=NAMES, seconds=SECONDS)
def test_different_schedule_names_differ(first: str, second: str, seconds: int) -> None:
    if first == second:
        return
    instant = _EPOCH + timedelta(seconds=seconds)
    assert derive_occurrence_id(first, instant) != derive_occurrence_id(second, instant)

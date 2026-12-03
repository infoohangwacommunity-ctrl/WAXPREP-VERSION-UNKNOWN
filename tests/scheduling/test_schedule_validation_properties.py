"""Generated negative-domain checks for schedule identities and instants.

These properties explore invalid values rejected by the actual model contract.
They do not invent validation for ``derive_occurrence_id``: its supported input
contract is an aware instant and a schedule identity validated when models are
constructed.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from waxprep.scheduling.errors import ScheduleDefinitionError
from waxprep.scheduling.models import (
    ScheduleDefinition,
    ScheduleKind,
    ScheduleRecord,
    ScheduleTarget,
)

pytestmark = pytest.mark.unit

_INVALID_NAMES = st.one_of(
    st.sampled_from(("", "single", "waxprep..job", "waxprep.job.", "Waxprep.job")),
    st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ", min_size=1, max_size=32),
    st.text(min_size=129, max_size=140),
)


@given(name=_INVALID_NAMES)
def test_schedule_record_rejects_names_outside_its_identity_contract(name: str) -> None:
    """Invalid, uppercase, malformed and overlong identities are rejected."""
    definition = ScheduleDefinition(
        kind=ScheduleKind.ONE_TIME,
        start_at="2026-01-01T00:00:00+00:00",
    )
    target = ScheduleTarget(task_name="waxprep.test.run")

    with pytest.raises(ValidationError):
        ScheduleRecord(
            name=name,
            definition=definition,
            target=target,
            created_at="2026-01-01T00:00:00+00:00",
            updated_at="2026-01-01T00:00:00+00:00",
        )


@given(instant=st.datetimes(timezones=st.none()))
def test_schedule_definition_rejects_generated_naive_instants(
    instant: datetime,
) -> None:
    """No generated naive local datetime is silently treated as an instant."""
    with pytest.raises(ScheduleDefinitionError, match="timezone-aware"):
        ScheduleDefinition(kind=ScheduleKind.ONE_TIME, start_at=instant)


@given(
    value=st.one_of(
        st.just("not-a-date"),
        st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=30),
    )
)
def test_schedule_definition_rejects_generated_non_iso_instants(value: str) -> None:
    """Malformed string inputs fail at the typed schedule-definition boundary."""
    with pytest.raises(ScheduleDefinitionError, match="ISO-8601"):
        ScheduleDefinition(kind=ScheduleKind.ONE_TIME, start_at=value)

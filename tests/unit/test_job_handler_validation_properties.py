"""Property-driven negative-domain checks for job identity registration."""

from __future__ import annotations

import string

import pytest
from hypothesis import given
from hypothesis import strategies as st

from waxprep.background.errors import JobRegistrationError
from waxprep.background.registry import JobHandler
from waxprep.contracts.envelopes import MessageEnvelope
from waxprep.contracts.models.result import OperationResult, OperationSuccess

pytestmark = pytest.mark.unit


async def _handler(  # noqa: RUF029 - required async handler protocol, no I/O
    _envelope: MessageEnvelope[OperationSuccess],
) -> OperationResult:
    return OperationResult(OperationSuccess(detail="ok"))


_INVALID_TASK_NAMES = st.one_of(
    st.text(alphabet=string.ascii_uppercase, min_size=1, max_size=32),
    st.sampled_from(("single", "waxprep..job", "waxprep.job.", "", "waxprep.job-name")),
)


@given(task_name=_INVALID_TASK_NAMES)
def test_job_handler_rejects_generated_names_outside_the_declared_identity_syntax(
    task_name: str,
) -> None:
    """A name outside the documented lower-case dotted form never registers."""
    with pytest.raises(JobRegistrationError, match="Task name"):
        JobHandler(
            task_name=task_name,
            payload_type=OperationSuccess,
            handler=_handler,
        )


@given(
    first=st.from_regex(r"[a-z][a-z0-9]{0,8}", fullmatch=True),
    suffix=st.from_regex(r"[a-z0-9]{1,8}", fullmatch=True),
)
def test_generated_valid_job_identities_are_accepted(first: str, suffix: str) -> None:
    """Every generated dotted lower-case identity follows JobHandler's contract."""
    task_name = f"{first}.{suffix}"
    registered = JobHandler(
        task_name=task_name,
        payload_type=OperationSuccess,
        handler=_handler,
    )

    assert registered.task_name == task_name

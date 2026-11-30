"""A bounded retry never exceeds its configured attempt limit."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from waxprep.errors.retry import RetryPolicy, run_with_retry
from waxprep.errors.taxonomy import DependencyTimeoutError

pytestmark = pytest.mark.unit


async def _no_sleep(_delay: float) -> None:  # noqa: RUF029 - injected to avoid real waits
    return None


@pytest.mark.asyncio
@given(max_attempts=st.integers(min_value=1, max_value=6))
async def test_retry_never_exceeds_the_attempt_limit(max_attempts: int) -> None:
    calls = 0

    async def always_fails() -> None:  # noqa: RUF029 - raises without awaiting
        nonlocal calls
        calls += 1
        raise DependencyTimeoutError("transient")

    policy = RetryPolicy(max_attempts=max_attempts, base_delay=0.0, total_budget=10.0)
    with pytest.raises(DependencyTimeoutError):
        await run_with_retry(always_fails, policy=policy, sleep=_no_sleep)

    # Exactly the configured number of attempts were made: no more, no fewer.
    assert calls == max_attempts


@pytest.mark.asyncio
@given(max_attempts=st.integers(min_value=1, max_value=6))
async def test_a_permanent_failure_is_never_retried(max_attempts: int) -> None:
    from waxprep.errors.taxonomy import ValidationError

    calls = 0

    async def permanent() -> None:  # noqa: RUF029 - raises without awaiting
        nonlocal calls
        calls += 1
        raise ValidationError("bad input")

    policy = RetryPolicy(max_attempts=max_attempts, base_delay=0.0, total_budget=10.0)
    with pytest.raises(ValidationError):
        await run_with_retry(permanent, policy=policy, sleep=_no_sleep)

    assert calls == 1


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_attempts": 0},
        {"base_delay": -1.0},
        {"total_budget": 0.0},
        {"jitter": 2.0},
    ],
)
def test_invalid_policy_boundaries_are_rejected(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        RetryPolicy(**kwargs)

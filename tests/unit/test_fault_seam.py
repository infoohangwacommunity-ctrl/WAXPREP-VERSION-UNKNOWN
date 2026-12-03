"""Contract tests for registry-driven fault injection at existing boundaries.

These test the *fault machinery itself*; otherwise it would be untested support
code that could quietly stop modelling what it claims.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from tests.support.faults import (
    ConnectionInterrupted,
    DuplicateDelivery,
    FaultPlan,
    FaultRegistry,
    MalformedResponse,
    PartialResponse,
    PassThrough,
    ProcessTerminated,
    Raises,
    RejectedSubmission,
    SubmissionRejectedError,
    Terminated,
    Timeout,
    Unavailable,
    default_registry,
    plan_from_names,
)

pytestmark = pytest.mark.unit


async def _ok() -> str:  # noqa: RUF029 - shape of the boundary being wrapped
    return "value"


def test_registry_exposes_every_documented_fault_model() -> None:
    # §7.7 names these behaviours; the registry is the open catalogue of them.
    expected = {
        "none",
        "unavailable",
        "timeout",
        "connection_interrupted",
        "delayed",
        "exception",
        "duplicate_delivery",
        "rejected_submission",
        "malformed_response",
        "partial_response",
        "terminated",
    }
    assert expected <= set(default_registry().names())


def test_registration_is_the_extension_seam() -> None:
    # A new fault model must be addable without editing any lookup in the core.
    registry = default_registry()
    registry.register("plugin_fault", PassThrough)
    assert isinstance(registry.create("plugin_fault"), PassThrough)
    assert "plugin_fault" in registry.names()


def test_registration_can_start_from_nothing() -> None:
    registry = FaultRegistry()
    assert registry.names() == ()
    registry.register("none", PassThrough)
    assert registry.create("none").name == "none"


def test_duplicate_and_empty_registration_are_rejected() -> None:
    registry = default_registry()
    with pytest.raises(ValueError, match="already registered"):
        registry.register("timeout", Timeout)
    with pytest.raises(ValueError, match="non-empty"):
        registry.register("  ", Timeout)


def test_unknown_fault_name_fails_loudly() -> None:
    with pytest.raises(KeyError, match="nope"):
        default_registry().create("nope")


def test_plan_consumes_in_order_then_sticks_on_the_last_entry() -> None:
    plan = FaultPlan((Timeout(), PassThrough()))
    assert plan.next().name == "timeout"
    assert plan.next().name == "none"
    assert plan.next().name == "none"  # sticky tail
    plan.reset()
    assert plan.next().name == "timeout"


def test_empty_plan_is_pass_through() -> None:
    plan = FaultPlan()
    assert len(plan) == 0
    assert plan.next().name == "none"


def test_plan_from_names_resolves_through_the_registry() -> None:
    plan = plan_from_names(default_registry(), ["unavailable", "none"])
    assert [plan.next().name, plan.next().name] == ["unavailable", "none"]


# ── Behaviour semantics ────────────────────────────────────────────────────


def test_unavailable_never_runs_the_operation() -> None:
    ran = False

    async def operation() -> str:  # noqa: RUF029 - boundary shape
        nonlocal ran
        ran = True
        return "value"

    async def scenario() -> None:
        with pytest.raises(RuntimeError, match="unavailable"):
            await Unavailable().run(operation)

    asyncio.run(scenario())
    assert ran is False


def test_timeout_never_runs_the_operation() -> None:
    ran = False

    async def operation() -> str:  # noqa: RUF029 - boundary shape
        nonlocal ran
        ran = True
        return "value"

    async def scenario() -> None:
        with pytest.raises(TimeoutError):
            await Timeout().run(operation)

    asyncio.run(scenario())
    assert ran is False


def test_connection_interruption_never_runs_the_operation() -> None:
    ran = False

    async def operation() -> str:  # noqa: RUF029 - boundary shape
        nonlocal ran
        ran = True
        return "value"

    async def scenario() -> None:
        with pytest.raises(ConnectionError, match="interrupted"):
            await ConnectionInterrupted().run(operation)

    asyncio.run(scenario())
    assert ran is False


def test_rejected_submission_is_distinct_from_unavailable() -> None:
    async def scenario() -> None:
        with pytest.raises(SubmissionRejectedError):
            await RejectedSubmission().run(_ok)

    asyncio.run(scenario())


def test_duplicate_delivery_runs_twice_and_returns_the_first_result() -> None:
    calls: list[int] = []

    async def operation() -> int:  # noqa: RUF029 - boundary shape
        calls.append(len(calls))
        return len(calls)

    assert asyncio.run(DuplicateDelivery().run(operation)) == 1
    assert calls == [0, 1]


def test_malformed_and_partial_responses_reshape_the_result() -> None:
    assert asyncio.run(MalformedResponse(payload={"wrong": "shape"}).run(_ok)) == {"wrong": "shape"}
    assert asyncio.run(PartialResponse(length=2).run(_ok)) == "va"


def test_raises_preserves_the_supplied_error_type() -> None:
    async def scenario() -> None:
        with pytest.raises(ValueError, match="boom"):
            await Raises(ValueError("boom")).run(_ok)

    asyncio.run(scenario())


def test_termination_is_a_base_exception_the_subject_cannot_swallow() -> None:
    assert issubclass(ProcessTerminated, BaseException)
    assert not issubclass(ProcessTerminated, Exception)

    async def scenario() -> None:
        with pytest.raises(ProcessTerminated):
            await Terminated().run(_ok)

    asyncio.run(scenario())


def test_a_subject_catching_exception_still_sees_termination() -> None:
    # A component whose cleanup does ``except Exception`` must not absorb a
    # crashed-process fault; that is why termination derives from BaseException.
    caught: list[str] = []

    async def guarded() -> str:
        try:
            await Terminated().run(_ok)
        except Exception as exc:
            caught.append(type(exc).__name__)
        return "survived"

    with pytest.raises(ProcessTerminated):
        asyncio.run(guarded())
    assert caught == []


def test_pass_through_returns_the_operation_result() -> None:
    async def operation() -> Any:  # noqa: RUF029 - boundary shape
        return 42

    assert asyncio.run(PassThrough().run(operation)) == 42

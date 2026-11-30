"""Stage 19 — stateful exploration of the background job registry.

Hypothesis drives register / resolve / execute sequences against ``JobRegistry``
and compares the outcome to a plain ``dict`` mirror. Task identities are
generated, never a fixed catalogue of business jobs (open-world requirement).

Scope note: this machine proves *registry* state (registration, resolution,
duplicate handling) plus the registry's triage of malformed envelopes. It does
not claim broker, worker-process or delivery guarantees — those live in Stage 19
runtime tests.
"""

from __future__ import annotations

import asyncio

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from waxprep.background.errors import JobRegistrationError, JobValidationError
from waxprep.background.registry import JobHandler, JobRegistry
from waxprep.contracts.envelopes import MessageEnvelope
from waxprep.contracts.models.result import OperationResult, OperationStatus, OperationSuccess

pytestmark = pytest.mark.unit

MACHINE_SETTINGS = settings(
    max_examples=25,
    stateful_step_count=12,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)

TASK = st.from_regex(r"[a-z][a-z0-9]*\.[a-z0-9]+", fullmatch=True)


async def _noop_handler(_envelope: MessageEnvelope[OperationSuccess]) -> OperationResult:  # noqa: RUF029
    return OperationResult(OperationSuccess(status=OperationStatus.SUCCESS))


def _handler(task_name: str) -> JobHandler[OperationSuccess]:
    return JobHandler(task_name=task_name, payload_type=OperationSuccess, handler=_noop_handler)


@MACHINE_SETTINGS
class JobRegistryMachine(RuleBasedStateMachine):
    """Shared task identities are generated; the model is a dict mirror."""

    def __init__(self) -> None:
        super().__init__()
        self.registry = JobRegistry()
        self.model: dict[str, JobHandler[OperationSuccess]] = {}
        self._loop = asyncio.new_event_loop()

    def teardown(self) -> None:
        self._loop.close()
        super().teardown()

    @rule(task=TASK)
    def register(self, task: str) -> None:
        duplicate = task in self.model
        handler = _handler(task)
        try:
            self.registry.register(handler)
        except JobRegistrationError:
            assert duplicate
            # The original handler must be untouched by the rejected duplicate.
            assert self.registry.resolve(task) is self.model[task]
            return
        assert not duplicate
        self.model[task] = handler

    @rule(task=TASK)
    def resolve(self, task: str) -> None:
        if task in self.model:
            assert self.registry.resolve(task) is self.model[task]
        else:
            with pytest.raises(JobRegistrationError):
                self.registry.resolve(task)

    @rule()
    def execute_malformed(self) -> None:
        # No message_type: must be rejected, and must not mutate the registry.
        with pytest.raises(JobValidationError):
            self._loop.run_until_complete(self.registry.execute({}))
        assert {name: self.registry.resolve(name) for name in self.model} == self.model

    @rule(task=TASK)
    def execute_unknown_task_raises(self, task: str) -> None:
        # A well-formed header for an unregistered task fails at resolution.
        if task not in self.model:
            with pytest.raises(JobRegistrationError):
                self._loop.run_until_complete(self.registry.execute({"message_type": task}))

    @invariant()
    def registry_matches_model(self) -> None:
        assert set(self.registry.task_names) == set(self.model)
        for task, handler in self.model.items():
            assert self.registry.resolve(task) is handler


TestJobRegistryMachine = JobRegistryMachine.TestCase

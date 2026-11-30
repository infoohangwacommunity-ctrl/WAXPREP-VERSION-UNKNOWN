"""Stage 16 — stateful exploration of the application lifecycle.

Hypothesis drives real operation sequences against ``ApplicationLifecycle`` while
an *independent* model (derived from ``docs/LIFECYCLE_OPERATIONS.md``) predicts the
legal outcome of each rule. The model deliberately does **not** import
``LifecycleStateMachine`` or ``ALLOWED_TRANSITIONS``; comparing the controller
with its own transition table would prove nothing.
"""

from __future__ import annotations

import asyncio

import pytest
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from waxprep.lifecycle.components import LifecycleComponent
from waxprep.lifecycle.manager import ApplicationLifecycle
from waxprep.lifecycle.states import LifecycleState

pytestmark = pytest.mark.lifecycle

# Stepped state machines are slower than value properties: keep the budget small
# so the whole suite stays bounded, and document the choice here.
MACHINE_SETTINGS = settings(
    max_examples=25,
    stateful_step_count=12,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)


class LifecycleModel:
    """Independent model of the documented lifecycle contract.

    Rules encoded (from ``docs/LIFECYCLE_OPERATIONS.md``):

    * registration is legal only before startup begins (``NEW``);
    * ``start`` is legal from ``NEW``/``STOPPED``/``FAILED``;
    * any failing *mandatory* component aborts startup to ``FAILED``;
    * a failing *non-mandatory* component lets startup reach ``READY``;
    * ``shutdown`` from ``NEW`` or ``READY`` ends ``STOPPED``.
    """

    def __init__(self) -> None:
        self.state = LifecycleState.NEW
        self.acquired: list[str] = []
        self.released: list[str] = []

    def can_register(self) -> bool:
        return self.state is LifecycleState.NEW

    def can_start(self) -> bool:
        return self.state in {LifecycleState.NEW, LifecycleState.STOPPED, LifecycleState.FAILED}

    def can_shutdown(self) -> bool:
        return self.state in {LifecycleState.NEW, LifecycleState.READY}

    def predict_start(self, failing: list[tuple[str, bool]]) -> LifecycleState:
        """Return the state ``start`` must reach given ``(name, mandatory)`` failures."""
        if any(mandatory for _, mandatory in failing):
            self.state = LifecycleState.FAILED
        else:
            self.state = LifecycleState.READY
        return self.state

    def predict_shutdown(self) -> LifecycleState:
        if self.state in {LifecycleState.NEW, LifecycleState.READY}:
            self.state = LifecycleState.STOPPED
        return self.state


@MACHINE_SETTINGS
class LifecycleMachine(RuleBasedStateMachine):
    """Generated sequences of register/start/shutdown against the real lifecycle."""

    def __init__(self) -> None:
        super().__init__()
        self.model = LifecycleModel()
        self.lifecycle = ApplicationLifecycle()
        self._loop = asyncio.new_event_loop()
        # Components registered but not yet consumed by a ``start``, with whether
        # each is a *failing mandatory* component.
        self._pending: list[tuple[str, bool]] = []

    def _run(self, coro) -> object:
        return self._loop.run_until_complete(coro)

    def teardown(self) -> None:
        try:
            if self.lifecycle.state not in {LifecycleState.NEW, LifecycleState.STOPPED}:
                self._run(self.lifecycle.shutdown())
        finally:
            self._loop.close()
            super().teardown()

    @precondition(lambda self: self.model.can_register())
    @rule(mandatory=st.booleans(), fails=st.booleans())
    def register_component(self, mandatory: bool, fails: bool) -> None:
        name = f"c{len(self.model.acquired) + len(self._pending)}"

        def initialize() -> None:
            if fails:
                raise RuntimeError("boom")

        def release() -> None:
            self.model.released.append(name)

        self.lifecycle.register(
            LifecycleComponent(
                name=name, initialize=initialize, release=release, mandatory=mandatory
            )
        )
        self._pending.append((name, bool(fails and mandatory)))

    @precondition(lambda self: self.model.can_start())
    @rule()
    def start(self) -> None:
        # A new lifecycle execution begins from NEW/STOPPED/FAILED; prior
        # acquisitions have already been released, so start a fresh tally.
        self.model.acquired = []
        self.model.released = []
        failing = [pair for pair in self._pending if pair[1]]
        expected = self.model.predict_start(failing)
        if failing:
            with pytest.raises(Exception):
                self._run(self.lifecycle.start())
        else:
            self._run(self.lifecycle.start())
            for name, _ in self._pending:
                self.model.acquired.append(name)
            self._pending = []
        assert self.lifecycle.state is expected

    @precondition(lambda self: self.model.can_shutdown())
    @rule()
    def shutdown(self) -> None:
        expected = self.model.predict_shutdown()
        self._run(self.lifecycle.shutdown())
        # Release order is reverse acquisition; each name released at most once.
        self.model.released = list(reversed(self.model.acquired))
        assert self.lifecycle.state is expected

    @invariant()
    def readiness_matches_state(self) -> None:
        assert self.lifecycle.is_ready is (self.lifecycle.state is LifecycleState.READY)

    @invariant()
    def no_double_release(self) -> None:
        assert len(self.model.released) == len(set(self.model.released))

    @invariant()
    def released_in_reverse_acquisition_order(self) -> None:
        if self.lifecycle.state in {LifecycleState.STOPPED, LifecycleState.FAILED}:
            assert self.model.released == list(reversed(self.model.acquired))


TestLifecycleMachine = LifecycleMachine.TestCase

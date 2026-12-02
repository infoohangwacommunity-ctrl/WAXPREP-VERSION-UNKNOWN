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
        #: Components a successful ``initialize`` acquired; ``acquired`` is
        #: bookkeeping for rule preconditions and names.
        self.acquired: list[str] = []
        #: Release callbacks the real lifecycle actually fired, in order. Written
        #: only by the component's ``release`` closure — never derived.
        self.released: list[str] = []
        #: The release order the contract requires, accumulated across the run.
        #: Written only by the ``predict_*`` methods.
        self.expected_released: list[str] = []

    def can_register(self) -> bool:
        return self.state is LifecycleState.NEW

    def can_start(self) -> bool:
        return self.state in {LifecycleState.NEW, LifecycleState.STOPPED, LifecycleState.FAILED}

    def can_shutdown(self) -> bool:
        return self.state in {LifecycleState.NEW, LifecycleState.READY}

    def predict_start(self, acquired: list[str], failing: bool) -> LifecycleState:
        """Predict the state and release order of one ``start`` attempt.

        ``acquired`` is everything the run will successfully initialise before
        the outcome. A failing mandatory component aborts startup to ``FAILED``
        and rolls those acquisitions back most-recent-first; otherwise startup
        reaches ``READY`` and holds them. A non-mandatory failure acquires
        nothing, so the caller excludes it from ``acquired``.
        """
        if failing:
            self.expected_released.extend(reversed(acquired))
            self.acquired = []
            self.state = LifecycleState.FAILED
        else:
            self.acquired = list(acquired)
            self.state = LifecycleState.READY
        return self.state

    def predict_shutdown(self) -> LifecycleState:
        """Predict shutdown: release everything held, most recent first.

        Only a successful ``initialize`` pushes a release callback, so
        ``acquired`` is the complete set of held resources. Shutdown from
        ``NEW`` therefore releases nothing, and the set is cleared so a later
        start cannot re-release it.
        """
        if self.state in {LifecycleState.NEW, LifecycleState.READY}:
            self.expected_released.extend(reversed(self.acquired))
            self.acquired = []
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
        # Every component registered so far, in registration order:
        # ``(name, fails, mandatory)``. ``start`` re-initialises *all* of them,
        # not merely the ones registered since the previous execution.
        self._pending: list[tuple[str, bool, bool]] = []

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
        name = f"c{len(self._pending)}"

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
        self._pending.append((name, bool(fails), bool(mandatory)))

    @precondition(lambda self: self.model.can_start())
    @rule()
    def start(self) -> None:
        # A lifecycle execution re-initialises *every* registered component, so
        # both tallies restart here and ``_pending`` is retained (not cleared).
        self.model.acquired = []
        self.model.released = []
        self.model.expected_released = []
        failing = [pair for pair in self._pending if pair[1] and pair[2]]
        # Components before the first failing-mandatory one successfully
        # initialise; a non-mandatory failure is degraded and skipped.
        acquired: list[str] = []
        for name, fails, mandatory in self._pending:
            if fails:
                if mandatory:
                    break
                continue
            acquired.append(name)
        expected = self.model.predict_start(acquired, bool(failing))
        if failing:
            with pytest.raises(Exception):
                self._run(self.lifecycle.start())
        else:
            self._run(self.lifecycle.start())
        assert self.lifecycle.state is expected

    @precondition(lambda self: self.model.can_shutdown())
    @rule()
    def shutdown(self) -> None:
        expected = self.model.predict_shutdown()
        self._run(self.lifecycle.shutdown())
        # ``released`` holds the callbacks the real lifecycle fired; the
        # invariant compares it against ``expected_released``. Nothing here
        # derives one from the other.
        assert self.lifecycle.state is expected

    @invariant()
    def readiness_matches_state(self) -> None:
        assert self.lifecycle.is_ready is (self.lifecycle.state is LifecycleState.READY)

    @invariant()
    def no_double_release(self) -> None:
        assert len(self.model.released) == len(set(self.model.released))

    @invariant()
    def released_in_reverse_acquisition_order(self) -> None:
        # ``released`` holds the callbacks the real lifecycle fired;
        # ``expected_released`` is the contract's prediction. Comparing them is
        # a genuine oracle: a wrong order or a missing release both fail.
        assert self.model.released == self.model.expected_released


TestLifecycleMachine = LifecycleMachine.TestCase


# ── Model contract: the model must predict production, not itself ────────────
#
# These pin the reference model directly. Without them the machine's oracle is
# self-fulfilling: the shutdown rule *derives* the expected release order from
# the model's own bookkeeping instead of predicting what the lifecycle must do.
# The divergence they describe was found by stress-running the machine at
# ``max_examples=400``: ``register(c0, optional, ok)`` then ``shutdown`` from
# ``NEW``. Production correctly released nothing; the old model predicted one
# release because it never cleared ``acquired`` on a shutdown from ``NEW``.


class TestLifecycleModelContract:
    """The reference model obeys the documented lifecycle contract."""

    def test_shutdown_from_new_releases_nothing_it_never_acquired(self) -> None:
        model = LifecycleModel()
        # Nothing was ever initialised, so nothing may be released.
        model.acquired = []

        expected = model.predict_shutdown()

        assert expected is LifecycleState.STOPPED
        assert model.expected_released == []

    def test_shutdown_from_ready_releases_in_reverse_acquisition_order(self) -> None:
        model = LifecycleModel()
        model.state = LifecycleState.READY
        model.acquired = ["c0", "c1", "c2"]

        expected = model.predict_shutdown()

        assert expected is LifecycleState.STOPPED
        assert model.expected_released == ["c2", "c1", "c0"]

    def test_shutdown_clears_the_acquired_set(self) -> None:
        # After a release nothing is held; a later start must not re-release it.
        model = LifecycleModel()
        model.state = LifecycleState.READY
        model.acquired = ["c0"]

        model.predict_shutdown()

        assert model.acquired == []

    def test_rollback_after_a_mandatory_failure_releases_holders_in_reverse(self) -> None:
        model = LifecycleModel()
        # c0 and c1 succeeded before c2 failed mandatory: only those two were
        # pushed onto the exit stack, released most-recent-first.
        acquired = ["c0", "c1"]

        assert model.predict_start(acquired, failing=True) is LifecycleState.FAILED
        assert model.expected_released == ["c1", "c0"]
        assert model.acquired == []

    def test_a_successful_start_holds_its_acquisitions(self) -> None:
        model = LifecycleModel()

        assert model.predict_start(["c0", "c1"], failing=False) is LifecycleState.READY
        assert model.acquired == ["c0", "c1"]
        assert model.expected_released == []

    def test_a_non_mandatory_failure_never_acquires_the_component(self) -> None:
        # A degraded component is excluded from ``acquired`` by the caller, so
        # the model must hold nothing for it and predict no release.
        model = LifecycleModel()

        assert model.predict_start([], failing=False) is LifecycleState.READY
        assert model.acquired == []
        assert model.expected_released == []

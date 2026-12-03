# Phase 4 — Stateful Testing: Implementation Plan

**Status:** Completed — historical implementation plan. Do not execute it as an unstarted task.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add three independent Hypothesis state machines (lifecycle, job registry, scheduler) with independent reference models, plus the team review's three Phase 3 fixes.

**Architecture:** Each machine is a `RuleBasedStateMachine` in its own module with a small independent model class defined in the same file (never importing the production state machine). Machines are independent; no cross-component sequences. Scheduler uses `FrozenClock` + in-memory store + the existing `BackgroundRuntime` double.

**Tech Stack:** Python 3.14, pytest, Hypothesis (`RuleBasedStateMachine`, already declared).

**Spec:** `docs/superpowers/specs/2026-11-30-phase-4-stateful-testing-design.md`

## Global Constraints

- No new dependency.
- Three **independent** machines; never one combined machine.
- Models must be independent — do **not** import `ALLOWED_TRANSITIONS` or `LifecycleStateMachine`.
- Scheduler must assert **at-least-once**, never exactly-once.
- No real sleeps; `FrozenClock` only.
- 100% line + 100% branch must stay; run the full gate.
- Names are generated, not hardcoded catalogues (open-world).

## Review Focus

- **Lifecycle `shutdown()` from `NEW`**: it is legal and must end `STOPPED` — a model that forbids it would be wrong.
- **Duplicate register**: the rejection must leave the original intact (both lifecycle and job registry).
- **Scheduler paused/deleted**: a paused schedule must not dispatch; a deleted one must not reappear.
- **At-least-once**: a crash between dispatch and finalise may resubmit — never assert exactly-once.
- **Cleanup isolation**: every generated sequence must leave no leaked background task.

---

### Task 1: Phase 3 review fixes

**Files:**
- Modify: `tests/contract/test_serialization_property.py`
- Modify: `tests/scheduling/test_occurrence_identity_property.py`
- Modify: `tests/unit/test_registry_property.py` (add malformed-adapter case)
- Modify: `tests/unit/test_retry_property.py` (add invalid-policy case)

**Interfaces:** none produced; this only tightens existing tests.

- [ ] **Step 1: Tighten the serialization assertions**

Replace the broad `pytest.raises(Exception)` cases with:

```python
from pydantic import ValidationError

def test_oversized_detail_is_rejected_by_the_model() -> None:
    with pytest.raises(ValidationError):
        OperationSuccess(status=OperationStatus.SUCCESS, detail="x" * 600)

def test_dump_contract_rejects_a_payload_over_the_limit() -> None:
    value = OperationSuccess(status=OperationStatus.SUCCESS, detail="y" * 400)
    with pytest.raises(ContractSerializationError):
        dump_contract(OperationSuccess, value, limits=ValidationLimits(max_payload_bytes=10))
```

Confirm `ValidationLimits(max_payload_bytes=…)` is the real field in `contracts/validation.py`; adjust the field name if not.

- [ ] **Step 2: Run it**

Run: `uv run pytest tests/contract/test_serialization_property.py -q -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 3: Remove the redundant identity test**

Delete `test_same_instant_same_identity` from `tests/scheduling/test_occurrence_identity_property.py`. Keep the tz-equivalence, different-instant, and different-name tests.

- [ ] **Step 4: Add the invalid-domain cases**

In `tests/unit/test_registry_property.py` add a test that a malformed adapter (no `handle_message`) raises `ValueError`, and in `tests/unit/test_retry_property.py` a parametrised test that `RetryPolicy(max_attempts=0)`, `base_delay=-1`, `total_budget=0`, and `jitter=2.0` each raise `ValueError`.

- [ ] **Step 5: Commit**

```bash
git add tests/contract/test_serialization_property.py tests/scheduling/test_occurrence_identity_property.py tests/unit/test_registry_property.py tests/unit/test_retry_property.py
git commit -m "test: tighten Phase 3 invalid-domain coverage per review"
```

---

### Task 2: Lifecycle state machine

**Files:**
- Create: `tests/lifecycle/test_lifecycle_stateful.py`
- Test: same file

**Interfaces:**
- Consumes: `ApplicationLifecycle(timeouts=None, background=None)`; `register(component)`; `async start()->LifecycleReport`; `async shutdown()->LifecycleReport`; properties `state`, `is_ready`, `components`; `LifecycleComponent(name, initialize=None, release=None, mandatory=True, depends_on=())`; `LifecycleState`; errors `LifecycleTransitionError`, `ResourceOwnershipError`, `LifecycleError`.
- Produces: nothing other tasks use.

- [ ] **Step 1: Write the model + machine**

Structure (write the full body; the model must not import `LifecycleStateMachine`):

```python
import asyncio
import pytest
from hypothesis import HealthCheck, settings
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule
from waxprep.lifecycle.components import LifecycleComponent
from waxprep.lifecycle.manager import ApplicationLifecycle
from waxprep.lifecycle.states import LifecycleState

pytestmark = pytest.mark.lifecycle

SETTINGS = settings(max_examples=30, stateful_step_count=15, deadline=None,
                    suppress_health_check=[HealthCheck.too_slow])

class LifecycleModel:
    """Independent model of the documented lifecycle contract."""
    state = LifecycleState.NEW
    names: set[str]
    acquired: list[str]
    released: list[str]
    def can_register(self) -> bool: ...
    def predict_start(self, failing_mandatory: bool) -> LifecycleState: ...

@SETTINGS
class LifecycleMachine(RuleBasedStateMachine):
    def __init__(self): ...
    @precondition(lambda self: self.model.can_register())
    @rule(...)
    def register_component(self): ...
    @rule()
    def start(self): ...
    @rule()
    def shutdown(self): ...
    @invariant()
    def state_matches(self): ...
    @invariant()
    def no_double_release(self): ...
```

Rules: `register_component(mandatory, fails)` (name generated `c{n}`; increment), `start`, `shutdown`. Run async calls on a per-machine event loop created in `__init__` and closed in `teardown`.

- [ ] **Step 2: Reconcile the model with documented behaviour**

Run: `uv run pytest tests/lifecycle/test_lifecycle_stateful.py -q -p no:cacheprovider -o addopts=""`
Expected: PASS once `predict_start`/shutdown encode the documented rules: `start` legal from `{NEW, STOPPED, FAILED}`; failing mandatory component ⇒ `FAILED`, not ready; `shutdown` from `NEW` ⇒ `STOPPED`; `shutdown` from `READY` ⇒ `STOPPED`; second `shutdown` after completion is idempotent.

- [ ] **Step 3: Add the reverse-order / no-double-release invariant**

In a terminal state, assert `self.model.released == list(reversed(self.model.acquired))` and no duplicates.

- [ ] **Step 4: Confirm the model is independent**

`grep -n "LifecycleStateMachine\|ALLOWED_TRANSITIONS" tests/lifecycle/test_lifecycle_stateful.py` must return nothing.

- [ ] **Step 5: Commit**

```bash
git add tests/lifecycle/test_lifecycle_stateful.py
git commit -m "test(lifecycle): independent state-machine model of the lifecycle contract"
```

---

### Task 3: JobRegistry state machine

**Files:**
- Create: `tests/unit/test_job_registry_stateful.py`
- Test: same file

**Interfaces:**
- Consumes: `JobRegistry()`; `register(handler)`; `resolve(task_name)`; `execute(raw_envelope)`; `task_names`; `JobHandler(task_name, payload_type, handler)`; `JobRegistrationError`. `payload_type` must be a real `ContractModel` — use `OperationSuccess`.
- Produces: nothing other tasks use.

- [ ] **Step 1: Write the machine with a dict-mirror model**

Rules: `register(name)` (name generated, `.`-separated, unique or duplicate), `resolve(name)`, `execute(garbage)`.

- [ ] **Step 2: Assert the invariants**

For every registered name, `resolve(name)` returns that same handler; an unregistered name raises `JobRegistrationError`; a duplicate register raises and `resolve(original)` still returns the original; `execute` with a malformed envelope raises `JobValidationError` and does not mutate the registry.

- [ ] **Step 3: Run it**

Run: `uv run pytest tests/unit/test_job_registry_stateful.py -q -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add tests/unit/test_job_registry_stateful.py
git commit -m "test(background): registry state machine, duplicate-safe and open-world"
```

---

### Task 4: Scheduler state machine (clock-controlled)

**Files:**
- Create: `tests/scheduling/test_scheduler_stateful.py`
- Test: same file

**Interfaces:**
- Consumes: `InMemoryScheduleStore.started_for_testing()`; `FrozenClock(start)`; `ScheduleManager(store=, clock=)` with `create/replace/pause/resume/delete`; `SchedulingRuntime(store=, dispatcher=, clock=, owner=, lease_seconds=)` with `tick(now=None)`; `DueOccurrenceDispatcher(background)`; a `RecordingBackgroundRuntime` double copied from `tests/scheduling/test_runtime.py`.
- Produces: nothing other tasks use.

- [ ] **Step 1: Write the machine with a clock-driven model**

Model tracks `{name → (state, start_at, interval_seconds)}` and `dispatched: set[tuple[str, str]]`. Rules: `create(interval)`, `pause(name)`, `resume(name)`, `delete(name)`, `advance(seconds)`, `tick()`.

- [ ] **Step 2: Assert the invariants**

- not-due ⇒ not dispatched; paused ⇒ not dispatched; deleted ⇒ not dispatched thereafter;
- with a single runtime and unchanged clock, no `(name, iso)` is dispatched twice;
- `next_due_at` is monotonic non-decreasing across ticks.

- [ ] **Step 3: Run it**

Run: `uv run pytest tests/scheduling/test_scheduler_stateful.py -q -p no:cacheprovider -o addopts=""`
Expected: PASS. If a repeated submission appears only after a simulated crash, that is the **at-least-once** allowance — encode it explicitly rather than failing.

- [ ] **Step 4: Commit**

```bash
git add tests/scheduling/test_scheduler_stateful.py
git commit -m "test(scheduling): clock-controlled scheduler state machine, at-least-once"
```

---

### Task 5: Full gate + report

**Files:**
- Modify: `tests/README.md` (note the three state machines and their budgets)

**Interfaces:** none.

- [ ] **Step 1: Document the machines and budgets in `tests/README.md`**

- [ ] **Step 2: Run the full blocking gate and record the measured time**

Run: `uv run pytest && uv run ruff check src/ tests/ && uv run ruff format --check src/ tests/ && uv run mypy src/`
Expected: PASS at 100.00% line + branch; record the wall-clock time.

- [ ] **Step 3: Commit**

```bash
git add tests/README.md
git commit -m "docs(tests): document the three stateful machines"
```

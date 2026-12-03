# Phase 3 — Property-Based Testing Expansion: Implementation Plan

**Status:** Completed — historical implementation plan. Do not execute it as an unstarted task.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace 15 ad-hoc Hypothesis settings with one governed deep profile, then add contract-derived properties to four architectural mechanisms (contract serialization, registries, retry bounds, schedule occurrence identity).

**Architecture:** One `deep` Hypothesis profile registered in `tests/conftest.py` and loaded by default; existing inline `@settings` removed so every property inherits it. Four new property modules, each with a valid-domain strategy, an invalid/boundary strategy, and a negative case. This is a test-infrastructure phase: no production source changes.

**Tech Stack:** Python 3.14, pytest, Hypothesis (already declared `>=6.0.0`), pydantic.

**Spec:** `docs/superpowers/specs/2026-11-30-phase-3-property-based-testing-design.md`

## Global Constraints

- No new dependency. Hypothesis is already in `pyproject.toml`.
- The single profile's `max_examples` must be **≥** every value it replaces (current max 40) → use **300**.
- One profile only; no `fast` profile.
- 100% line and 100% branch coverage must stay — run the full gate.
- Do not change the 100% `fail_under`; do not weaken the gate.
- Every property must be justified by a contract, not restate the implementation.
- Tests live in the category directory matching their marker (see `tests/README.md`).

## Review Focus

- **A property that only tests the happy path** would pass while a real domain boundary (empty string, zero, max int) breaks — each target gets an invalid-domain strategy and a negative case.
- **A migrated test that silently weakens** — the migration must raise, never lower, example counts; a test asserts the profile value ≥ the old value.
- **A registry property that assumes insertion order** — lookup must be order-independent; a test shuffles registration order.
- **A retry property that passes because the operation never fails** — the property must exercise the failing branch (an operation that always raises a RETRYABLE error).
- **An occurrence-identity property that ignores timezone/instant normalisation** — the same instant expressed in different tz-aware forms must map to one identity.

---

### Task 1: Deep Hypothesis profile + migration

**Files:**
- Create: `tests/hypothesis_profile.py`
- Modify: `tests/conftest.py` (import + load profile)
- Modify: `tests/contract/test_contract_properties.py` (remove inline `@settings`)
- Modify: `tests/detector/test_property.py` (remove inline `@settings`)
- Modify: `tests/lifecycle/test_lifecycle.py` (remove inline `@settings` on the two `@given` tests)
- Test: `tests/regression/test_hypothesis_profile.py`

**Interfaces:**
- Produces: `DEEP_MAX_EXAMPLES: int = 300` in `tests/hypothesis_profile.py`, and a Hypothesis profile named `"deep"` loaded at import of `tests/conftest.py`.

- [ ] **Step 1: Write the failing migration-strength test**

```python
# tests/regression/test_hypothesis_profile.py
from hypothesis import settings

from tests.hypothesis_profile import DEEP_MAX_EXAMPLES

PREVIOUS_MAX_EXAMPLES = (20, 30, 40)  # every inline value the migration removed

def test_deep_profile_is_registered_and_loaded():
    profile = settings.get_profile("deep")
    assert profile.max_examples == DEEP_MAX_EXAMPLES
    assert DEEP_MAX_EXAMPLES >= max(PREVIOUS_MAX_EXAMPLES)

def test_deep_profile_is_the_default():
    assert settings.default.max_examples == DEEP_MAX_EXAMPLES
```

- [ ] **Step 2: Run the test to verify it fails**

Run: `uv run pytest tests/regression/test_hypothesis_profile.py -q -p no:randomly -p no:cacheprovider -o addopts=""`
Expected: FAIL — `ModuleNotFoundError: tests.hypothesis_profile`.

- [ ] **Step 3: Create the profile module**

```python
# tests/hypothesis_profile.py
"""Single deep Hypothesis profile used by every property test."""

from __future__ import annotations

from hypothesis import HealthCheck, settings

#: Greater than or equal to every inline setting this profile replaces (max 40).
DEEP_MAX_EXAMPLES = 300

settings.register_profile(
    "deep",
    max_examples=DEEP_MAX_EXAMPLES,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
```

- [ ] **Step 4: Load the profile from `tests/conftest.py`**

At the top of `tests/conftest.py`, after the imports, add:

```python
# Import registers the profile; loading makes it the default for every test.
import tests.hypothesis_profile  # noqa: F401  (registration side effect)
from hypothesis import settings

settings.load_profile("deep")
```

- [ ] **Step 5: Remove the inline `@settings` from the three files**

In each of `tests/contract/test_contract_properties.py`, `tests/detector/test_property.py`, and `tests/lifecycle/test_lifecycle.py`, delete every `@settings(max_examples=…, deadline=None)` decorator line and remove the now-unused `settings` name from the `from hypothesis import …` import if it becomes unused. Keep every `@given` decorator and test body unchanged.

- [ ] **Step 6: Run the migration tests and the three migrated files**

Run: `uv run pytest tests/regression/test_hypothesis_profile.py tests/contract/test_contract_properties.py tests/detector/test_property.py tests/lifecycle/test_lifecycle.py -q -p no:randomly -p no:cacheprovider -o addopts=""`
Expected: PASS, all tests, in a few seconds.

- [ ] **Step 7: Commit**

```bash
git add tests/hypothesis_profile.py tests/conftest.py tests/regression/test_hypothesis_profile.py tests/contract/test_contract_properties.py tests/detector/test_property.py tests/lifecycle/test_lifecycle.py
git commit -m "test: one deep Hypothesis profile replaces per-test settings"
```

---

### Task 2: Contract-serialization round-trip property

**Files:**
- Create: `tests/contract/test_serialization_property.py`
- Test: same file

**Interfaces:**
- Consumes: `waxprep.contracts.validation.dump_contract(target, value, *, limits=None) -> str` and `validate_contract(target, data, *, limits=None) -> Any`; `waxprep.contracts.models.result.OperationSuccess`.
- Produces: nothing other tasks use.

- [ ] **Step 1: Write the failing property test**

```python
# tests/contract/test_serialization_property.py
import pytest
from hypothesis import given
from hypothesis import strategies as st

from waxprep.contracts.models.result import OperationSuccess
from waxprep.contracts.validation import dump_contract, validate_contract

pytestmark = pytest.mark.contract

TEXTS = st.text(max_size=200)

@given(detail=TEXTS)
def test_success_roundtrip_is_identity_for_valid_values(detail: str) -> None:
    value = OperationSuccess(detail=detail)
    restored = validate_contract(OperationSuccess, dump_contract(OperationSuccess, value))
    assert restored == value

@given(detail=st.just("x" * 10_000))
def test_oversized_payload_is_rejected(detail: str) -> None:
    value = OperationSuccess(detail=detail)
    with pytest.raises(Exception):
        dump_contract(OperationSuccess, value)
```

- [ ] **Step 2: Run it to verify it fails**

Run: `uv run pytest tests/contract/test_serialization_property.py -q -p no:randomly -p no:cacheprovider -o addopts=""`
Expected: read `src/waxprep/contracts/models/result.py` first; if `OperationSuccess`'s required fields differ from `detail`, use the real fields. The round-trip assertion is the deliverable.

- [ ] **Step 3: Adjust the strategy to the real model**

Read `src/waxprep/contracts/models/result.py`. Use the actual required fields of `OperationSuccess` in the strategy. Do not invent fields. Use the specific exception type (`ContractSerializationError`) from `waxprep.contracts.errors` for the oversized case.

- [ ] **Step 4: Run to verify it passes**

Run: `uv run pytest tests/contract/test_serialization_property.py -q -p no:randomly -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tests/contract/test_serialization_property.py
git commit -m "test(contract): serialization round-trip property"
```

---

### Task 3: Registry register/lookup property (order-independent)

**Files:**
- Create: `tests/unit/test_registry_property.py`
- Test: same file

**Interfaces:**
- Consumes: `waxprep.registries.base.DuplicateRegistrationError`; `waxprep.registries.channel.ChannelRegistry` with `register(name, item)`, `get(name)`, `list_all()`, `is_registered(name)`.
- Produces: nothing other tasks use.

- [ ] **Step 1: Write the failing property tests**

```python
# tests/unit/test_registry_property.py
import pytest
from hypothesis import given
from hypothesis import strategies as st

from waxprep.registries.base import DuplicateRegistrationError
from waxprep.registries.channel import ChannelRegistry

pytestmark = pytest.mark.unit

class _Adapter:
    def __init__(self, name: str) -> None:
        self.name = name
    async def handle_message(self, message):  # pragma: no cover - protocol shape only
        return {}

NAMES = st.from_regex(r"[a-z][a-z0-9_]{0,15}", fullmatch=True)

@given(names=st.lists(NAMES, unique=True, max_size=20))
def test_register_then_get_returns_the_same_item(names: list[str]) -> None:
    registry = ChannelRegistry()
    items = {name: _Adapter(name) for name in names}
    for name in names:
        registry.register(name, items[name])
    for name in names:
        assert registry.get(name) is items[name]

@given(order=st.permutations(list(range(6))))
def test_registration_order_does_not_change_lookup(order) -> None:
    base = [f"n{i}" for i in range(6)]
    registry = ChannelRegistry()
    for index in order:
        registry.register(base[index], _Adapter(base[index]))
    for name in base:
        assert registry.is_registered(name)
    assert sorted(registry.list_all()) == sorted(base)

@given(name=NAMES)
def test_duplicate_registration_is_rejected_without_mutating_state(name: str) -> None:
    registry = ChannelRegistry()
    first = _Adapter(name)
    registry.register(name, first)
    with pytest.raises(DuplicateRegistrationError):
        registry.register(name, _Adapter(name))
    assert registry.get(name) is first
```

- [ ] **Step 2: Run to verify it fails or confirms**

Run: `uv run pytest tests/unit/test_registry_property.py -q -p no:randomly -p no:cacheprovider -o addopts=""`
Expected: PASS (the registry already behaves this way) — if a test fails, that is a real defect to report, not something to weaken.

- [ ] **Step 3: Confirm no test was weakened**

Re-read each assertion: they assert identity (`is`), order-independence, and duplicate-rejection-without-mutation. If any fails, stop and report it as a finding.

- [ ] **Step 4: Commit**

```bash
git add tests/unit/test_registry_property.py
git commit -m "test(registries): register/lookup invariants are order-independent"
```

---

### Task 4: Retry-attempt-bound property

**Files:**
- Create: `tests/unit/test_retry_property.py`
- Test: same file

**Interfaces:**
- Consumes: `waxprep.errors.retry.run_with_retry(operation, *, policy=None, sleep=None, clock=None, rng=None)` (async), `RetryPolicy(max_attempts, base_delay, max_delay, total_budget, jitter)`; a RETRYABLE error from `waxprep.errors.taxonomy` (confirm which — `DependencyTimeoutError` is the expected one).
- Produces: nothing other tasks use.

- [ ] **Step 1: Write the failing property test**

```python
# tests/unit/test_retry_property.py
import pytest
from hypothesis import given
from hypothesis import strategies as st

from waxprep.errors.retry import RetryPolicy, run_with_retry
from waxprep.errors.taxonomy import DependencyTimeoutError

pytestmark = pytest.mark.unit

async def _no_sleep(_delay: float) -> None:
    return None

@pytest.mark.asyncio
@given(max_attempts=st.integers(min_value=1, max_value=6))
async def test_retry_never_exceeds_the_attempt_limit(max_attempts: int) -> None:
    calls = 0
    async def always_fails() -> None:
        nonlocal calls
        calls += 1
        raise DependencyTimeoutError("transient")
    policy = RetryPolicy(max_attempts=max_attempts, base_delay=0.0, total_budget=10.0)
    with pytest.raises(DependencyTimeoutError):
        await run_with_retry(always_fails, policy=policy, sleep=_no_sleep)
    assert calls == max_attempts
```

- [ ] **Step 2: Run to verify it fails**

Run: `uv run pytest tests/unit/test_retry_property.py -q -p no:randomly -p no:cacheprovider -o addopts=""`
Expected: FAIL if the error type is not retryable or the attempt semantics differ — then read `src/waxprep/errors/retry.py` and `taxonomy.py` and correct the test to the real contract (the invariant "calls == max_attempts" is the deliverable).

- [ ] **Step 3: Fix the test to the real RETRYABLE error and attempt semantics**

Do not change production code. If the real behaviour contradicts "calls == max_attempts", record it as a finding and mark the test with the true contract.

- [ ] **Step 4: Run to verify it passes**

Run: `uv run pytest tests/unit/test_retry_property.py -q -p no:randomly -p no:cacheprovider -o addopts=""`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add tests/unit/test_retry_property.py
git commit -m "test(errors): bounded retry never exceeds its attempt limit"
```

---

### Task 5: Schedule occurrence-identity property

**Files:**
- Create: `tests/scheduling/test_occurrence_identity_property.py`
- Test: same file

**Interfaces:**
- Consumes: `waxprep.scheduling.models.derive_occurrence_id(schedule_name: str, scheduled_for: datetime) -> UUID`.
- Produces: nothing other tasks use.

- [ ] **Step 1: Write the failing property test**

```python
# tests/scheduling/test_occurrence_identity_property.py
from datetime import UTC, datetime, timedelta, timezone

from hypothesis import given
from hypothesis import strategies as st

from waxprep.scheduling.models import derive_occurrence_id

NAMES = st.from_regex(r"[a-z][a-z0-9_-]{0,20}", fullmatch=True)

@given(name=NAMES, seconds=st.integers(min_value=0, max_value=2_000_000_000))
def test_same_instant_same_identity(name: str, seconds: int) -> None:
    instant = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds)
    assert derive_occurrence_id(name, instant) == derive_occurrence_id(name, instant)

@given(name=NAMES, seconds=st.integers(min_value=0, max_value=2_000_000_000))
def test_equivalent_timezone_forms_share_identity(name: str, seconds: int) -> None:
    utc = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=seconds)
    shifted = utc.astimezone(timezone(timedelta(hours=5)))
    assert derive_occurrence_id(name, utc) == derive_occurrence_id(name, shifted)

@given(name=NAMES, a=st.integers(0, 1_000_000), delta=st.integers(1, 86_400))
def test_different_instants_differ(name: str, a: int, delta: int) -> None:
    first = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=a)
    second = first + timedelta(seconds=delta)
    assert derive_occurrence_id(name, first) != derive_occurrence_id(name, second)
```

- [ ] **Step 2: Run to verify it fails or confirms**

Run: `uv run pytest tests/scheduling/test_occurrence_identity_property.py -q -p no:randomly -p no:cacheprovider -o addopts=""`
Expected: PASS if `derive_occurrence_id` normalises to UTC (it does — it calls `.astimezone(UTC)`); if the tz test fails, that is a real finding.

- [ ] **Step 3: Confirm the marker matches the directory**

Check `tests/README.md`; if `scheduling` is not a marked directory, use the marker that directory uses (or omit `pytestmark`) so `strict_markers` passes.

- [ ] **Step 4: Commit**

```bash
git add tests/scheduling/test_occurrence_identity_property.py
git commit -m "test(scheduling): occurrence identity is stable and instant-derived"
```

---

### Task 6: Reproducibility wiring + docs

**Files:**
- Modify: `.gitignore` (add `.hypothesis/` and `repro/`)
- Modify: `tests/README.md` (document the deep profile and replay)

**Interfaces:**
- Consumes: the profile from Task 1.

- [ ] **Step 1: Add Hypothesis artifacts to `.gitignore`**

Append:

```
# Hypothesis example database and minimised repro files
.hypothesis/
repro/
```

- [ ] **Step 2: Document the profile in `tests/README.md`**

Add a short subsection: the suite uses one `deep` Hypothesis profile (`max_examples=300`, `deadline=None`); failing examples are stored in `.hypothesis/examples` and replay automatically; a minimised case may be saved under `repro/` (git-ignored).

- [ ] **Step 3: Run the full blocking gate**

Run: `uv run pytest && uv run ruff check src/ tests/ && uv run ruff format --check src/ tests/ && uv run mypy src/`
Expected: PASS; coverage prints 100.00% line and branch.

- [ ] **Step 4: Commit**

```bash
git add .gitignore tests/README.md
git commit -m "docs(tests): document the deep Hypothesis profile and replay"
```

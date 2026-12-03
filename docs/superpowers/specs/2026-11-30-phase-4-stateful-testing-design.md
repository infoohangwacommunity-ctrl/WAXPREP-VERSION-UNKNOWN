# Phase 4 — Stateful Testing (design)

**Date:** 2026-11-30
**Status:** Historical design — the three state machines are implemented in the current test suite.
**Scope:** Phase 4 stateful testing and the targeted Phase 3 follow-up fixes reviewed by the team. This design records intent; [`tests/README.md`](../../../tests/README.md) and the current tests describe implemented behavior.
**Delivery:** one PR, but **three independent state machines** (a condition the
team review insists on: never one giant machine).

## Intent

Phase 3 asked "does a property hold across many inputs". Phase 4 asks "does the
system stay correct across generated **sequences** of operations". Each machine
must have an **independent reference model** derived from the documented
contract — never the implementation's own state machine (`ALLOWED_TRANSITIONS`,
`LifecycleStateMachine`) as the oracle, which would be circular.

## Also in this PR — the team review's Phase 3 gaps

The review found three concrete Phase 3 weaknesses; the reviewer asked they be
fixed, not carried forward. They are small and are fixed first here:

1. **Serialization test too broad** — assert the exact `pydantic.ValidationError`
   for the model boundary, and separately prove `dump_contract` raises
   `ContractSerializationError` for an oversize payload (not just that model
   construction rejects it).
2. **Redundant identity test** — drop "same input twice ⇒ same output" (a
   determinism tautology); keep the tz-equivalence / different-instant /
   different-name cases that carry real meaning.
3. **Invalid-domain gaps** — add contract-backed invalid cases: malformed
   registry adapter (missing `name`/`handle_message`), invalid `RetryPolicy`
   construction (attempts < 1, negative delay, budget ≤ 0, jitter out of range),
   and invalid schedule inputs (bad task name pattern).

## Machines

### Machine 1 — ApplicationLifecycle (built first)

**Model (independent, from `docs/LIFECYCLE_OPERATIONS.md` + the documented
transition contract, not from `states.py`):**

- States: `NEW`, `STARTING`, `READY`, `DRAINING`, `STOPPING`, `STOPPED`, `FAILED`.
- Rules the model encodes:
  - registration is legal only in `NEW`;
  - `start()` is legal only from `{NEW, STOPPED, FAILED}` and reaches `READY` on
    success or `FAILED` after rollback;
  - `start()` with a failing mandatory component ⇒ `FAILED` and **not ready**;
  - `shutdown()` from `READY` ⇒ `STOPPED` (or `FAILED` if cleanup leaked/cancelled);
    from `NEW` it follows the documented path; a second `shutdown()` after
    completion is idempotent (returns the same report);
  - registered components are released in **reverse** acquisition order, each at
    most once;
  - a rejected duplicate `register` leaves the existing component intact.

**Operations generated:** `register_component(mandatory, fails)` (with
dependency-order), `start`, `shutdown`, `shutdown_again`. Component factories
record acquire/release events so order and double-release are observable.

**Invariants after every step:** real `state` equals the model's predicted
state; `is_ready` is true only in `READY`; every acquired component was released
exactly once in reverse order if the run reached a terminal state; no background
tasks leaked.

### Machine 2 — JobRegistry (registry state) + execution

**Discipline the review requires:** registry correctness and *runtime execution*
are reported separately. The machine tests, at minimum, registry state and —
where the real API allows without a broker — `execute()` with valid/invalid
envelopes.

**Model:** a `dict[str, handler]` mirror.

- register(valid) ⇒ resolve returns the same handler; `task_names` includes it;
- duplicate register ⇒ `JobRegistrationError`, mirror unchanged;
- resolve(unknown) ⇒ `JobRegistrationError`, never invents a handler;
- registered handlers survive unrelated registrations unchanged.

**Operations:** `register(handler with unique/duplicate task name)`,
`resolve(name)`, `execute(valid envelope)` / `execute(malformed envelope)`.
Task names are generated, not a fixed catalogue (open-world: no hardcoded
business jobs).

### Machine 3 — ScheduleManager + scheduler runtime (clock-controlled)

**Harness:** `InMemoryScheduleStore.started_for_testing()` + `FrozenClock` +
`RecordingBackgroundRuntime` (the real `BackgroundRuntime` protocol double the
existing runtime tests already use). **No real sleeps.**

**Model:** tracks `{name → (state: active|paused|deleted, start_at,
interval_seconds)}` plus a set of dispatched `(name, scheduled_for_iso)`.

**Operations:** `create(spec)`, `pause(name)`, `resume(name)`, `delete(name)`,
`advance_clock(seconds)`, `tick()`.

**Invariants (encoding the real *at-least-once* contract, not exactly-once):**

- a schedule not yet due is never dispatched (no early fire);
- a **paused** schedule is not dispatched while paused;
- a deleted schedule does not reappear;
- the same occurrence is not dispatched twice **by one live runtime** without an
  intervening claim expiry (a repeated submission after a simulated
  dispatch-then-crash is **allowed** and asserted as such — at-least-once);
- `next_due_at` only advances; it never moves backwards.

## Non-goals / anti-goals

- Not one combined machine; no cross-component sequences in this PR (later, only
  where a contract defines them).
- No real time, no broker, no network. No new dependency.
- Not a catalogue of future component/task/schedule types — names are generated.
- 100% line + 100% branch must stay.

## Budgets

Rule-based machines are slower than value properties. Each `RuleBasedStateMachine`
runs under an explicit profile budget (`stateful_step_count` and
`max_examples` in the tens), documented at the class with the reason. Measured
suite time is reported; the deep profile's 300 examples is for value properties,
not stepped state machines.

## What is left to the builder

- Exact rule preconditions per machine after reading each API (task names,
  component factory signatures).
- Whether `execute()` on Machine 2 needs a payload contract double.

## Acceptance

- Three separate state-machine test modules, each with an independent model.
- Invalid-domain fixes from Part 2 included with contract-backed assertions.
- Failing sequences reproducible via the Hypothesis database.
- Full gate at 100% line + 100% branch; suite time measured and reported.
- PR body states what was explored, what was not, and what the tests cannot
  establish (per the review's final requirement).

# Phase 3 — Property-Based Testing Expansion (design)

**Date:** 2026-11-30
**Status:** Historical design — Phase 3 was implemented and merged in PR #22.
**Scope:** Phase 3 property-based testing expansion. This design records the approved implementation intent; the test suite and current CI policy describe what is actually enforced. Narrow by intent: improve the
Hypothesis foundation that already exists; add no new framework.

## Intent and why

The repository already has 15 `@given` tests across three files, each with an
inline `@settings(max_examples=…, deadline=None)` and no shared policy. Phase 3
turns that into a governed foundation and adds properties to four
architectural mechanisms that currently have no property coverage.

The goal is *evidence*, not test count: properties must be derived from the
contract, not restated from the implementation (§7.1 "avoid meaningless
properties that simply restate the implementation").

## Measurements that shape the design

- Full suite today: **13.2 s** (1736 passed).
- The three existing property files: **≈1.25 s** (`max_examples` 20–40).
- Raising those same tests to **300 examples**: **≈3.0 s** total.
- A single pure property at **1000 examples ≈ 0.2 s**.

Conclusion: a deep profile is affordable on every commit *for pure properties*;
it is not affordable to apply blindly to tests that spin up the app, run a
subprocess, or sleep. The design therefore separates **profile strength** from
**execution lane**, so "deep on every commit" never means "make every pull
request wait".

## Decision (revised by the maintainer)

**One profile, deep, used everywhere — not a fast/deep pair.** The maintainer
rejected the two-profile split: a single consistent deep profile is simpler and
gives stronger evidence per commit. Execution policy (below) prevents that from
making CI slow.

## Approaches considered

1. **Two profiles (fast + deep)** — the original proposal. Rejected: two
   settings regimes to keep in sync, and the fast profile can mask a property
   that only fails at higher example counts.
2. **One deep profile in `conftest.py`, applied by default; heavy tests keep a
   smaller local override.** *Chosen.* One policy, strong by default, with an
   explicit, visible escape for genuinely slow tests.

## Design

### 1. Single Hypothesis profile (`tests/conftest.py`)

Register one profile named `deep` and load it by default:

- `max_examples` = 300 (measured: ≈3 s across the existing suite),
- `deadline = None` (already used; real-time deadlines are flaky on shared CI
  runners),
- shrinking enabled (default), `derandomize = False` (random but recorded).

Existing tests lose their inline `@settings(...)` and inherit the profile. **No
test loses strength:** the profile's 300 examples is ≥ every current value
(20–40). Every existing `@settings` argument is either matched or raised; a
migration test asserts this.

Genuinely slow tests (app/subprocess/sleep-based) may keep an explicit smaller
`@settings(max_examples=…)` with a comment stating why — the only allowed
weakening, visible at the call site.

### 2. Seeds and reproducibility

- The profile records a **database** (`.hypothesis/examples`) so failing
  examples replay automatically.
- On failure, CI prints the counterexample and the minimised example is saved
  to a `repro/` artifact (git-ignored).
- No commit-derived seed: with `derandomize=False` Hypothesis records the actual
  seed in its failure output, which is sufficient to replay (`@seed(...)`). This
  is documented, not invented.

### 3. The four property targets (each defined independently)

| Target | Property (contract-derived, not implementation-restating) |
|---|---|
| Contract serialization (`dump_contract`→`validate_contract`) | round-trip is identity for any valid value |
| Registry (`registries/*`) | lookup returns exactly what was registered under that key; order-independent |
| Retry boundary (`errors/retry.py`) | a bounded retry never exceeds its configured attempt limit |
| Schedule occurrence identity (`scheduling/`) | same `(schedule, due instant)` → same identity; different instants → different identities |

Each ships with an invalid-domain strategy (boundaries, empty, malformed) per
§7.1, and at least one negative case per target.

### 4. Non-goals

- No new dependency (Hypothesis ≥6.0.0 already declared).
- No dashboard, engine registry, stateful testing (Phase 4), or changed-code
  analysis (Phase 5).
- No change to the 100% line+branch gate.

## What is left to the builder

- Exact strategy construction per target after reading each API.
- Whether the retry target belongs in `tests/unit/` or `tests/contract/`.
- The precise artifact path for `repro/` (must be git-ignored).

## Acceptance

- All 15 existing property tests pass under the deep profile; a test asserts the
  profile's `max_examples` ≥ each migrated test's previous value.
- The four new targets each have a property + a negative case, reproducible via
  the database.
- Full suite stays well under a few minutes; measured and reported.
- 100% line + 100% branch maintained.

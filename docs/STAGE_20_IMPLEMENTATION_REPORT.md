# Stage 20 Implementation Report — Scheduling Infrastructure

**Status:** Historical — implementation evidence. Not current design authority;
the current scheduling contract is [`docs/SCHEDULING.md`](SCHEDULING.md).
**Base:** `e431a2a` (main).
**Scope:** time-zone-aware schedule definitions, recurrence with DST correctness,
durable schedule state, atomic claim and dedup, an explicit distributed handoff
into Stage 19, an independent scheduler entrypoint, and integration with Stages
15–19.
**Not implemented:** product schedules, an executor, a queue, a retry engine, a
workflow engine, a dashboard or HTTP API, and no second lifecycle or DI system.

---

## 1. Implemented

- **Time model.** Instants are validated as timezone-aware and normalised to UTC;
  calendar rules carry an IANA zone identity. `zone_for()` rejects unknown zones,
  so a typo fails at construction instead of silently becoming UTC.
- **Recurrence.** `ONE_TIME`, `INTERVAL` (arithmetic from an anchor, so no drift)
  and `CRON` (five-field, evaluated in the schedule's zone). Dispatch is on
  `kind`, so a new kind is a new branch there, not an edit to the runtime.
- **DST correctness.** Spring-forward wall times that do not exist are skipped,
  not shifted; fall-back wall times that occur twice produce both instants and
  therefore both fire. Both cases asserted against worked UTC values for
  `America/New_York` (`30 2 * * *` on 2026-03-08 → 2026-03-09 06:30Z;
  `30 1 * * *` on 2026-11-01 → 05:30Z **and** 06:30Z).
- **Models and identity.** Strict, frozen `ScheduleDefinition`,
  `SchedulePolicy`, `ScheduleRecord`, `ScheduleOccurrence`; derived
  `derive_schedule_id` / `derive_occurrence_id` so a redelivered firing is
  recognisable; `evolve()` for validated state transitions.
- **Store seam.** `ScheduleStore` exposes only what the handoff needs —
  `claim_occurrence` (atomic, first-writer-wins) and `finalise_occurrence` — plus
  schedule CRUD. `InMemoryScheduleStore` is the development adapter.
- **Handoff state machine.** `dispatch.py` documents and enforces
  `CLAIMED → DISPATCHED`, `→ FAILED` (reclaimable), `→ SKIPPED:{expired,overlap}`
  (terminal). Only `CLAIMED` may submit; `DISPATCHED` never re-submits.
- **Runtime.** `SchedulingRuntime.tick(now=...)` takes the instant explicitly, so
  due detection, policy application, claim, dispatch and cursor advance are
  testable without a running process.
- **Open-world contribution.** `ScheduleContributor` + `ScheduleBuilder` +
  `CompositionRoot(schedule_contributors=...)`; no hardcoded schedule catalogue.
  `ScheduleManager` materialises contributed specs idempotently and supports
  pause/resume/replace/delete.
- **Composition.** `SchedulerDependencies` and `build_scheduler()` assemble the
  third process from the same root, without FastAPI, middleware or the job
  registry. Storage selection fails closed: no factory outside development/test
  raises `UnsafeSchedulingConfigurationError`.
- **Entrypoint.** `waxprep-scheduler` / `python -m waxprep.scheduler`, ordered
  configuration → composition → store → materials → background → loop, with the
  loop under the Stage 16 supervisor and reverse-order shutdown.

  > **Correction (2026-11-29).** An earlier revision of this report stated the
  > order as `composition → materials → store → background → loop`. That was the
  > order at the time of writing and it was wrong: materialising schedules (and
  > reconciling them against the store) must happen *after* the store is started,
  > otherwise reconciliation runs against an unopened store. The store-before-
  > materials ordering was fixed in the Stage 20 review pass. The authoritative
  > sequence is the one stated above and in `src/waxprep/scheduler.py`'s module
  > docstring: composition → store → materials → background → loop.
- **Integrations.** Stage 17 envelopes for dispatch, Stage 19 `submit` as the
  only execution path, Stage 15 typed errors (WAX-8001…8009), Stage 16 lifecycle
  and supervision, Stage 18 composition.
- **Boundaries.** Import-linter contracts 10 and 11 plus AST boundary tests:
  `scheduling/` cannot import composition, `main`, `config`, adapters, registries,
  middleware or Taskiq; `scheduler.py` cannot import `main`.

## 2. Defects found and fixed during implementation

These were caught by tests, not by inspection, and are recorded because each one
was a real behavioural bug rather than a tidiness issue.

| Symptom | Root cause | Fix |
|---|---|---|
| No occurrence ever became due | The initial cursor used the strict `next_occurrence`, so an occurrence exactly at `start_at` was skipped | Added inclusive `first_occurrence` for creation; kept the strict form for cursor advance |
| A one-time instant created in the past stayed `ACTIVE` forever | `ACTIVE` with a null cursor was indistinguishable from "not yet due" | Such a schedule is created `COMPLETED`; a null cursor is authoritative in the runtime |
| Lease expiry depended on ambient time | The in-memory store consulted its own clock, so claim behaviour differed between a frozen test clock and production | Lease liveness is judged from the `claimed_at` stamped on the claim; the store has no clock |
| A consumed instant could be re-derived | `next_due_at or first_occurrence(...)` resurrected a fire after the cursor was cleared | A null cursor means "nothing pending"; no fallback |
| Coverage of dead branches | `_advance` carried an `end_at` check that `next_occurrence` already performs | Removed; completion has one source of truth |
| `waxprep-scheduler --help` booted a daemon; `--poll-seconds` was ignored | `run()` never parsed `sys.argv` | `argparse` with a validated positive `--poll-seconds`; `--help` prints usage and exits 0 |

## 3. Files

Added:
```
src/waxprep/scheduling/__init__.py
src/waxprep/scheduling/clock.py
src/waxprep/scheduling/dispatch.py
src/waxprep/scheduling/errors.py
src/waxprep/scheduling/memory.py
src/waxprep/scheduling/models.py
src/waxprep/scheduling/recurrence.py
src/waxprep/scheduling/registry.py
src/waxprep/scheduling/runtime.py
src/waxprep/scheduling/store.py
src/waxprep/scheduler.py
tests/scheduling/test_recurrence.py
tests/scheduling/test_models_and_store.py
tests/scheduling/test_runtime.py
tests/scheduling/test_manager_and_integration.py
tests/scheduling/test_edge_cases.py
docs/SCHEDULING.md
docs/STAGE_20_IMPLEMENTATION_REPORT.md
```

Modified: `composition/{__init__,bundles,root}.py` (`SchedulerDependencies`,
`build_scheduler`, `schedule_specs`, `_select_schedule_store`), `.importlinter`
(contracts 10–11), `pyproject.toml` (console script, description),
`tests/architecture/test_boundaries.py`, `README.md`,
`docs/ARCHITECTURE_BOUNDARIES.md`.

No new runtime dependency: `zoneinfo` and `asyncio` are stdlib, and `uv.lock` is
unchanged.

## 4. Verification

Real runs, not inspection:

```
ruff check src/ tests/                        All checks passed
ruff format --check src/ tests/                clean
mypy src/                                     Success: 101 source files
import-linter lint                            10 contracts kept, 0 broken (at the Stage 20 implementation commit; the current configuration has 11 active contracts, IDs 1 and 3–12)
contracts check / enforce                     schemas in sync; compatibility passed
semgrep --config .semgrep src/                13 rules, 0 findings
supply-chain check                            PASSED, 0 vulnerabilities
ci audit                                      Workflow audit PASSED
uv lock --check                               Resolved 114 packages
pytest                                        1628 passed, 1 skipped, 9 xfailed
coverage                                      100.00% (fail_under = 100)
```

`tests/scheduling/` — 217 tests:

- recurrence and DST (worked expected values), cron parsing and bounds, interval
  arithmetic, `first_occurrence` inclusivity, end-bounded termination;
- model validation (naive instants, kind/parameter mismatch, non-JSON payloads,
  unknown fields), identity stability and normalisation;
- store contract: first-writer-wins, 20 concurrent claims → exactly one winner,
  expired-lease reclaim, `FAILED` reclaim, `DISPATCHED` never reclaimable,
  retention pruning;
- dispatch through a real recording `BackgroundRuntime`, envelope identity;
- policies: overlap `SKIP`/`ALLOW`, misfire `SKIP`/bounded `CATCH_UP` (5 of 10000
  missed), expiration;
- manager: create/conflict/materialise idempotency/pause/resume/replace/delete,
  pause does not resurrect, no catch-up storm after a long pause;
- two schedulers racing the same instant → exactly one submission;
- composition: contributor collection, bundle wiring, fail-closed store
  selection, explicit store accepted in production;
- entrypoint: start/stop, failing-tick survival, cancellation propagation,
  signal handler registration tolerant of unsupported platforms, no FastAPI
  import, `runpy` main guard;
- adversarial: malformed persisted records, naive persisted instants, unknown
  fields, redelivery dedup;
- review corrections: an open recurrence-strategy registry (a brand-new
  `"fortnightly"` kind validates end-to-end without touching the model or
  runtime), deleted-schedule tombstones (a contribution cannot resurrect an
  operator deletion; an explicit create can), and a clock-skew budget that
  prevents a forward-skewed rival from reclaiming a live lease.

## 5. Deliberate limitations

- `InMemoryScheduleStore` is development/test only; a durable adapter must
  provide atomic claim (unique constraint or transaction) and is supplied through
  `schedule_store_factory`.
- No distributed locking is implemented beyond the store seam: correctness across
  processes is the store's atomic claim, which the protocol makes explicit rather
  than approximate.
- The poll loop is interval-based; there is no leader election or in-process cron
  wake-up optimisation. That belongs to a later stage if measured as a need.

## 6. Reviewer findings addressed

| Finding | Resolution |
|---|---|
| 1. Startup order | Store starts before materialisation; the in-memory store refuses every operation until `start()`, so the regression fails a test rather than passing silently. |
| 2. Scheduled payload contract | The envelope payload is the `ScheduledInvocation` wrapper carrying `target.payload` verbatim as immutable `FrozenJSON`. A scheduled task handler registers for that wrapper and explicitly validates/interprets its inner opaque payload; the generic registry does not unwrap arbitrary task-specific payload types. The scheduler never interprets it. |
| 3. Factory bypasses durability | Durability is enforced on the *selected store*, not on how it was chosen: any store declaring `durable = False` is rejected in a durable environment, including one returned by a factory. |
| 4. Multi-scheduler guarantees | Fencing tokens reject stale finalises; progress updates use compare-and-swap on `revision`; lease liveness reads only supplied timestamps, and a `clock_skew_seconds` budget absorbs forward skew so a rival cannot reclaim a live lease. At-least-once (not exactly-once) is stated explicitly. |
| 5. Deleted schedules return | `delete_schedule` records a tombstone; reconciliation reads `is_deleted` and distinguishes "never materialised" from "intentionally removed". Only an explicit `create` clears it. Drift is reconciled through compare-and-swap so a race never clobbers newer state. |
| 6. Closed recurrence set | `RecurrenceStrategy` protocol plus `RecurrenceRegistry`, dispatched by registered `kind`; `ScheduleDefinition.kind` is an open string. A custom kind works without editing the model or runtime. |
| 7. Cron edge cases | Whole-minute occurrences only (a non-zero second is not an occurrence), and day-of-month/day-of-week wildcard status is taken from the written expression, so `1-31` stays a restriction. Both have dedicated regression tests. |

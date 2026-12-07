# Scheduling Infrastructure (Stage 20)

**Status:** Active — authoritative guidance.

**Owner:** deciding *when* work becomes due — schedule definitions, recurrence
calculation (including DST), occurrence identity, durable schedule state, atomic
claim and the distributed handoff into execution.
**Does not cover:** executing work, product schedules, retries, a queue, a
workflow engine, a dashboard/HTTP API, or a second lifecycle/DI system.

---

## 1. Boundary

| Responsibility | Owner |
|---|---|
| Application lifecycle, task supervision | Stage 16 |
| Dependency construction | Stage 18 |
| Communication envelopes | Stage 17 |
| Job submission and execution | Stage 19 |
| Error taxonomy | Stage 15 |
| Logging/telemetry | Stages 13–14 |
| Schedule definitions and recurrence | Stage 20 `scheduling` |
| Occurrence identity and dedup | Stage 20 `scheduling` |
| Durable schedule state, atomic claim | Stage 20 `ScheduleStore` |
| Handoff state machine, submission | Stage 20 `dispatch` |
| Scheduler process lifecycle | Stage 20 `waxprep.scheduler` |

`waxprep.scheduling` is an inner package: it imports `contracts`, `errors` and
the `BackgroundRuntime` **protocol** only. It never imports composition,
`config`, `main.py`, `scheduler.py`, concrete adapters, registries or Taskiq.
Two import-linter contracts (10 and 11) and the AST boundary tests enforce this.

The scheduler is a **third process**, not a mode of the app or worker. It shares
the composition root and the lifecycle; it does not create its own.

## 2. Time model

Two different things are stored, and mixing them is the classic scheduling bug:

* **Instants** — when something actually happened or will happen — are always
  stored in **UTC**. Every model validates that instants are timezone-aware and
  normalises them on the way in.
* **Calendar rules** — "08:00 every day" — are expressed in a **named IANA
  zone** (`Africa/Lagos`, `America/New_York`). A fixed UTC offset is wrong: it
  would drift by an hour across a DST transition.

Recurrence converts a local wall-clock rule to UTC instants:

```python
ScheduleDefinition(
    kind=ScheduleKind.CRON,
    timezone="Africa/Lagos",  # UTC+1, no DST
    cron_expression="0 8 * * *",
    start_at=datetime(2026, 1, 1, tzinfo=UTC),
)
# next_occurrence(...) from 2026-01-01T00:00Z -> 2026-01-01T07:00Z (08:00 local)
```

`zone_for()` rejects unknown zones, so a typo fails at construction rather than
silently falling back to UTC.

## 3. Recurrence and DST correctness

Three kinds ship built in, and the set is **open**: calculation is dispatched
through a registered strategy, so the runtime contains no per-kind branching.

| Kind | Semantics |
|---|---|
| `ONE_TIME` | Fires at `start_at` exactly once, then completes. |
| `INTERVAL` | Arithmetic grid from `start_at`; never accumulated (no drift). |
| `CRON` | Five-field cron **evaluated in the schedule's zone**. |

A new recurrence kind is added by implementing `RecurrenceStrategy` and
registering it — no change to `ScheduleKind`, the models or the runtime:

```python
class FortnightlyStrategy:
    kind = "fortnightly"

    def validate(self, definition): ...
    def next_after(self, definition, after): ...
    def first_at_or_after(self, definition, at): ...


default_registry().register(FortnightlyStrategy())
```

`ScheduleDefinition.kind` accepts any registered kind string, so a definition
using `kind="fortnightly"` validates through that strategy rather than a built-in
branch. Policy enums are the same shape: `OverlapPolicy` and `MisfirePolicy` are
data the runtime reads, not a switch statement.

The DST cases that matter, both tested against `America/New_York` with worked
expected UTC values (see `tests/scheduling/test_recurrence.py`):

* **Spring forward.** `30 2 * * *` on 2026-03-08 has no 02:30 — that wall time
  does not exist. The occurrence is **skipped**, not moved, so the next firing
  is 2026-03-09 02:30 EDT (06:30 UTC).
* **Fall back.** `30 1 * * *` on 2026-11-01 happens twice. Both instants are
  produced — 05:30 UTC (EDT) and 06:30 UTC (EST) — and they yield **different
  occurrence identities**, so both can run.

Cron day-of-month/day-of-week follows the standard rule: when both are
restricted they are OR-ed; when one is `*` only the other applies.

Two helpers with deliberately different bounds:

* `first_occurrence(definition, at)` — **inclusive** of `at`. Used when creating
  a schedule, so an occurrence exactly at `start_at`/now is not skipped.
* `next_occurrence(definition, after)` — **strictly after**. Used when advancing
  the cursor, so a consumed instant is never re-derived.

Both return `None` once `end_at` excludes the result — that is the single source
of truth for "recurrence has ended".

## 4. Models and identity

`ScheduleDefinition` holds the rule; `SchedulePolicy` the behaviour; `ScheduleRecord`
the durable state; `ScheduleOccurrence` one firing. All are strict (unknown
fields rejected), frozen, and validate instants.

Identity is derived, not assigned, so a redelivered message is recognisable:

* `derive_schedule_id(name)` — stable per schedule name.
* `derive_occurrence_id(name, scheduled_for)` — stable per (schedule, instant),
  normalising the instant to UTC first, so the same moment expressed in Lagos and
  in UTC is one occurrence.

State transitions go through `evolve(model, **changes)`, which dumps and
re-validates. `model_copy(update=...)` is forbidden by the Stage 08 contract
check because it bypasses validation; a transition must never be able to produce
a record that a fresh load would reject.

## 5. Policies

```python
SchedulePolicy(
    overlap=OverlapPolicy.SKIP,  # default
    misfire=MisfirePolicy.SKIP,  # default
    max_catch_up=1,
    expiration_seconds=None,
)
```

* `overlap` — `SKIP` suppresses a firing while a predecessor is still claimed by
  a **live** lease (the store's `has_unsettled_occurrence`, judged against the
  evaluating scheduler's clock). A claim whose lease already lapsed is presumed
  abandoned, so it no longer suppresses the firing — otherwise a crash
  mid-dispatch would be starved of its own recovery. `ALLOW` dispatches anyway.
* `misfire` — `SKIP` fires only the earliest missed occurrence. `CATCH_UP`
  recovers up to `max_catch_up` per tick, which is **bounded on purpose**: a
  schedule that was down for a week must not produce a storm.
* `expiration_seconds` — an occurrence later than this bound is recorded
  `SKIPPED:expired` instead of dispatched.

`CATCH_UP` requires `max_catch_up >= 1`; the model rejects the combination that
would silently mean "recover nothing".

## 6. The store seam and atomic claim

`ScheduleStore` is a small protocol, and its smallness is the point: the hard
part of scheduling is not reading a row, it is the distributed handoff. The
store exposes exactly the atomic primitives that handoff needs:

* `claim_occurrence(occurrence) -> bool` — atomically take ownership of
  (schedule, instant), or report that someone else owns it. A claim whose lease
  has expired is reclaimable; a `FAILED` occurrence is reclaimable immediately; a
  `DISPATCHED` one never is.
* `finalise_occurrence(occurrence)` — record the terminal outcome.

**Atomic claim gives mutual exclusion among live schedulers, not exactly-once
dispatch.** `claim` is first-writer-wins, so two running scheduler processes
cannot both hold the same occurrence at the same time: the second sees the
`DISPATCHED` mark or the live lease and backs off. Read-modify-write around a
`get` would not be safe, so the interface does not offer one.

This is a concurrency guarantee, not a delivery guarantee. A crash *after* the
background boundary accepts the dispatch but *before* `DISPATCHED` is recorded
leaves the occurrence reclaimable, so it is submitted again. Delivery is
therefore **at-least-once** — see §7. Do not describe duplicate dispatch as
"impossible"; describe it as "never concurrent, but possible across a crash".

An adapter that cannot make those two operations atomic (no unique constraint or
transaction) must not claim durable support.

### Lease liveness is a function of the data, not the wall clock

The store judges whether a lease is still live from the `claimed_at` stamped on
the claim, never from ambient time. That keeps claim atomicity a pure function of
the arguments, so the same contract holds under a frozen test clock and in
production, and a store needs no clock of its own.

### Clock skew is absorbed by the lease, not by trusting a second clock

A rival decides "expired" by comparing its own clock to `lease_expires_at`. If
that clock runs *ahead*, it can reclaim a claim that is still live. Rather than
introduce a shared time source, the claim widens the lease by
`clock_skew_seconds` — the maximum plausible disagreement. Any rival within that
budget sees the lease as live, so premature reclamation is impossible; legitimate
recovery is delayed by the same budget, which is the intended, explicit
trade-off. Deployments must still run synchronised clocks (NTP/PTP) and size the
lease comfortably above worst-case skew plus processing time.

`InMemoryScheduleStore` is the development/test adapter: one `asyncio.Lock`, a
bounded terminal-occurrence retention, an in-process tombstone set, and no
durability. Composition **refuses** it outside development/test (see §8).

## 7. The distributed handoff

`dispatch.py` documents the state machine explicitly:

```
                 ┌──────────── (lease expired / FAILED) ────────────┐
                 ▼                                                 │
  [new] ──claim──▶ CLAIMED ──submit ok──▶ DISPATCHED   (terminal)   │
                    │                                              │
                    ├──submit raises──▶ FAILED ─────────────────────┘
                    ├──expired───────▶ SKIPPED:expired  (terminal)
                    └──overlap───────▶ SKIPPED:overlap  (terminal)
```

Only a `CLAIMED` occurrence may submit. `DISPATCHED` and both `SKIPPED` outcomes
are terminal. `FAILED` and an expired lease return the occurrence to claimable,
which is exactly how an interrupted dispatcher is recovered — and why a crash
mid-dispatch does not lose the firing.

Submission goes through Stage 19 unchanged: `DueOccurrenceDispatcher` builds a
Stage 17 `MessageEnvelope` whose `message_type` is the target task name and whose
metadata carries `x-schedule` and `x-scheduled-for`, then calls
`BackgroundRuntime.submit`. Scheduling never executes the work.

The envelope payload is the Stage 20 `ScheduledInvocation` wrapper, carrying the target's declared `payload` verbatim as opaque, immutable `FrozenJSON`, together with schedule name, occurrence identity and scheduled time. A job registered for a scheduled target must declare `ScheduledInvocation` as its handler payload type and validate/interpret the inner `payload` at the application boundary; it cannot register an unrelated task-specific top-level payload type and expect the registry to unwrap the wrapper. The scheduler still knows nothing about the payload's meaning.

Both reclamation guards are explicit:

* **Fencing.** Every claim returns a fence that strictly increases. A late
  finalise presenting a stale fence is rejected, not applied, so a slow scheduler
  cannot overwrite the scheduler that recovered its expired lease.
* **Compare-and-swap.** The schedule cursor advances only against the revision it
  read. A stale writer cannot rewind or clobber a newer state (pause, resume,
  replace, delete, or another scheduler's advance).

This is **at-least-once**, never exactly-once: a crash after the background
system accepts a message but before `DISPATCHED` is written can produce a second
submission. The occurrence/message identity is stable across redelivery and can
serve as a deduplication key; identity alone does not make a handler idempotent.
Handlers whose external effects cannot safely repeat must implement and test
their own idempotency or deduplication policy. The scheduler does not provide
that handler-side guarantee.

## 8. Composition and startup

`CompositionRoot.build_scheduler()` returns `SchedulerDependencies`
(settings, store, manager, runtime, background, lifecycle, supervisor). It
rejects a bundle that would need FastAPI, so the scheduler cannot silently become
a second web app.

Storage selection is **fail-closed**:

```python
CompositionRoot(settings, schedule_store_factory=lambda: PostgresScheduleStore())
```

No factory + development/test ⇒ in-memory store. No factory + any durable
environment ⇒ `UnsafeSchedulingConfigurationError`. Scheduling that vanishes on
restart must never be a silent production outcome.

Schedules are contributed, never hardcoded:

```python
class ReminderSchedules:
    def register_schedules(self, builder: ScheduleBuilder) -> None:
        builder.add(ScheduleSpec(name="waxprep.reminders.daily", ...))

CompositionRoot(settings, schedule_contributors=(ReminderSchedules(),))
```

Duplicate identities are rejected eagerly. `ScheduleManager.materialise()`
reconciles contributed specs against persisted state and reports what it did
(`MaterialiseReport`: `created` / `updated` / `unchanged` / `deleted`). Its
semantics are deliberate:

* a **new** spec is created;
* an **unchanged** spec is left alone, so a restart never resets progress;
* a spec whose **definition, target or policy changed** is updated in place;
* a **paused** or **completed** schedule keeps that state — an operator or
  runtime decision, not drift;
* a schedule an operator **deleted** stays deleted. `delete_schedule` records a
  tombstone and reconciliation reads it, so a contributor still declaring that
  identity cannot resurrect it on the next start. Only an explicit `create`
  clears the tombstone, so a real revival is always deliberate.

## 9. Process lifecycle

`python -m waxprep.scheduler` / `waxprep-scheduler`, ordered so nothing is
claimed before its dependencies are ready. The only operational knob is
`--poll-seconds` (default 5.0); it is parsed, validated as positive, and applied,
so a flag an operator passes is never silently discarded:

1. `configuration` — validated settings identity logged (never values)
2. `composition` — the scheduler bundle
3. `store` — store started (schema/migrations in a durable adapter)
4. `materials` — contributed schedules persisted (idempotent)
5. `background` — Stage 19 submission boundary started
6. `loop` — poll loop started **through the Stage 16 supervisor**

The store starts **before** materialisation, because materialising reads and
writes schedule records. A durable adapter may need startup to open connections,
validate a schema or prepare resources; using it earlier would be wrong. The
in-memory store enforces this too: every operation raises `ScheduleStoreError`
until `start()` has run, so a future ordering regression fails a test instead of
passing silently.

Shutdown reverses acquisition: loop cancelled, then background, then store, then
composition. The poll loop survives one failing tick (a bad persisted definition,
a transient store error) by logging and retrying; cancellation propagates as
shutdown. Scheduler start is independent of app start, and execution is
independent of the scheduler — either side can be down.

## 10. Testing

Scheduling is testable without a running process: `SchedulingRuntime.tick(now=...)`
takes the instant explicitly, and `FrozenClock` makes manager behaviour
deterministic. Coverage is 100%, and the DST cases assert worked UTC values
rather than recomputing them the way the code does.

`tests/scheduling/` covers recurrence and DST, models/identity/validation, the
store contract (including concurrent claims — exactly one winner), dispatch,
policies, manager lifecycle, composition, entrypoint, and adversarial input
(malformed persisted records, unknown fields, naive instants, redelivery).

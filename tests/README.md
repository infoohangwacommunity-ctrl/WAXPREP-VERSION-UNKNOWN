# Tests Reference

Hermetic, isolated, deterministic tests.

## Categories

| Category | Marker | Directory | Purpose |
|----------|--------|-----------|---------|
| **Unit** | `@pytest.mark.unit` | `tests/unit/` | Isolated component tests with no external service dependency. Fast and deterministic. Includes Stage 18 dependency-graph validation/building, Stage 19 job registration/dispatch, Stage 21 database connection-runtime/composition tests using a fake engine, and Stage 22 migration-lock/schema metadata tests, Stage 23's lifecycle-only database façade/session-handoff probe, Stage 24 transaction commit/rollback/session-isolation tests, plus Stage 25 identity value, metadata and PostgreSQL identity-adapter tests. Stage 26 adds immutable security-context tests and live PostgreSQL restricted-role/RLS/connection-reuse probes against disposable rows. Stage 27 adds object-value/repository tests and live owner-isolation/idempotent-finalization checks for stored-object metadata, including rejection of available rows with null size or empty generation/checksum after migration `38e000000000`. Stage 31 adds deterministic HTTPX MockTransport protocol, request-separation, response/error-mapping and no-retry tests. Stage 33 adds history-value/repository tests and live private-owner RLS, concurrent append ordering, and bounded-page checks; it does not add retry/idempotency behavior. Stage 33B adds source-evidence/model-output validation, bounded model-mediated cross-source packet/link and recent-candidate relevance tests, provider-neutral text-generation and PostgreSQL repository tests; Stage 34 adds planner/controller, tool-argument/reference validation, evidence rendering, conversation source-capability, composition and bounded model-mediated relevance tests, including independent continuation streams for distinct retrieval queries. Stage 37 adds retrieval request/filter/cursor, four-source PostgreSQL adapter and federation/ranking tests; Stage 38 adds embedding-profile/vector/chunking/indexer, PostgreSQL vector-query construction, semantic/hybrid fallback/fusion, Notebook revision-delete/index race and FK cascade tests. Stage 39 also verifies reserved retrieval metadata is excluded before Evidence serialization, protecting the Teacher preparation allocation boundary. |
| **Integration** | `@pytest.mark.integration` | `tests/integration/` | App + real dependencies. Tests exception handlers, registries, composition/lifecycle wiring, Taskiq background runtime/worker, and the main FastAPI app through the TestClient. `test_postgres_live.py` and `test_migrations_live.py` exercise real PostgreSQL 18/19 service containers, including migration upgrade/downgrade, identity/security/RLS, conversation history, paged Stage 33B comparisons, and Stage 35 Notebook revisions/CAS/idempotency/archive/delete/source-provenance and owner isolation. Stage 34/35 composition tests check Notebook-first read tools and the separate curator; Stage 38 composition tests check optional provider wiring and the worker job; process-entrypoint logging tests check explicit ASGI/worker/scheduler configuration without import-time root-logger mutation. PostgreSQL integration exercises Stage 37 owner-scoped lexical sources and Stage 38 pgvector storage/indexing under the dedicated vector-enabled service. Live database cases skip without service URLs. |
| **Contract** | `@pytest.mark.contract` | `tests/contract/` | Stage 17 typed DTOs, envelopes, validation, versioning/compatibility, schema drift, CLI, protocols, properties and adversarial inputs. |
| **Lifecycle** | `@pytest.mark.lifecycle` | `tests/lifecycle/` | Stage 16 state transitions, rollback, reverse cleanup, cancellation, background-task ownership, isolation and ASGI lifespan behaviour. `test_lifecycle_static.py` also runs under the architecture marker. |
| **Architecture** | `@pytest.mark.architecture` | `tests/architecture/` | Boundary and dependency checks — ensures modules don't import across forbidden boundaries, concrete adapters stay in composition, the worker does not import FastAPI, and no global dependency graph exists. |
| **Configuration** | `@pytest.mark.configuration` | `tests/configuration/` | Settings and environment variable handling: config load, env precedence, defaults, and validation, including Stage 21 PostgreSQL URL secrecy/normalization and pool bounds, and Stage 31 explicit secure gateway opt-in/secret validation. |
| **Regression** | `@pytest.mark.regression` | `tests/regression/` | Pinned bug-fix tests — each test names the bug it guards against. Should never be deleted. |
| **Detector** | none (not in the CI matrix) | `tests/detector/` | Stage 08 Universal Hardcoding Detector rule, adversarial, CLI, quality-gate and property tests. Executed by the full-suite coverage job. |

> **Note:** `tests/regression/` contains pinned Stage 10 CI-enforcement tests —
> 4 files (`test_ci_acceptance.py`, `test_ci_cli.py`, `test_ci_evidence.py`,
> `test_ci_workflows.py`), 158 tests — that prove skipped, cancelled, failed,
> missing, malformed and stale evidence can never be accepted. `regression` **is**
> a job in the CI test matrix (see [CI Workflow](#ci-workflow)); the tests also
> run under the full-suite coverage job.
>

> `tests/regression/` also covers repository inventory and Phase 5 impact
> analysis. `test_ci_inventory.py` proves tracked files are classified by a rule or
> an explicit reviewed disposition; unknown categories remain `unclassified`.
> `test_ci_impact.py` exercises committed-tree diffs, path categories, rename and
> delete handling, Python import dependents, contracts, incomplete-analysis
> failures and deterministic report output. Run `make inventory` and
> `make impact BASE=<full-base-sha> HEAD=<full-head-sha>` to reproduce the reports.
> The impact report is a prioritization aid; it does not replace full-suite tests
> or coverage, and an incomplete report is not a pass.
>
> Coverage is measured with **branch measurement enabled** and enforced at
> `fail_under = 100` for both metrics: 100% line coverage **and** 100% branch
> coverage over the declared source scope. `--cov-fail-under=100` (CI/local) and
> `fail_under = 100` (`[tool.coverage.report]`) apply the same threshold. Stage 10
> acceptance independently validates the report's `line-rate` and `branch-rate`;
> a report without branch data is rejected.
>
> `tests/detector/` has no category marker and is not a matrix job; it runs only
> in the full-suite coverage job.

`scripts/*.py` maintenance tools have their own inventory rule for syntax, lint,
type-check and focused tests; they are not production-coverage targets.

Two files under `tests/integration/` (`test_exception_handler_pattern.py`, `test_final_coverage.py`) cover pattern documentation and final coverage assertions respectively.

The repository inventory JSON and inventory-policy versions are `2`; the
classifier version is `3` because nested maintenance-script packages are now
explicitly classified. The changed-code impact report has independent format
version `1`.
Reviewed fuzz seed corpora have an explicit inventory disposition and do not
silently fall through as unclassified files.

## Running Tests

**Prerequisite:** sync dev dependencies once:

```bash
uv sync --extra dev
```

**Full suite:**

```bash
uv run pytest tests/ -v
```

**Specific category:**

```bash
uv run pytest tests/unit/           -v   # unit only
uv run pytest tests/integration/    -v   # integration only
uv run pytest tests/contract/       -v   # contract only
uv run pytest tests/lifecycle/      -v   # lifecycle only
uv run pytest tests/architecture/   -v   # architecture only
uv run pytest tests/configuration/ -v   # configuration only
uv run pytest tests/regression/     -v   # regression only
uv run pytest tests/detector/       -v   # hardcoding detector only (no category marker)
```

**By marker (any directory):**

```bash
uv run pytest tests/ -v -m unit
uv run pytest tests/ -v -m "not regression"
```

**Parallel execution** (when you have cores to burn):

```bash
uv run pytest tests/ -n auto -v
```

## Fixtures (`conftest.py`)

Most fixtures are opt-in — request the ones you need. One fixture is **autouse**:

- `_reset_main_globals` — **autouse**. Resets `waxprep.main` module globals (`_shutting_down`, `_registries_ready`, `_channel_registry`, `_model_registry`, `_tool_registry`) after every test. This guarantees test isolation so lifecycle/integration tests cannot poison each other through shared module state.

### Time control

| Fixture | What it does |
|---------|-------------|
| `frozen_time` | Freezes time at `2026-01-01 00:00:00 UTC` via freezegun. Opt-in only — no `request.param` needed. |

### Randomness

| Fixture | What it does |
|---------|-------------|
| `seeded_random` | Seeds `random` (stdlib) at 42. Opt-in only — not autouse, so non-deterministic tests stay detectable. |

### App & client

| Fixture | What it does |
|---------|-------------|
| `app` | Returns the FastAPI app instance (`get_app()`). |
| `client` | Returns a `TestClient` wrapping `app`, with proper context-manager teardown. Depends on `app`. |

### Registries (fresh instances, never singletons)

| Fixture | What it does |
|---------|-------------|
| `fresh_channel_registry` | New `ChannelRegistry()`, no defaults. |
| `fresh_model_registry` | New `ModelRegistry()`, no defaults. |
| `fresh_tool_registry` | New `ToolRegistry()`, no defaults. |
| `populated_channel_registry` | Fresh `ChannelRegistry` with `register_defaults()` called. |
| `populated_model_registry` | Fresh `ModelRegistry` with `register_defaults()` called. |
| `populated_tool_registry` | Fresh `ToolRegistry` with `register_defaults()` called. |

### Mocks

| Fixture | What it does |
|---------|-------------|
| `mock_registry` | `MagicMock` simulating a registry. |
| `mock_adapter` | `MagicMock` simulating a registry adapter. |

### Built-in (pytest)

- **`monkeypatch`** — available everywhere. Patch env vars, attributes, `sys.path`.

## CI Workflow

File: `.github/workflows/quality-gate.yml` — **Quality Gate**.

**Triggers:**
- Push to any branch
- Pull requests targeting `main`: opened, synchronize, reopened, ready_for_review
- Manual `workflow_dispatch`

Pull requests use `pull_request`, not `pull_request_target`. The workflow does
not have `merge_group` enabled because this repository has no configured merge
queue.

**Jobs:**

| Job | Command | Notes |
|-----|---------|-------|
| `ci-audit` | `waxprep.ci.cli audit` — action pinning, permissions, triggers, jobs, matrix, evidence wiring | Blocking |
| `quality-setup` | `uv sync --extra dev` + uv cache | Runs once; warms shared package cache |
| `quality-gate` | ruff, ruff format, mypy, import-linter, semgrep, pip-audit, hardcoding detector | Blocking static analysis |
| `tests` | `pytest tests/<category> -m <category>` | Matrix: unit, integration, contract, lifecycle, architecture, configuration, **regression** (7 categories) |
| `postgres-integration` | `pytest tests/integration/test_postgres_live.py tests/integration/test_migrations_live.py` against PostgreSQL service containers | Blocking; verifies asyncpg/SQLAlchemy queries and Alembic concurrent upgrade, version tracking, and safe downgrade against PostgreSQL 18 and 19 |
| `coverage-gate` | full suite `--cov-fail-under=100` | Blocking, 100% line and branch coverage |
| `smoke-test` | app boot + liveness/readiness health checks | Blocking |
| `supply-chain-evidence` | CycloneDX SBOM + dependency trust report | Blocking evidence producer |
| `exploration-changed-code` | changed-tree impact + targeted bounded exploration; Mutmut sentinel always runs | Blocking, exact commit/run-bound |
| `exploration-repository` | Mutmut 180 s; Atheris 30 s on every supported parser/contract target | Blocking, all registered pairs |
| `pyright` | `pyright src/ \|\| true` | Advisory — does not block |
| `vulture` | `vulture src/waxprep/ \|\| true` | Advisory — does not block |
| `ci-acceptance` | downloads evidence and required reports, binds them to exact commit/run, validates coverage, SBOM and both exploration bundles | Blocking acceptance gate |

The `ci-acceptance` job is the aggregate decision point — there is no separate
`gate-aggregate` job. It fails unless every required job produced a `success`
evidence record for the exact commit. A skipped, cancelled, failed, missing or
stale record is a rejection, never a pass. Advisory jobs run independently and
are not part of the acceptance decision. See
[`docs/CI_ACCEPTANCE_POLICY.md`](../docs/CI_ACCEPTANCE_POLICY.md).

## Coverage

- **pytest-cov** is in the dev dependencies.
- Run with coverage: `uv run pytest tests/ --cov=waxprep --cov-report=term-missing`
- `tests/integration/test_final_coverage.py` asserts final coverage thresholds — it's part of the suite, not a separate step.
- The coverage configuration excludes `waxprep/detector/quality_gate.py` (see `pyproject.toml`); that module is an integration wrapper around the detector core.

## Property-based tests (Hypothesis)

- Two profiles are registered in `tests/hypothesis_profile.py`:
  - `fast` — deterministic (`derandomize=True`) and cheap; suitable for a
    blocking gate on every commit.
  - `deep` — a longer campaign (`max_examples=300`, `deadline=None`).
  `tests/conftest.py` loads **`deep`**, so day-to-day evidence is the stronger
  campaign. Do not add per-test `@settings(max_examples=…)` unless the test is
  genuinely slow; if you must, leave a comment explaining why.
- Failing examples are stored in `.hypothesis/examples` and replayed
  automatically on the next run. A minimised counterexample may be saved under
  `repro/` for a bug report (both directories are git-ignored).
- Contract serialization, open registry registration/lookup, JobHandler identity
  syntax, retry limits, occurrence identity, and schedule-name/instant rejection
  each have property-driven tests.
  The negative-domain properties follow rules that are actually part of the
  relevant model contract; the generic channel registry intentionally has no
  closed name syntax and is not tested against an invented naming rule.
- `test_teacher_properties.py` exercises Unicode/metadata projection, independent
  incomplete-context signals, and invalid-message rejection before side effects.
  These bounded generated examples are not an exhaustive fuzzing or mutation campaign.
- `test_occurrence_identity_property.py` covers timezone-equivalent instants,
  distinct instants, and distinct schedule identities. A duplicate call with the
  identical inputs was removed from the runtime suite because it added no
  contract distinction beyond those stronger properties.

## Stateful tests (Hypothesis `RuleBasedStateMachine`)

Three **independent** state machines drive generated operation sequences against
real components. Each compares the component to an independent model derived from
the documented contract — never the implementation's own state machine — and each
runs under an explicit small budget (`max_examples`/`stateful_step_count` in the
tens) because stepped machines are slower than value properties.

| File | Component | Model source |
|---|---|---|
| `tests/lifecycle/test_lifecycle_stateful.py` | `ApplicationLifecycle` | `docs/LIFECYCLE_OPERATIONS.md` |
| `tests/unit/test_job_registry_stateful.py` | `JobRegistry` | the registry contract (dict mirror) |
| `tests/scheduling/test_scheduler_stateful.py` | `ScheduleManager` + `SchedulingRuntime` | `docs/SCHEDULING.md` (at-least-once, `FrozenClock`) |

The scheduler machine uses `FrozenClock` and an in-memory store — no real sleeps.
It asserts the real **at-least-once** guarantee: an occurrence is not dispatched
twice within one schedule *incarnation*; a delete-then-recreate legitimately
reuses identity and may re-dispatch.

## Fault & concurrency tests

`tests/scheduling/test_dispatch_fault_tolerance.py` pins the two-scheduler race
deferred from Phase 4. Every case is deterministic — two real `SchedulingRuntime`
instances share one `InMemoryScheduleStore` and one `FrozenClock`; the competing
claim test explores both task-start orders and uses an `asyncio.Event`
rendezvous with bounded waits, not a timing sleep or thread.

Faults are applied only to test doubles at existing dependency boundaries. The
suite does not contact or disrupt live services. Lifecycle cleanup and
cancellation cases use explicit Events to stop at a named release/await point;
retry, shutdown, error reporting and later resource release are asserted against
the lifecycle or scheduling contract.

| Guarantee | Test |
|---|---|
| Two contending schedulers: exactly one claim wins, so only one dispatches (no concurrent dispatch without a crash) | `test_two_schedulers_never_both_dispatch_one_occurrence` |
| A live lease refuses a rival claim (both directly and through a tick) | `test_live_lease_refuses_a_rival_claim` |
| Only an expired lease may be reclaimed, with a strictly higher fence | `test_expired_lease_is_reclaimed_with_a_higher_fence` |
| A stale holder cannot finalise over the winner (`finalise` returns `False`) | `test_stale_holder_cannot_finalise_over_the_winner` |
| A crash between submit and finalise is recovered — redelivered at least once, same message identity | `test_crash_after_submit_reclaims_and_resubmits_at_least_once` |
| A dispatch-boundary failure is recorded (`FAILED`), re-raised, and recovered on the next tick | `test_dispatch_failure_is_recorded_and_reraised` |
| A connection interruption before acceptance is recorded as `FAILED` and can recover | `test_connection_interruption_is_recorded_and_recoverable` |
| Competing schedulers wait at an Event rendezvous at the claim boundary before racing | `test_two_schedulers_never_both_dispatch_one_occurrence` |

The crash case depends on `has_unsettled_occurrence` judging liveness from the
fence's lease stamp: an expired claim is not "in flight", so the `SKIP` overlap
policy does not starve recovery.

Two further cases cover §7.8's "cancellation at different await points" and
"worker crash during a state transition" inside `SchedulingRuntime.tick()`:

| Guarantee | Test |
|---|---|
| A tick cancelled at the submit await leaves a `CLAIMED` claim that is later reclaimed; cancellation is not recorded as a dispatch failure | `test_cancelling_during_submit_leaves_a_reclaimable_claim` |
| A process killed at the finalise await (after the background boundary accepted the message, before `DISPATCHED`) is redelivered after the lease | `test_a_crash_at_the_finalise_await_does_not_lose_the_occurrence` |

Lifecycle fault behavior is covered at resource release too: the registered
failure is reported, cleanup continues for remaining resources, and the lifecycle
ends in its documented failed/partial-cleanup state
(`test_registered_fault_at_cleanup_boundary_is_reported_and_cleanup_continues`).
The surrounding lifecycle cancellation tests similarly pause on an Event, cancel
at the active release, verify later resources are still released, and assert
cancellation is propagated.

### The fault seam (`tests/support/faults.py`)

Fault behaviour is injected only at *existing* dependency boundaries, through
an open set of test-only fault models; production code has no fault switch.
`tests/support/faults.py` is the test-only implementation:

- `FaultBehaviour` is a protocol: `Unavailable`, `Timeout`,
  `ConnectionInterrupted`, `DelayedResponse`, `Raises`, `DuplicateDelivery`,
  `RejectedSubmission`, `MalformedResponse`,
  `PartialResponse`, `Terminated`, and `PassThrough`.
- `FaultRegistry` is the extension seam — a new behaviour is registered by name,
  never added to an `if/elif` chain in the core.
- `FaultPlan` is an ordered list consumed one entry per invocation that sticks on
  its last entry, so "the broker stays down" needs no clock or randomness.
- `FaultInjectingRuntime` wraps a real `BackgroundRuntime`; `src/` cannot import
  this module, so no deployed process can acquire a fault mode.
- `ProcessTerminated` derives from `BaseException` on purpose, so a component
  whose cleanup catches `Exception` cannot absorb a crashed-process fault.

The seam deliberately does not retry: retry is a contract of the component, so
the caller under test decides. `tests/unit/test_fault_seam.py`
tests the machinery itself so it cannot quietly stop modelling what it claims.

**Why this is an in-process pilot:** established chaos practice frames failures
as controlled experiments against observable steady-state behavior; network
faults can be added behind a test proxy such as Toxiproxy when a real TCP-backed
adapter exists. AWS Fault Injection Service likewise requires declared
steady-state alarms and stop conditions for its workload experiments. WaxPrep's
current Phase 7 scope has no real production service boundary to proxy, so it
uses local test doubles and contract outcomes instead—no production experiment,
network fault proxy, or new dependency. The Event gates make the local race
reproducible and keep cleanup/cancellation at named await points.

References: [Principles of Chaos Engineering](https://principlesofchaos.org/),
[Shopify Toxiproxy](https://github.com/Shopify/toxiproxy), and
[AWS FIS stop conditions](https://docs.aws.amazon.com/fis/latest/userguide/stop-conditions.html).

## Documentation-integrity checks

`tests/regression/test_documentation_audit.py` covers the repository's mechanical
documentation check. `python scripts/check_documentation.py` is also run directly
by `make docs-check`, `just docs-check`, `make check`, `just check`, and the
blocking GitHub quality gate. It verifies repository-local Markdown link targets,
that every Markdown file below `docs/` is registered in the documentation index,
and that each indexed document's header status is consistent with its role.

The check deliberately does not fetch external URLs, validate heading fragments,
or decide whether an architecture or behavior claim is true. Those remain review
responsibilities under `docs/DOCUMENTATION_GOVERNANCE.md`; a green mechanical
check is not semantic approval.

## Philosophy

1. **Hermetic** — Tests don't read the environment, the filesystem, network, or shared state unless they explicitly opt into it. No hidden dependencies.
2. **Isolated** — Each test gets fresh fixtures. Registries are never singletons; every test constructs its own. No test influences another.
3. **Deterministic** — Time and randomness are controlled via opt-in fixtures (`frozen_time`, `seeded_random`). Because they're not autouse, a test that doesn't request them remains visibly non-deterministic.
4. **Marked** — Every test has a category marker. The CI splits categories into separate jobs so a slow integration test can't hide behind a fast unit test.
5. **Contract-first** — Interfaces are tested independently of implementations, so refactors catch surprises early.

## Mutation-testing pilot and CI exploration

The historical Phase 6 evaluation of mutmut 3.10.0 ran against one pure
production module and its focused tests. The repeatable pilot command and its
evidence are documented in
[`docs/PHASE_6_MUTATION_TESTING_PILOT.md`](../docs/PHASE_6_MUTATION_TESTING_PILOT.md).
The `mutation` extra is opt-in for normal development; the dedicated Phase 10 CI
lane explicitly installs it and runs the reviewed `core-pure` target. A raw
surviving mutant requires review; it is not automatically classified as
equivalent. CI acceptance validates bounded completion and outcomes, not a
numeric mutation-score threshold.

## Coverage-guided fuzzing pilot and CI exploration

The historical Phase 8 `scripts/fuzz_pilot.py` evaluation is a Linux-only
Atheris 3.1.0 pilot over the fixed `cron-parser` and `contract-validation`
targets with tracked seed corpora under `fuzz/corpus/`. Install the `fuzzing`
extra explicitly for local pilot work with
`uv sync --extra dev --extra fuzzing --frozen`; dedicated Phase 10 CI exploration
jobs also install it and execute bounded campaigns over the reviewed targets.
Fuzzing is not part of the deterministic pytest matrix, but valid campaign
evidence is required by CI acceptance. The runner archives a clean commit,
tests its seccomp/network and resource controls, keeps generated corpora and
artifacts external, and reports/replays/minimizes findings. See
[`docs/PHASE_8_FUZZING_PILOT.md`](../docs/PHASE_8_FUZZING_PILOT.md) for target
selection, limits, commands and historical results. Unit tests cover
allowlisting, corpus bounds, environment stripping and the sandbox self-test;
the parser regression is also covered deterministically.

## Exploration registry and orchestration

Phase 9 provides a shared, dependency-free structural contract and explicit
registry for the Mutmut and Atheris adapters. See
[`docs/PHASE_9_EXPLORATION_ORCHESTRATION.md`](../docs/PHASE_9_EXPLORATION_ORCHESTRATION.md)
for the capability matrix, status semantics and commands. The campaign jobs
explicitly install both extras, while the ordinary test suite can import and
unit-test the registry without either engine. The registry does not auto-load
third-party packages, run engines concurrently or compare engine-native
metrics. Phase 10 supplies the required event-driven CI lanes, bounded artifact
transport and independent evidence validation. Unsupported, failed, timed-out
or incomplete outcomes cannot be reported as completed.

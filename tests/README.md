# Tests Reference

Hermetic, isolated, deterministic tests.

## Categories

| Category | Marker | Directory | Purpose |
|----------|--------|-----------|---------|
| **Unit** | `@pytest.mark.unit` | `tests/unit/` | Pure-function tests — no I/O, no app, no state. Fast, isolated, the foundation. Includes Stage 18 dependency-graph validation/building and Stage 19 job registration/dispatch. |
| **Integration** | `@pytest.mark.integration` | `tests/integration/` | App + real dependencies. Tests exception handlers, registries, composition/lifecycle wiring, Taskiq background runtime/worker, and the main FastAPI app through the TestClient. |
| **Contract** | `@pytest.mark.contract` | `tests/contract/` | Stage 17 typed DTOs, envelopes, validation, versioning/compatibility, schema drift, CLI, protocols, properties and adversarial inputs. |
| **Lifecycle** | `@pytest.mark.lifecycle` | `tests/lifecycle/` | Stage 16 state transitions, rollback, reverse cleanup, cancellation, background-task ownership, isolation and ASGI lifespan behaviour. `test_lifecycle_static.py` also runs under the architecture marker. |
| **Architecture** | `@pytest.mark.architecture` | `tests/architecture/` | Boundary and dependency checks — ensures modules don't import across forbidden boundaries, concrete adapters stay in composition, the worker does not import FastAPI, and no global dependency graph exists. |
| **Configuration** | `@pytest.mark.configuration` | `tests/configuration/` | Settings and environment variable handling: config load, env precedence, defaults, and validation. |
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

## Fault & concurrency tests (§7.7)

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
| A process killed at the finalise await (after Stage 19 accepted the message, before `DISPATCHED`) is redelivered after the lease | `test_a_crash_at_the_finalise_await_does_not_lose_the_occurrence` |

Lifecycle fault behavior is covered at resource release too: the registered
failure is reported, cleanup continues for remaining resources, and the lifecycle
ends in its documented failed/partial-cleanup state
(`test_registered_fault_at_cleanup_boundary_is_reported_and_cleanup_continues`).
The surrounding lifecycle cancellation tests similarly pause on an Event, cancel
at the active release, verify later resources are still released, and assert
cancellation is propagated.

### The fault seam (`tests/support/faults.py`)

`the task` §7.7 asks for fault behaviour at *existing* dependency boundaries, an
open set of fault models, and no production fault switch. `tests/support/faults.py`
is the test-only implementation:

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

The seam deliberately does not retry: §7.7 says retry is a contract of the
component, so the caller under test decides. `tests/unit/test_fault_seam.py`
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

## Philosophy

1. **Hermetic** — Tests don't read the environment, the filesystem, network, or shared state unless they explicitly opt into it. No hidden dependencies.
2. **Isolated** — Each test gets fresh fixtures. Registries are never singletons; every test constructs its own. No test influences another.
3. **Deterministic** — Time and randomness are controlled via opt-in fixtures (`frozen_time`, `seeded_random`). Because they're not autouse, a test that doesn't request them remains visibly non-deterministic.
4. **Marked** — Every test has a category marker. The CI splits categories into separate jobs so a slow integration test can't hide behind a fast unit test.
5. **Contract-first** — Interfaces are tested independently of implementations, so refactors catch surprises early.

## Experimental mutation-testing pilot

A bounded Phase 6 evaluation of mutmut 3.10.0 ran against one pure production
module and its focused tests. The repeatable command is `scripts/mutation_pilot.py`;
its clean-checkout requirements, invocation and evidence format are documented
in [`docs/PHASE_6_MUTATION_TESTING_PILOT.md`](../docs/PHASE_6_MUTATION_TESTING_PILOT.md).
Install the opt-in tool only for this work with `uv run --extra dev --extra mutation`.
It is not in the normal dev extra or CI acceptance path, and repository-wide
tests and coverage remain unchanged. A raw surviving mutant requires review; it
is not automatically classified as equivalent.

## Experimental coverage-guided fuzzing pilot

Phase 8's `scripts/fuzz_pilot.py` is an opt-in, Linux-only Atheris 3.1.0 pilot.
It fuzzes only the fixed `cron-parser` and `contract-validation` targets with
tracked seed corpora under `fuzz/corpus/`. Install explicitly with
`uv sync --extra dev --extra fuzzing --frozen`; use `--seconds`, `--seed`, and an
output path outside the checkout. The runner archives a clean commit, tests its
seccomp/network and resource controls, keeps generated corpora/artifacts
external, and reports/replays/minimizes findings. Atheris and fuzz runs are not
part of normal CI or the deterministic coverage gate. See
[`docs/PHASE_8_FUZZING_PILOT.md`](../docs/PHASE_8_FUZZING_PILOT.md) for target
selection, boundaries, sandbox limits, commands, results and known limitations.
`tests/unit/test_fuzz_pilot.py` checks allowlisting, corpus bounds, environment
stripping and the Linux sandbox self-test; the parser regression is separately
replayed by `tests/scheduling/test_recurrence.py`.

## Experimental exploration registry and orchestration

Phase 9 adds a shared, dependency-free structural contract and explicit registry
for the existing mutmut and Atheris pilots. See
[`docs/PHASE_9_EXPLORATION_ORCHESTRATION.md`](../docs/PHASE_9_EXPLORATION_ORCHESTRATION.md)
for the researched design, capability matrix, status semantics and commands.
Run `python scripts/exploration_pilot.py plan --target all --engine all` to see
supported and unsupported pairs. A campaign requires both opt-in extras:
`uv sync --extra dev --extra mutation --extra fuzzing --frozen`; regular tests and
CI do not require either tool. `tests/unit/test_exploration_registry.py` uses a
third fake engine to test extension without adding an engine-specific branch to
the registry, and verifies that unsupported, failed, timed-out or incomplete
engine outcomes cannot be reported as completed. The engine-native reports
remain nested in the common versioned envelope; their scores are not compared.
This is local and advisory only; CI acceptance and Phase 10 remain unchanged.

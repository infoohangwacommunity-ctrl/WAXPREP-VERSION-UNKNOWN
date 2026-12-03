# Source Module-Documentation and Comment Audit

**Status:** Review record — non-authoritative; point-in-time line-by-line source audit on 2026-12-03.

## Scope and method

I inventoried every production Python module under `src/waxprep/`, then reviewed the extracted module/class/function docstrings and Python `#` comments against the implementation, tests and current repository policies. The inventory contains **105 modules, 104 module docstrings, 550 class/function docstrings and 450 comments: 1104 source-documentation items**. `# noqa`, `# type: ignore`, `# nosemgrep`, headings and explanatory comments are included in the comment count. The table records per-file counts and the opening module description inspected.

The pass is a human review of source documentation, not a formal proof that each statement is true under every runtime environment. High-risk claims (security, exception exposure, timeouts, redelivery, durability, optional infrastructure and command paths) were cross-checked against code/tests and corrected where needed. Historical documentation remains historical.

## Material corrections from line-by-line review

- Clarified inactive background behavior: the optional-runtime adapter starts/stops harmlessly but raises on submit/consume when unavailable; it does not accept and silently discard work.
- Corrected the worker module path to `waxprep.worker` and added the implemented CI `inventory` and `impact` subcommands to the CI CLI usage.
- Clarified detector scope: directory scans skip known cache/build paths and `test_`-prefixed Python files; data inspection is limited to JSON, YAML, TOML, CSV and Markdown.
- Made observability middleware isolate trace extraction/creation, context binding, span annotation/cleanup and metric recording from request handling; added regression cases for each failure seam.
- Corrected retry/lifecycle timeout claims: asyncio requests cancellation cooperatively, and a coroutine suppressing cancellation may delay return or yield a late result. Added a regression test for the `asyncio.wait_for` late-result case.
- Corrected redaction and HTTP error claims: the redactor is wired into structured logging, not every trace/metric/HTTP output; custom caller-supplied `safe_message` values are not sanitized by the HTTP boundary and must be safe before construction.
- Clarified that scheduler crash recovery across process restarts requires a durable store; the only shipped store is volatile/in-memory. Corrected the at-least-once deduplication claim so stable message identity is a key, not automatic handler idempotency.
- Applied generated negative-domain tests only where schedule and job task identity formats are explicitly validated; kept `ChannelRegistry` open-world with no invented syntax.
- Corrected stale stage headings and descriptive inaccuracies in source modules; current architecture and lifecycle boundaries remain described by package responsibility rather than milestone number.

## Per-module line-review inventory

Counts include nested classes/functions. The module-docstring column counts a file-level docstring; declaration docstrings count classes/functions. Every extracted item was inspected; the opening text is a quick index, not a replacement for the source.

| Source module | Module docs | Declaration docs | Comments | Opening module description inspected |
|---|---:|---:|---:|---|
| `src/waxprep/__init__.py` | 1 | 0 | 0 | WaxPrep's engineering foundation for a future tutoring product. |
| `src/waxprep/adapters/__init__.py` | 1 | 0 | 0 | Concrete adapter implementations selected at the composition boundary. |
| `src/waxprep/adapters/fake_channel.py` | 1 | 2 | 0 | Fake channel adapter selected by the foundation composition for development. |
| `src/waxprep/adapters/fake_model.py` | 1 | 2 | 0 | Fake model adapter selected by foundation composition for development. |
| `src/waxprep/adapters/fake_tool.py` | 1 | 2 | 0 | Fake tool selected by the foundation composition for development. |
| `src/waxprep/background/__init__.py` | 1 | 0 | 0 | Background execution infrastructure. |
| `src/waxprep/background/errors.py` | 1 | 1 | 0 | Typed failures from job registration, validation and submission. |
| `src/waxprep/background/registration.py` | 1 | 1 | 0 | Open-world job-contributor protocol. |
| `src/waxprep/background/registry.py` | 1 | 4 | 5 | Open-world background job registration and dispatch. |
| `src/waxprep/background/runtime.py` | 1 | 4 | 4 | Application-facing background submission boundary. |
| `src/waxprep/background/taskiq.py` | 1 | 2 | 1 | Taskiq adapter for the background execution boundary. |
| `src/waxprep/ci/__init__.py` | 1 | 0 | 0 | CI acceptance, inventory and workflow-audit tooling. |
| `src/waxprep/ci/acceptance.py` | 1 | 10 | 4 | Evidence-based CI acceptance decision engine. |
| `src/waxprep/ci/cli.py` | 1 | 3 | 6 | CI evidence, inventory, impact and workflow-audit command-line interface. |
| `src/waxprep/ci/evidence.py` | 1 | 14 | 8 | Machine-readable CI evidence: job records and required report validation. |
| `src/waxprep/ci/exploration_policy.py` | 1 | 2 | 4 | Reviewed, versioned policy for the bounded CI exploration campaigns. |
| `src/waxprep/ci/impact.py` | 1 | 27 | 10 | Changed-file classification and conservative Python dependency impact analysis. |
| `src/waxprep/ci/inventory.py` | 1 | 33 | 9 | Tracked repository inventory and verification classification. |
| `src/waxprep/ci/protection.py` | 1 | 7 | 9 | Branch protection policy: declarative desired state, verified without network. |
| `src/waxprep/ci/report.py` | 1 | 2 | 2 | Human- and machine-readable rendering of an acceptance decision. |
| `src/waxprep/ci/workflows.py` | 1 | 5 | 0 | Static audit of the CI workflow definitions. |
| `src/waxprep/composition/__init__.py` | 1 | 0 | 0 | Typed dependency injection and application composition. |
| `src/waxprep/composition/application.py` | 1 | 1 | 1 | Application lifecycle wiring for the composition root. |
| `src/waxprep/composition/bundles.py` | 1 | 4 | 0 | Typed dependency bundles for the application, worker and scheduler entrypoints. |
| `src/waxprep/composition/errors.py` | 1 | 2 | 0 | Typed failures raised while building or validating the dependency graph. |
| `src/waxprep/composition/graph.py` | 1 | 5 | 3 | Explicit typed dependency graph owned by the composition root. |
| `src/waxprep/composition/lifetimes.py` | 1 | 1 | 0 | Dependency lifetime compatibility policy. |
| `src/waxprep/composition/root.py` | 1 | 5 | 0 | The authoritative application composition root. |
| `src/waxprep/composition/state.py` | 1 | 2 | 0 | Per-application mutable readiness and registry state. |
| `src/waxprep/config.py` | 1 | 19 | 23 | Configuration management |
| `src/waxprep/context/__init__.py` | 1 | 0 | 0 | Reserved package boundary; no learner-context implementation exists. |
| `src/waxprep/contracts/__init__.py` | 1 | 0 | 0 | Typed internal communication contracts and serialization boundaries. |
| `src/waxprep/contracts/cli.py` | 1 | 0 | 0 | Contract schema generation, drift-check and compatibility CLI. |
| `src/waxprep/contracts/compatibility.py` | 1 | 2 | 0 | Automatic compatibility enforcement against a published contract baseline. |
| `src/waxprep/contracts/envelopes.py` | 1 | 3 | 1 | Versioned communication envelope for asynchronous and independently deployed boundaries. |
| `src/waxprep/contracts/errors.py` | 1 | 5 | 0 | Typed contract failures integrated with the shared error taxonomy. |
| `src/waxprep/contracts/interfaces.py` | 1 | 4 | 0 | Typed component capability protocols for communication boundaries. |
| `src/waxprep/contracts/models/__init__.py` | 1 | 0 | 0 | Typed, immutable communication data models. |
| `src/waxprep/contracts/models/base.py` | 1 | 4 | 1 | Base contract models and deep immutability policy. |
| `src/waxprep/contracts/models/result.py` | 1 | 5 | 0 | Typed operation results and safe error details. |
| `src/waxprep/contracts/models/schedule.py` | 1 | 1 | 0 | Typed payload contract for handing scheduled work to background execution. |
| `src/waxprep/contracts/schema.py` | 1 | 3 | 0 | Deterministic JSON Schema generation and publication. |
| `src/waxprep/contracts/validation.py` | 1 | 3 | 2 | Runtime validation and bounded JSON serialization. |
| `src/waxprep/contracts/versioning.py` | 1 | 9 | 0 | Contract identity, semantic versions and compatibility rules. |
| `src/waxprep/core/__init__.py` | 1 | 0 | 0 | Generic pure utilities and capability protocols. |
| `src/waxprep/core/protocols.py` | 1 | 9 | 3 | Core capability protocols |
| `src/waxprep/core/pure.py` | 1 | 4 | 3 | Pure functions |
| `src/waxprep/detector/__init__.py` | 1 | 54 | 138 | Deterministic source scanner for prohibited hardcoded conversational behavior. |
| `src/waxprep/detector/cli.py` | 1 | 1 | 2 | CLI entry point for the Universal Hardcoding Detector. |
| `src/waxprep/detector/quality_gate.py` | 0 | 3 | 18 | No module docstring |
| `src/waxprep/errors/__init__.py` | 1 | 0 | 0 | Shared typed error taxonomy and bounded retry policy. |
| `src/waxprep/errors/http.py` | 1 | 3 | 3 | HTTP error translation boundary |
| `src/waxprep/errors/retry.py` | 1 | 4 | 9 | Bounded retry policy |
| `src/waxprep/errors/taxonomy.py` | 1 | 6 | 0 | Typed error taxonomy |
| `src/waxprep/id.py` | 1 | 3 | 0 | Generate opaque UUID identifiers for internal entities. |
| `src/waxprep/lifecycle/__init__.py` | 1 | 0 | 0 | Application lifecycle management. |
| `src/waxprep/lifecycle/background.py` | 1 | 7 | 1 | Owned supervision for lifecycle-managed asyncio background tasks. |
| `src/waxprep/lifecycle/components.py` | 1 | 1 | 0 | Lifecycle component ownership and initialization contract. |
| `src/waxprep/lifecycle/errors.py` | 1 | 3 | 0 | Typed lifecycle failures. |
| `src/waxprep/lifecycle/manager.py` | 1 | 5 | 10 | Explicit application lifecycle orchestration. |
| `src/waxprep/lifecycle/report.py` | 1 | 5 | 0 | Structured lifecycle outcomes and cleanup evidence. |
| `src/waxprep/lifecycle/states.py` | 1 | 2 | 0 | Explicit lifecycle state model and transition contract. |
| `src/waxprep/lifecycle/timeouts.py` | 1 | 1 | 0 | Central lifecycle timeout policy. |
| `src/waxprep/main.py` | 1 | 17 | 31 | ASGI application entrypoint and HTTP boundary. |
| `src/waxprep/messaging/__init__.py` | 1 | 0 | 0 | Placeholder package boundary; message orchestration is not implemented. |
| `src/waxprep/middleware/__init__.py` | 1 | 0 | 0 | HTTP middleware available to the ASGI entrypoint |
| `src/waxprep/middleware/base.py` | 1 | 2 | 1 | Optional pass-through middleware prototypes; neither is installed by the app. |
| `src/waxprep/middleware/observability.py` | 1 | 4 | 12 | HTTP request tracing, timing and bounded metrics middleware |
| `src/waxprep/middleware/request_id.py` | 1 | 2 | 5 | Request ID and correlation-context middleware |
| `src/waxprep/observability/__init__.py` | 1 | 0 | 0 | Logging, telemetry and metrics instrumentation. |
| `src/waxprep/observability/logging.py` | 1 | 4 | 3 | Structured logging configuration |
| `src/waxprep/observability/metrics.py` | 1 | 7 | 0 | Bounded application metrics |
| `src/waxprep/observability/telemetry.py` | 1 | 15 | 12 | OpenTelemetry tracing and metrics |
| `src/waxprep/registries/__init__.py` | 1 | 0 | 0 | Generic registration and lookup for implementations selected by composition. |
| `src/waxprep/registries/base.py` | 1 | 7 | 1 | Base registry |
| `src/waxprep/registries/channel.py` | 1 | 6 | 0 | Channel registry |
| `src/waxprep/registries/model.py` | 1 | 6 | 0 | Model registry |
| `src/waxprep/registries/tool.py` | 1 | 6 | 0 | Tool registry |
| `src/waxprep/scheduler.py` | 1 | 3 | 1 | Independent scheduler process entrypoint. |
| `src/waxprep/scheduling/__init__.py` | 1 | 0 | 0 | Independent scheduling infrastructure. |
| `src/waxprep/scheduling/clock.py` | 1 | 4 | 0 | Injected time source for scheduling and lease evaluation. |
| `src/waxprep/scheduling/dispatch.py` | 1 | 5 | 5 | Claim and hand off due occurrences through the background execution boundary. |
| `src/waxprep/scheduling/errors.py` | 1 | 10 | 0 | Typed scheduling failures. |
| `src/waxprep/scheduling/memory.py` | 1 | 2 | 24 | Volatile in-memory schedule-store adapter for development and tests. |
| `src/waxprep/scheduling/models.py` | 1 | 16 | 10 | Schedule definitions, state and occurrence contract models. |
| `src/waxprep/scheduling/recurrence.py` | 1 | 15 | 16 | Time-based recurrence calculation. |
| `src/waxprep/scheduling/registry.py` | 1 | 10 | 7 | Open-world schedule contribution and management. |
| `src/waxprep/scheduling/runtime.py` | 1 | 7 | 21 | Scheduling runtime for due-occurrence evaluation and dispatch. |
| `src/waxprep/scheduling/store.py` | 1 | 10 | 0 | Persistence contract for schedules, occurrences, claims and tombstones. |
| `src/waxprep/secrets/__init__.py` | 1 | 0 | 0 | Secret-handling and output-redaction primitives. |
| `src/waxprep/secrets/redaction.py` | 1 | 3 | 5 | Output redaction |
| `src/waxprep/services/__init__.py` | 1 | 0 | 0 | Placeholder package boundary; no production services are implemented. |
| `src/waxprep/supplychain/__init__.py` | 1 | 0 | 0 | Dependency and software supply-chain security. |
| `src/waxprep/supplychain/audit.py` | 1 | 5 | 3 | pip-audit invocation and structured-result parsing. |
| `src/waxprep/supplychain/checks.py` | 1 | 16 | 2 | Evidence-based dependency trust assessment. |
| `src/waxprep/supplychain/cli.py` | 1 | 1 | 4 | Dependency security and supply-chain command-line interface. |
| `src/waxprep/supplychain/licenses.py` | 1 | 3 | 0 | Installed-distribution license metadata resolution. |
| `src/waxprep/supplychain/lockfile.py` | 1 | 13 | 0 | Lockfile and requirement parsing for dependency verification. |
| `src/waxprep/supplychain/names.py` | 1 | 3 | 2 | Canonical dependency-name normalization. |
| `src/waxprep/supplychain/osv.py` | 1 | 4 | 1 | OSV malicious-package intelligence lookup. |
| `src/waxprep/supplychain/policy.py` | 1 | 19 | 0 | Machine-readable dependency and license policy loading. |
| `src/waxprep/supplychain/report.py` | 1 | 3 | 2 | Dependency assessment and trust-report rendering. |
| `src/waxprep/supplychain/sbom.py` | 1 | 3 | 0 | CycloneDX software bill of materials generation. |
| `src/waxprep/supplychain/tomlio.py` | 1 | 7 | 0 | Strict TOML readers for supply-chain policy and lockfile data. |
| `src/waxprep/worker.py` | 1 | 2 | 2 | Independent background worker process entrypoint. |

## Verification boundary

- Mechanical Markdown checks are separate: `scripts/check_documentation.py` checks local links, index completeness and status/role alignment, not source prose.
- Ruff lint/format passed for `src/waxprep`, `tests` and the documentation-check script; mypy passed for all 106 files under `src/` plus that script. The documentation checker, CI workflow audit, 11 Import Linter contracts and repository inventory also passed. Focused tests passed: 723 passed, 1 skipped, 9 xfailed. Exact-head GitHub CI for the follow-up commit remains authoritative.
- This record is a review ledger, not current architecture authority. Consult [`ARCHITECTURE_BOUNDARIES.md`](../ARCHITECTURE_BOUNDARIES.md), [`ERROR_HANDLING.md`](../ERROR_HANDLING.md), and the current subsystem contracts.

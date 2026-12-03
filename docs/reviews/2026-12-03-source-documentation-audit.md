# Source Module-Documentation Audit

**Status:** Review record — non-authoritative; point-in-time audit of source documentation on 2026-12-03.

## Purpose and scope

This audit inventories the opening module docstring for every production Python module under `src/waxprep/` (105 modules in the audited tree) and records the limits of this pass. It is an audit ledger, not a replacement for the authoritative package map in [`ARCHITECTURE_BOUNDARIES.md`](../ARCHITECTURE_BOUNDARIES.md).

The review checked whether module openings describe current responsibilities rather than only the milestone that introduced them; whether reserved package namespaces are mistaken for implemented product features; whether composition, lifecycle, adapters, scheduling and CI acceptance ownership match the source tree and executable Import Linter contracts; and whether durability, security or delivery guarantees are overstated. A repository-wide text/AST search then targeted stage-labeled module descriptions, placeholder/skeleton wording and externally visible claims for closer review.

**Limit:** the opening docstring of every listed module was inspected, but this is not a claim that every subordinate function docstring, inline comment or historical report received a line-by-line semantic proof. Specific high-risk and stale claims found by the scan were corrected. Future changes still require a focused documentation-impact review and exact-head CI.

## Findings corrected

- Replaced milestone-led module headings with current responsibilities across composition, contracts, scheduling, CI, telemetry, supply-chain and security tooling. Stage references remain only where they explain a meaningful historical dependency, not as the module’s authority.
- Corrected the identity contract: `generate_id()` produces UUIDv7 when its optional provider is available and falls back to UUIDv4; the fallback is not time ordered. Updated README claims to match.
- Rewrote the `core`, `context`, `services` and `registries` package openings so they do not imply a tutoring domain model, learner profile system, product service layer or implementation-selection responsibility that does not exist.
- Marked the timing and header-sanitization middleware as pass-through prototypes that are not installed. In particular, `HeaderSanitizationMiddleware` currently does not remove headers and is not a security control.
- Corrected the scheduling dispatch claim: a stable occurrence/message ID provides a deduplication key but does not make an external handler idempotent. Handlers must implement deduplication where repeated side effects are unsafe.
- Added generated negative-domain tests for schedule names/instants and `JobHandler` task identities where the actual models define those constraints. The open `ChannelRegistry` has no closed name syntax; no synthetic rule was added.
- Removed a duplicate deterministic-identity assertion with identical inputs; the property suite already exercises equivalent timezone representations, different instants, and different schedule names.

## Complete module inventory

Each opening description below was inspected against the current source responsibilities. The text is a snapshot of what the module says after the corrections; the source remains authoritative for current behavior.

| Module | Opening responsibility recorded during the audit |
|---|---|
| `src/waxprep/__init__.py` | WaxPrep's engineering foundation for a future tutoring product. |
| `src/waxprep/adapters/__init__.py` | Concrete adapter implementations selected at the composition boundary. |
| `src/waxprep/adapters/fake_channel.py` | Fake channel adapter selected by the foundation composition for development. |
| `src/waxprep/adapters/fake_model.py` | Fake model adapter selected by foundation composition for development. |
| `src/waxprep/adapters/fake_tool.py` | Fake tool selected by the foundation composition for development. |
| `src/waxprep/background/__init__.py` | Background execution infrastructure. |
| `src/waxprep/background/errors.py` | Typed failures from job registration, validation and submission. |
| `src/waxprep/background/registration.py` | Open-world job-contributor protocol. |
| `src/waxprep/background/registry.py` | Open-world background job registration and dispatch. |
| `src/waxprep/background/runtime.py` | Application-facing background submission boundary. |
| `src/waxprep/background/taskiq.py` | Taskiq adapter for the background execution boundary. |
| `src/waxprep/ci/__init__.py` | CI acceptance, inventory and workflow-audit tooling. |
| `src/waxprep/ci/acceptance.py` | Evidence-based CI acceptance decision engine. |
| `src/waxprep/ci/cli.py` | CI evidence, inventory, impact and workflow-audit command-line interface. |
| `src/waxprep/ci/evidence.py` | Machine-readable CI evidence: job records and required report validation. |
| `src/waxprep/ci/exploration_policy.py` | Reviewed, versioned policy for the bounded CI exploration campaigns. |
| `src/waxprep/ci/impact.py` | Changed-file classification and conservative Python dependency impact analysis. |
| `src/waxprep/ci/inventory.py` | Tracked repository inventory and verification classification. |
| `src/waxprep/ci/protection.py` | Branch protection policy: declarative desired state, verified without network. |
| `src/waxprep/ci/report.py` | Human- and machine-readable rendering of an acceptance decision. |
| `src/waxprep/ci/workflows.py` | Static audit of the CI workflow definitions. |
| `src/waxprep/composition/__init__.py` | Typed dependency injection and application composition. |
| `src/waxprep/composition/application.py` | Application lifecycle wiring for the composition root. |
| `src/waxprep/composition/bundles.py` | Typed dependency bundles for the application, worker and scheduler entrypoints. |
| `src/waxprep/composition/errors.py` | Typed failures raised while building or validating the dependency graph. |
| `src/waxprep/composition/graph.py` | Explicit typed dependency graph owned by the composition root. |
| `src/waxprep/composition/lifetimes.py` | Dependency lifetime compatibility policy. |
| `src/waxprep/composition/root.py` | The authoritative application composition root. |
| `src/waxprep/composition/state.py` | Per-application mutable readiness and registry state. |
| `src/waxprep/config.py` | Configuration management |
| `src/waxprep/context/__init__.py` | Reserved package boundary; no learner-context implementation exists. |
| `src/waxprep/contracts/__init__.py` | Typed internal communication contracts and serialization boundaries. |
| `src/waxprep/contracts/cli.py` | Contract schema generation, drift-check and compatibility CLI. |
| `src/waxprep/contracts/compatibility.py` | Automatic compatibility enforcement against a published contract baseline. |
| `src/waxprep/contracts/envelopes.py` | Versioned communication envelope for asynchronous and independently deployed boundaries. |
| `src/waxprep/contracts/errors.py` | Typed contract failures integrated with the shared error taxonomy. |
| `src/waxprep/contracts/interfaces.py` | Typed component capability protocols for communication boundaries. |
| `src/waxprep/contracts/models/__init__.py` | Typed, immutable communication data models. |
| `src/waxprep/contracts/models/base.py` | Base contract models and deep immutability policy. |
| `src/waxprep/contracts/models/result.py` | Typed operation results and safe error details. |
| `src/waxprep/contracts/models/schedule.py` | Typed payload contract for handing scheduled work to background execution. |
| `src/waxprep/contracts/schema.py` | Deterministic JSON Schema generation and publication. |
| `src/waxprep/contracts/validation.py` | Runtime validation and bounded JSON serialization. |
| `src/waxprep/contracts/versioning.py` | Contract identity, semantic versions and compatibility rules. |
| `src/waxprep/core/__init__.py` | Generic pure utilities and capability protocols. |
| `src/waxprep/core/protocols.py` | Core capability protocols |
| `src/waxprep/core/pure.py` | Pure functions |
| `src/waxprep/detector/__init__.py` | Deterministic source scanner for prohibited hardcoded conversational behavior. |
| `src/waxprep/detector/cli.py` | CLI entry point for the Universal Hardcoding Detector. |
| `src/waxprep/detector/quality_gate.py` | No module docstring |
| `src/waxprep/errors/__init__.py` | Shared typed error taxonomy and bounded retry policy. |
| `src/waxprep/errors/http.py` | HTTP error translation boundary |
| `src/waxprep/errors/retry.py` | Bounded retry policy |
| `src/waxprep/errors/taxonomy.py` | Typed error taxonomy |
| `src/waxprep/id.py` | Generate opaque UUID identifiers for internal entities. |
| `src/waxprep/lifecycle/__init__.py` | Application lifecycle management. |
| `src/waxprep/lifecycle/background.py` | Owned supervision for lifecycle-managed asyncio background tasks. |
| `src/waxprep/lifecycle/components.py` | Lifecycle component ownership and initialization contract. |
| `src/waxprep/lifecycle/errors.py` | Typed lifecycle failures. |
| `src/waxprep/lifecycle/manager.py` | Explicit application lifecycle orchestration. |
| `src/waxprep/lifecycle/report.py` | Structured lifecycle outcomes and cleanup evidence. |
| `src/waxprep/lifecycle/states.py` | Explicit lifecycle state model and transition contract. |
| `src/waxprep/lifecycle/timeouts.py` | Central lifecycle timeout policy. |
| `src/waxprep/main.py` | ASGI application entrypoint and HTTP boundary. |
| `src/waxprep/messaging/__init__.py` | Placeholder package boundary; message orchestration is not implemented. |
| `src/waxprep/middleware/__init__.py` | HTTP middleware available to the ASGI entrypoint |
| `src/waxprep/middleware/base.py` | Optional pass-through middleware prototypes; neither is installed by the app. |
| `src/waxprep/middleware/observability.py` | HTTP request tracing, timing and bounded metrics middleware |
| `src/waxprep/middleware/request_id.py` | Request ID and correlation-context middleware |
| `src/waxprep/observability/__init__.py` | Logging, telemetry and metrics instrumentation. |
| `src/waxprep/observability/logging.py` | Structured logging configuration |
| `src/waxprep/observability/metrics.py` | Bounded application metrics |
| `src/waxprep/observability/telemetry.py` | OpenTelemetry tracing and metrics |
| `src/waxprep/registries/__init__.py` | Generic registration and lookup for implementations selected by composition. |
| `src/waxprep/registries/base.py` | Base registry |
| `src/waxprep/registries/channel.py` | Channel registry |
| `src/waxprep/registries/model.py` | Model registry |
| `src/waxprep/registries/tool.py` | Tool registry |
| `src/waxprep/scheduler.py` | Independent scheduler process entrypoint. |
| `src/waxprep/scheduling/__init__.py` | Independent scheduling infrastructure. |
| `src/waxprep/scheduling/clock.py` | Injected time source for scheduling and lease evaluation. |
| `src/waxprep/scheduling/dispatch.py` | Claim and hand off due occurrences through the background execution boundary. |
| `src/waxprep/scheduling/errors.py` | Typed scheduling failures. |
| `src/waxprep/scheduling/memory.py` | Volatile in-memory schedule-store adapter for development and tests. |
| `src/waxprep/scheduling/models.py` | Schedule definitions, state and occurrence contract models. |
| `src/waxprep/scheduling/recurrence.py` | Time-based recurrence calculation. |
| `src/waxprep/scheduling/registry.py` | Open-world schedule contribution and management. |
| `src/waxprep/scheduling/runtime.py` | Scheduling runtime for due-occurrence evaluation and dispatch. |
| `src/waxprep/scheduling/store.py` | Persistence contract for schedules, occurrences, claims and tombstones. |
| `src/waxprep/secrets/__init__.py` | Secret-handling and output-redaction primitives. |
| `src/waxprep/secrets/redaction.py` | Output redaction |
| `src/waxprep/services/__init__.py` | Placeholder package boundary; no production services are implemented. |
| `src/waxprep/supplychain/__init__.py` | Dependency and software supply-chain security. |
| `src/waxprep/supplychain/audit.py` | pip-audit invocation and structured-result parsing. |
| `src/waxprep/supplychain/checks.py` | Evidence-based dependency trust assessment. |
| `src/waxprep/supplychain/cli.py` | Dependency security and supply-chain command-line interface. |
| `src/waxprep/supplychain/licenses.py` | Installed-distribution license metadata resolution. |
| `src/waxprep/supplychain/lockfile.py` | Lockfile and requirement parsing for dependency verification. |
| `src/waxprep/supplychain/names.py` | Canonical dependency-name normalization. |
| `src/waxprep/supplychain/osv.py` | OSV malicious-package intelligence lookup. |
| `src/waxprep/supplychain/policy.py` | Machine-readable dependency and license policy loading. |
| `src/waxprep/supplychain/report.py` | Dependency assessment and trust-report rendering. |
| `src/waxprep/supplychain/sbom.py` | CycloneDX software bill of materials generation. |
| `src/waxprep/supplychain/tomlio.py` | Strict TOML readers for supply-chain policy and lockfile data. |
| `src/waxprep/worker.py` | Independent background worker process entrypoint. |

## Verification trail

- Production source inventory: 105 Python modules parsed with the project’s CPython 3.14 toolchain; no syntax failures.
- Changed Python files were checked with Ruff lint and formatting; `scripts/check_documentation.py`, mypy for that checker, Import Linter, CI workflow audit, repository inventory and focused regression/architecture/scheduling tests were run for the follow-up change.
- The audit ledger is indexed as a non-authoritative review record. It must not be used as an architecture or implementation specification.

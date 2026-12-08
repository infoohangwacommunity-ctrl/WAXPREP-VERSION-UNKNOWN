# WaxPrep Architecture Boundaries

**Status:** Active — authoritative for package responsibilities and dependency direction  
**Version:** 2.0  
**Last updated:** 2026-12-03  
**Python:** `>=3.14,<3.15`

This document describes the architecture that exists in the accepted source tree.
It is a current map, not a reconstruction of the stages that created it. The
executable Import Linter policy is [`.importlinter`](../.importlinter); subsystem
contracts are owned by the documents linked below.

## System shape

WaxPrep is an engineering foundation for a future tutoring product. It has
application lifecycle, composition, contracts, background execution, scheduling,
configuration, observability, security, an initial internal Context Intelligence
investigator, an internal Stage 39 Teacher and tutoring-turn coordinator, and CI acceptance infrastructure. It does **not** yet implement
authenticated student-facing model orchestration/channels,
student profiles or a built-in durable schedule store. Stages 21–24 add PostgreSQL connectivity, migrations,
provider-neutral access and transaction scope; Stage 25 adds limited identity/tenant
persistence. See the identity contract for its boundaries. See
[`DATABASE_ARCHITECTURE.md`](DATABASE_ARCHITECTURE.md),
[`DATABASE_MIGRATIONS.md`](DATABASE_MIGRATIONS.md) and
[`DATA_ACCESS.md`](DATA_ACCESS.md).

The main architectural distinction is responsibility, not a rigid numbered
layer diagram:

- **Composition selects and assembles.** It builds a typed dependency graph and
  supplies implementations and contributed work to runtime components.
- **Lifecycle owns resource sequencing.** It initializes, rolls back, reports
  readiness, shuts down and releases resources; it does not select adapters.
- **Contracts define data crossing subsystem boundaries.** They do not own
  application orchestration.
- **Background execution accepts and executes jobs.**
- **Scheduling decides when work is due and hands an occurrence to the
  background boundary.** It does not execute business work.
- **The CI acceptance package independently assesses evidence.** Application
  packages must not depend on it.

## Package responsibilities

| Package or entrypoint | Current responsibility | Important boundary |
|---|---|---|
| `waxprep.core` | Generic pure utilities and capability protocols | No tutor or student-domain behaviour; must not depend on infrastructure |
| `waxprep.registries` | Registration and lookup for selected adapter implementations | Does not choose production implementations; legacy default registration is not the production composition path |
| `waxprep.adapters` | Fake adapters and opt-in OpenAI-compatible gateway adapters for model and embedding calls | No production WhatsApp or Telegram channel integration is present; gateway code is not evidence of a configured or verified live provider or student-facing flow; adapters do not import `core` |
| `waxprep.composition` | Typed dependency graph, concrete implementation selection, lifecycle-only database façade, application/worker/scheduler bundles | Assembly boundary, not a service locator or business-logic layer; concrete database handles are not placed in application bundles |
| `waxprep.lifecycle` | Ordered component initialization, rollback, readiness, shutdown, resource release and owned-task supervision | Sole owner of application component lifecycle; does not select implementations |
| `waxprep.contracts` and `contracts/` | Versioned immutable DTOs, envelopes, validation, JSON Schema and compatibility checks | Boundary data and compatibility, not business orchestration |
| `waxprep.background` and `waxprep.worker` | Open-world job registration, submission/runtime boundary, Taskiq adapter and independent worker entrypoint | Executes accepted work; Stage 33B job contributor is opt-in and does not activate a source producer |
| `waxprep.scheduling` and `waxprep.scheduler` | Recurrence, occurrence identity, schedule management, storage seam, claims/leases/fencing, dispatch handoff and independent scheduler entrypoint | Decides *when*; hands off through the background runtime; delivery guarantees depend on the store, broker and recovery behavior |
| `waxprep.identity` and `waxprep.security` | Provider-neutral identity contracts and immutable principal/tenant scope value | No provider imports; scope values do not authenticate callers |
| `waxprep.storage` | Provider-neutral opaque-object metadata values and storage operation contracts | No SQLAlchemy/database SDK/cloud provider imports; no semantic file-type catalogue |
| `waxprep.conversation_history` | Stage 33 immutable conversation/history values, append/read, bounded conversation metadata listing and exact source-record resolution | No database, SQLAlchemy, channel, model, CI, Notebook, graph, or delivery dependencies |
| `waxprep.relationship_discovery` | Stage 33B source-versioned candidates, run/orchestration ports, evidence assessments, retrieval-candidate federation and bounded graph paths | No database, SQLAlchemy, graph provider, search/embedding engine, identity merge, or Context Intelligence imports |
| `waxprep.context` | Stage 34 request-scoped investigation planning, mandatory initial Notebook overview read, controlled read-capability execution, evidence selection and scope-bound continuation; consumes the explicitly composed Stage 37 federation extended by Stage 38 when an embedding provider is configured, plus source-owner resolution capabilities | Does not own source data, authentication, lifecycle policy, search execution/ranking, embeddings, teaching, or database adapters |
| `waxprep.teacher` | Stage 39 internal Teacher identity, provider-neutral generation and CI-to-Teacher turn coordination | No source or database access; not authenticated ingress, production approval, a Judge or a delivery channel; see [Stage 39](STAGE_39_TEACHER.md) |
| `waxprep.notebook` | Stage 35 open-vocabulary Notebook values, revisions, source references and separate curation port | No database/provider imports; direct statements require source-verifier support; Notebook writes are not planner tools |
| `waxprep.notebook_knowledge` | Stage 36 open-vocabulary Notebook knowledge-item references, evidence-bearing relationship claims, temporal context and separate curator port | No database/provider imports, automatic identity merge, truth oracle or planner write tools |
| `waxprep.embeddings` | Stage 38 provider-neutral embedding profile/vector/reference contracts and Notebook revision indexing/backfill orchestration | No provider SDK, SQLAlchemy, database engine, source text persistence, truth decision or universal model assumption; provider implementations are injected through composition |
| `waxprep.adapters.gateway_embedding` | Optional OpenAI-compatible embeddings HTTP adapter with lifecycle, bounded batches, role prefixes and response validation | Separate from text generation; no assumption every provider uses this wire format |
| `waxprep.retrieval.stage38` | Stage 38 semantic/hybrid coordination around the existing Stage 37 federation | No source-owner persistence, provider details, truth judgments, or independent source federation |
| `waxprep.database.embeddings` | PostgreSQL/pgvector implementation of scoped derived-vector persistence and exact similarity search | Infrastructure only; `authorized_transaction`, forced RLS, Notebook owner join; no source content copy and no approximate index without evaluation |
| `waxprep.retrieval` | Stage 37 provider-neutral bounded retrieval modes, metadata/temporal filters, historical ordering, evaluation metrics, hit/page values, source protocol, explicitly selected source federation and source-balanced reciprocal-rank interleaving; Stage 38 adds a coordinator that consumes the shared provider-neutral embedding port and composes semantic/hybrid candidates | No database/provider imports, source data ownership, truth judgments, or hard-coded vocabulary catalogue; rank fusion never compares source-local raw scores and source-owner IDs are only deduplicated when the source-system namespace also matches |
| `waxprep.context.notebook_sources` | Stage 35/36 source-owner verifiers for conversation-history evidence and Stage 33B assertion references | Scoped reads only through source-owned repositories; excerpt identity is not semantic truth |
| `waxprep.database` | PostgreSQL runtime and transaction scope; Stage 33 history, Stage 33B assertions/runs/outbox/entity candidates/edge adjacency, Stage 35 revisions, Stage 36 claims and Stage 38 owner-scoped pgvector representations; source-local retrieval projections | Infrastructure adapter only; trusted auth is external; protected operations use `authorized_transaction`; no external duplicate text corpus or cross-owner source data |
| `waxprep.config`, `waxprep.main`, `waxprep.middleware` | Validated settings and secrets, ASGI application entrypoint, request middleware | HTTP/application edge; composition owns assembly and middleware does not own domain work |
| `waxprep.errors`, `waxprep.observability`, `waxprep.secrets` | Shared error taxonomy/retry classification, telemetry/logging, secret handling and redaction | Cross-cutting primitives; use their subsystem contracts rather than duplicating policy |
| `waxprep.supplychain`, `waxprep.detector` | Dependency trust/security checks and source hardcoding detector | Engineering-time tooling, not tutoring runtime features |
| `waxprep.ci` | Inventory, workflow auditing, acceptance evidence and independent CI decision | Must remain independent of application packages |
| `waxprep.messaging`, `waxprep.services` | Reserved package boundaries with minimal placeholder structure | No message orchestration or product services are implemented |

For the model adapter specifically, the internal registry key identifies a software adapter, not an external model/deployment identity. The current registry is a registration/readiness seam, not a model catalogue or runtime routing system; selection remains in `CompositionRoot`. See [`MODEL_ADAPTER_ARCHITECTURE.md`](MODEL_ADAPTER_ARCHITECTURE.md).

The package names above are not a permanent catalogue of future features.
Add an abstraction or package only for a current requirement; see
[`ENGINEERING-STANDARDS.md`](ENGINEERING-STANDARDS.md) §4.

## Process entrypoints and handoffs

```text
ASGI process:       waxprep.main → composition → typed application graph
                                      └→ lifecycle owns startup/shutdown

Worker process:     waxprep.worker → worker composition bundle
                                      └→ lifecycle starts background runtime

Scheduler process:  waxprep.scheduler → scheduler composition bundle
                                      └→ lifecycle starts schedule store,
                                         background submission boundary,
                                         and scheduling poll loop

Scheduled work:     ScheduleManager → claim/lease/fence → BackgroundRuntime
                                      → validated job envelope → worker registry
```

These are separate process entrypoints, not one combined web application. The
scheduler records durable semantics only to the extent provided by its store
implementation. The default selection uses a volatile in-memory store in
development/test; outside those environments the normal selector requires a
factory whose store declares itself durable. Direct store and dependency-graph
overrides bypass that selector, and a declaration is not proof of real
durability. No built-in durable schedule store is supplied. A crash between
successful handoff and recording dispatch can cause resubmission. The current
in-memory store and dispatch path do not establish durable at-least-once
delivery across crashes or restarts; real guarantees depend on the store, broker
and recovery behavior. See
[`BACKGROUND_EXECUTION.md`](BACKGROUND_EXECUTION.md),
[`LIFECYCLE_OPERATIONS.md`](LIFECYCLE_OPERATIONS.md) and
[`SCHEDULING.md`](SCHEDULING.md).

## Dependency direction

Dependencies point toward stable contracts and primitives. The outer composition
and process entrypoints may assemble inner components; inner subsystems must not
reach back into entrypoints or the composition root. The relevant exact
prohibitions are the ones encoded in `.importlinter` and architecture tests—not
a general claim that every possible dependency direction is automatically
checked.

### Import Linter contracts

The configuration contains **13 active contracts** (IDs 1 and 3–14; ID 2 is an
explicitly disabled, unsupported contract definition and is not counted). The
configuration is the source of truth for the exact forbidden-import lists.

| Contract ID | Enforced boundary |
|---:|---|
| 1 | Core isolation from listed infrastructure and outer packages |
| 3–5 | Adapter isolation from the web edge, core, registries and other outer packages |
| 6 | Contract package isolation from listed application and infrastructure packages |
| 7–8 | Inner packages cannot import composition; composition cannot import the ASGI entrypoint |
| 9 | Background package cannot import composition or the ASGI entrypoint |
| 10–11 | Scheduling isolation from listed outer packages; scheduler entrypoint cannot import the ASGI application |
| 12 | CI acceptance tooling cannot import application layers |
| 13 | Application/domain capabilities (including `waxprep.teacher`) cannot import database providers |
| 14 | Teacher cannot import persistence, concrete adapters, composition or transport |

Contract 13 includes `waxprep.identity`, `waxprep.security`, `waxprep.storage`, `waxprep.notebook`, `waxprep.notebook_knowledge` and `waxprep.retrieval`, keeping identity, request-scope, object, Notebook, relationship-claim and retrieval contracts provider-neutral. Some architectural statements are also covered by focused tests or review rather
than Import Linter. Do not infer that an unlisted edge has been mechanically
prohibited. When a package boundary changes, update this document, `.importlinter`,
the relevant architecture tests and the documentation index together.

## Design constraints

- Composition is the production selection point. Registries resolve an already
  selected implementation; they are not global service locators.
- Lifecycle coordinates acquisition and release ordering. A release callback is
  registered after successful initialization; partially acquired resources need
  cleanup at their acquisition boundary. Cleanup is best-effort, and lifecycle
  reports do not by themselves establish external resource release.
- Contracts remain independent of concrete providers and product logic.
- Scheduling hands off typed work and does not absorb worker internals. Claims
  and fencing limit some concurrent ownership and stale finalization within
  the store implementation, but do not establish persistent fencing or
  exactly-once external effects; a crash can also cause redelivery.
- The in-memory schedule store is volatile. Do not describe it as durable.
- Fake adapters and empty package boundaries are test/foundation seams. Optional
  gateway adapter code is not evidence of a configured, approved or verified live
  provider or student-facing behaviour.
- CI acceptance validates evidence independently and never executes uploaded
  artifact contents.

## Verification

Run the executable architecture checks from the repository root:

```bash
make import-linter
uv run pytest tests/architecture -q
```

The full required check is `make check`; exact-commit GitHub acceptance remains
the final acceptance evidence. See [`CONTRIBUTING.md`](CONTRIBUTING.md) and
[`CI_ACCEPTANCE_POLICY.md`](CI_ACCEPTANCE_POLICY.md).

## Historical architecture

The original early-stage architecture proposals are preserved under
[`archive/`](archive/). They explain the system's evolution but are not current
instructions; this document and the executable contracts above supersede them.

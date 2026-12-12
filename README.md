# WaxPrep

WaxPrep is a Python engineering foundation for an AI tutoring product. Stages
01–20 provide lifecycle, composition, contracts, background execution and
scheduling. The construction roadmap's Phase 3 (Data Foundation) covers Stages
21–28: PostgreSQL connectivity, migrations, provider-neutral data access and
transactions; identity and security; owner-scoped object metadata; and a data-lifecycle
architecture boundary. Stage 28 sets no data-specific retention, correction or deletion
policy and implements no lifecycle mechanism. Phase 4 (Intelligence Infrastructure)
has begun with completed Stage 29, which adds a provider-neutral, typed model-interaction
boundary. A Stage 31 gateway adapter now implements an opt-in OpenAI-compatible
chat-completions protocol using separate Teacher-instructions, student-message, and
CI-context fields. The default remains a deterministic fake; no gateway credentials or
endpoint are configured, and no live inference capability is claimed. Stage 34's internal
CI service can invoke generic text generation only when explicitly called and dependencies
are composed; there is still no authenticated student-facing caller. Stage 33 provides
private original-text history with bounded reads plus owner-scoped metadata discovery and
source-record resolution. Stage 33B provides sourced relationship candidates, cursor-paged
cross-source comparisons, and cursor-paged model-mediated relevance. Stage 34 adds a
Notebook-first internal investigator with scope-bound slice continuations. Stage 35 adds an
initial owner-scoped, open-vocabulary Student Notebook foundation with evidence-backed
revisions, typed curation, forced RLS, source verification and Notebook-specific lifecycle.
Stage 36 adds evidence-linked Notebook knowledge claims and a bounded one-hop CI read.
Stage 37 adds provider-neutral lexical, exact-phrase, prefix and fuzzy-lexical federation across source-owned conversation records, 33B assertions, active Notebook revisions and Stage 36 claims; validated metadata/temporal filters, historical ordering, privacy-safe observability and evaluation accompany fused references resolved through source owners.
There is still no authenticated producer/ingress, production source population, durable
historical backfill worker/checkpoint, Stage 32 budget contract, Teacher, public CI endpoint,
or approved live student-data inference path. This is not a production student-memory flow.
Student-facing channels and durable schedule storage remain unimplemented.

**Construction roadmap disposition — Stage 30:** Keep Stage 30's number for historical
traceability, but mark it **Not required as a standalone subsystem**. The proposed model
catalogue, identity, capability, role and routing system was not implemented and is not
required; remove it from the active implementation tasks. Stage 30 itself is **not marked
complete**. Do not renumber Stage 31 or any later stage; keep
their numbers and scopes unchanged. See
[`docs/MODEL_ADAPTER_ARCHITECTURE.md`](docs/MODEL_ADAPTER_ARCHITECTURE.md).

**Status:** The original engineering-foundation implementation sequence is
Stages 01–20. Phase 3 (Data Foundation) covers Stages 21–28, including
connection, migration, data access, transactions, identity, security, object
metadata and data-lifecycle architecture. Phase 4 (Intelligence Infrastructure)
has begun with Stage 29's completed provider-neutral model-interaction boundary and
Stage 31's optional gateway adapter. The adapter requires explicit operator configuration
and has no production caller in the repository; the default remains a deterministic fake.
Stage 28 remains documentation-only and adds no data policies or execution mechanisms. Stage 33 adds private conversation-history persistence; Stage 33B now has source-versioned durable discovery runs, atomic checkpoints/publication, transactional outbox and Stage 19 worker contracts, evidence/support provenance, Stage 37 candidate integration, entity-match candidates, and bounded multi-hop graph paths, while keeping all candidates unverified by default. Its reconciled authority and genuine external gates are documented in `docs/STAGE_33B_SPECIFICATION.md`. Stage 34 composes a Notebook-first internal CI consumer with scope-bound continuation; Stage 35 adds the initial owner-scoped Student Notebook and typed curation boundary; Stage 36 adds Notebook-owned evidence-linked claims; Stage 37 adds owner-scoped PostgreSQL lexical/exact-phrase/prefix/fuzzy retrieval federated across conversation records, Stage 33B assertions, active Notebook revisions and Stage 36 claims, with validated filters, historical order and evaluation/telemetry. Stage 38 adds provider-neutral embedding contracts, owner-scoped pgvector storage and optional semantic/hybrid CI search over Notebook revisions; provider choice, reviewed relevance evaluation and production activation remain explicitly gated. See `docs/STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md`. There is still no authenticated production source producer, public route, approved production student data, lifecycle policy or live approved model flow. The separate behavioral-assurance programme is numbered Phases
1–10; those phases strengthen verification and are not construction stages. See
[Current implementation status](#current-implementation-status) for what exists
and what deliberately does not, and [`tests/README.md`](tests/README.md) for the
assurance programme's current test/CI evidence.

The full documentation index is [`docs/README.md`](docs/README.md). Working
agreement for contributors and coding agents: [`AGENTS.md`](AGENTS.md).

---

## Contents

- [Quick start](#quick-start)
- [Commands](#commands)
- [Branch protection](#branch-protection)
- [Current implementation status](#current-implementation-status)
- [Architecture](#architecture)
- [Deliberately not implemented](#deliberately-not-implemented)
- [Project layout](#project-layout)
- [Health endpoints](#health-endpoints)
- [Where to read next](#where-to-read-next)

---

## Quick start

Requires **Python 3.14** (`requires-python = ">=3.14,<3.15"` in
`pyproject.toml`; 3.15+ is not supported until dependencies resolve and CI
exercises it) and [uv](https://docs.astral.sh/uv/).

```bash
git clone https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN.git
cd WAXPREP-VERSION-UNKNOWN
uv sync --extra dev        # dev extra also installs the telemetry extra
cp .env.example .env       # optional; defaults work for development
```

Run the application:

```bash
uv run waxprep             # console script defined in pyproject.toml
# or run the canonical configured ASGI entrypoint
uv run python -m waxprep.main
```

Detailed setup for each environment: [`docs/ENVIRONMENT_SETUP.md`](docs/ENVIRONMENT_SETUP.md).

## Commands

Verified against `pyproject.toml` and `.github/workflows/quality-gate.yml`:

| Command | What it does |
|---|---|
| `make check` | The local quality gate: lint, format check, mypy, Import Linter, contract check, semgrep, lockfile check, supply-chain gate, CI workflow audit, documentation integrity, repository inventory, tests, coverage |
| `make docs-check` | Verify local Markdown links, docs-index completeness, and status-role consistency |
| `make impact BASE=<sha> HEAD=<sha>` | Phase 5 changed-file classification and conservative Python dependency-impact report; does not replace `make check` |
| `make test` | Full test suite |
| `make coverage` | Tests with coverage, enforcing `fail_under = 100` for line and branch coverage |
| `make lint` / `make format` | Ruff lint / format check |
| `make type` | Mypy strict |
| `make import-linter` | Architecture import contracts |
| `make contracts` | Contract schema and compatibility check |
| `make semgrep` | Security pattern scan |
| `make supply-chain` | Dependency and supply-chain gate |
| `make ci-audit` | CI workflow integrity audit |
| `make protection-check REPOSITORY=owner/name` | Verify live `main` protection matches the committed policy |
| `make protection-apply REPOSITORY=owner/name` | Apply the committed branch protection (needs admin token) |
| `make sbom` / `make trust` | CycloneDX SBOM / dependency trust report |
| `make vulture` / `make pyright` | Advisory dead-code / type checks |

`just` offers the same targets (`just check`). A `justfile` and a `Makefile`
exist; they run the same commands.

**`make check` is not identical to CI.** CI additionally runs a smoke test,
changed-code impact-aware exploration, and bounded repository-wide Mutmut and
Atheris campaigns on every branch push, PR update and manual run. It uploads
commit/run-bound evidence and makes an acceptance decision. Findings, incomplete
campaigns, stale reports or unexamined affected modules are shown explicitly;
exploration never replaces deterministic tests or full-source coverage. See
[`tests/README.md`](tests/README.md), [`docs/CI_OPERATIONS.md`](docs/CI_OPERATIONS.md),
and [`docs/CI_ACCEPTANCE_POLICY.md`](docs/CI_ACCEPTANCE_POLICY.md).

---

## Branch protection

Branch protection is operational repository configuration, not an architecture
feature. Its policy and commands are documented in [`docs/CONTRIBUTING.md`](docs/CONTRIBUTING.md#branch-protection-on-main) and [`docs/CI_OPERATIONS.md`](docs/CI_OPERATIONS.md#9-required-checks-in-branch-protection).

## Current implementation status

Verified against the code at this commit. Labels follow
[`docs/DOCUMENTATION_GOVERNANCE.md`](docs/DOCUMENTATION_GOVERNANCE.md).

| Capability | Status | Where |
|---|---|---|
| Configuration with `WAXPREP_` env prefix, validation, secrets as `SecretStr` | Implemented | `config.py`, `docs/CONFIGURATION_REFERENCE.md` |
| ASGI app, request-ID/correlation and observability middleware, exception handling | Implemented | `main.py`, `middleware/request_id.py`, `middleware/observability.py` |
| `TimingMiddleware` / `HeaderSanitizationMiddleware` in `middleware/base.py` | Pass-through prototypes only; not installed and do not measure or sanitize | `middleware/base.py` |
| Opaque WAX ID generation | Implemented with standard-library UUIDv7; parser remains backward-compatible with previous UUID versions | `id.py`, `docs/IDENTITY_AND_TENANCY.md` |
| Registry pattern with fake adapters | Implemented | `registries/`, `adapters/` |
| Model interaction boundary | Stage 29 typed, provider-neutral request/response port; Stage 31 adds an opt-in OpenAI-compatible gateway adapter; fake remains default; no production caller or configured live inference | `registries/model.py`, `contracts/models/model_interaction.py`, `adapters/fake_model.py`, `adapters/gateway_model.py`, `docs/STAGE_31_IMPLEMENTATION_REPORT.md` |
| Typed errors, category→HTTP mapping, bounded retry | Implemented | `errors/` |
| Structured JSON logging with pre-output redaction | Implemented | `observability/`, `docs/OBSERVABILITY_AND_LOGGING.md` |
| Secrets: provider-neutral boundary, metadata-only inventory, redaction | Implemented | `secrets/`, `docs/SECURITY_AND_SECRETS.md` |
| OpenTelemetry traces + OTLP metrics | Implemented, **optional extra** — degrades to no-op when absent | `observability/` |
| Application lifecycle: state machine, ordered init, rollback, shutdown, readiness | Implemented | `lifecycle/`, `docs/APPLICATION_LIFECYCLE.md` |
| Versioned contracts: immutable DTOs, envelopes, JSON Schema publication, compatibility | Implemented | `contracts/`, `docs/INTERNAL_COMMUNICATION_CONTRACTS.md` |
| Composition root: typed graph, adapter selection, overrides | Implemented | `composition/`, `docs/DEPENDENCY_INJECTION_AND_COMPOSITION.md` |
| Background execution: job registry, submission boundary, Taskiq adapter, worker entrypoint | Implemented, Taskiq behind **optional extra** | `background/`, `worker.py` |
| Scheduling: recurrence, occurrence identity, store seam, claim/lease, dispatch handoff, `waxprep-scheduler` | Implemented; **in-memory store is volatile**; no product schedules | `scheduling/`, `scheduler.py`, `docs/SCHEDULING.md` |
| CI quality gate with evidence-bound acceptance, exact-run artifacts and per-commit exploration lanes | Implemented | `.github/workflows/quality-gate.yml`, `docs/CI_ACCEPTANCE_POLICY.md`, `docs/CI_OPERATIONS.md` |
| Changed-code classification, reverse dependency impact and targeted exploration | Implemented in the blocking per-commit CI lane; affected modules outside the reviewed target matrix remain explicit | `waxprep.ci.cli impact`, `scripts/exploration_ci.py`, `docs/CHANGED_CODE_IMPACT.md` |
| Bounded repository-wide Mutmut and Atheris exploration | Implemented as required per-event CI evidence; bounded completion is not exhaustive | `scripts/exploration_ci.py`, `docs/CI_ACCEPTANCE_POLICY.md` |
| Supply-chain: pip-audit, SBOM, trust report, dependency review | Implemented | `supplychain/`, `docs/security/` |
| Product channel handlers (WhatsApp/Telegram) | **Not implemented** | — |
| Object storage | Stage 27 owner-scoped metadata and finalization control plane implemented; no byte provider, bucket, signed transfer or upload/download API selected | `storage.py`, `database/object_storage.py`, `docs/STAGE_27_OBJECT_STORAGE_SPEC.md` |
| Schema/migration management | One reviewed Alembic history; Stage 22 namespace, Stage 25 identity, Stage 27 object metadata/RLS, Stage 33 history/RLS, Stage 33B candidate/link plus durable-run/outbox/entity RLS, Stage 34 conversation index, Stage 35/36 Notebook/RLS, Stage 37 generated lexical projections/GIN indexes across four sources, and Stage 38 pgvector vectors, embedding-work outbox, immutable profile manifests and revision-cascaded vector deletion; Stage 27 available-object metadata CHECK repair is revision `38e000000000` | `migrations/`, `docs/DATABASE_MIGRATIONS.md` |
| Data-access boundary, identity, scoped authorization, sources, Notebook and retrieval | Stages 23–27, 33–38; no verified authentication path, production source producer/model caller, or selected object-byte provider | `docs/DATA_ACCESS.md`, `docs/DATA_TRANSACTIONS.md`, `docs/IDENTITY_AND_TENANCY.md`, `docs/DATA_SECURITY_AND_PRIVACY.md`, `docs/CONVERSATION_HISTORY.md`, `docs/RELATIONSHIP_DISCOVERY.md`, `docs/STAGE_35_STUDENT_NOTEBOOK.md`, `docs/STAGE_36_NOTEBOOK_KNOWLEDGE.md`, `docs/SEARCH_RETRIEVAL.md`, `docs/STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md` |
| Data lifecycle | Stage 28 architecture only; no retention periods, data-family classifications, deletion rules, or lifecycle execution features | `docs/DATA_LIFECYCLE_MANAGEMENT.md` |
| Conversation-history persistence | Stage 33 private text records, ordered append, bounded recent reads, owner-scoped metadata listing and exact source-record resolution; Stage 37 adds in-place lexical/fuzzy search and recorded-time filtered federation; no authenticated producer, channel, public route, source-event idempotency/retry, or production records | `docs/CONVERSATION_HISTORY.md`, `docs/SEARCH_RETRIEVAL.md` |
| Relationship discovery | Stage 33B versioned assertion/evidence provenance, durable staged runs, bounded resumable comparison, outbox/Stage 19 interfaces, Stage 37 candidate generation, entity-match candidates and bounded owner-scoped graph paths; outputs remain unverified until separately assessed | `docs/STAGE_33B_SPECIFICATION.md` |
| Context Intelligence | Notebook-first bounded investigator with read-only source tools and scope-bound serializable continuation; per-slice limits remain operational safeguards and full-history completeness is not guaranteed in one slice | `docs/STAGE_34_CONTEXT_INTELLIGENCE.md` |
| Student Notebook | Initial owner-scoped open-vocabulary overview, entries, revisions, provenance, CAS/idempotent writes, Notebook-only archive/delete and Stage 36 evidence-linked claims; no production producer or durable historical semantic-index backfill/checkpoint worker | `docs/STAGE_35_STUDENT_NOTEBOOK.md`, `docs/STAGE_36_NOTEBOOK_KNOWLEDGE.md`, `docs/STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md` |
| Search and retrieval | Stage 37 provides bounded lexical/exact-phrase/prefix/fuzzy federation over four source-owned PostgreSQL datasets; Stage 38 adds optional semantic/hybrid ranking over active Notebook revisions only. Metadata/temporal filters, historical keyset order, owner resolution, privacy-safe telemetry and judged-qrel evaluation remain defined at their respective source/mode boundaries; no external text corpus is copied | `docs/SEARCH_RETRIEVAL.md`, `docs/STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md` |
| Context investigation/orchestration | Initial Stage 34 controller continues across bounded slices using owner/tenant-bound cursors; no public student route, production authentication, Stage 32 budget, Teacher or live student-data flow | `docs/STAGE_34_CONTEXT_INTELLIGENCE.md` |
| Tutor/Teacher behavior and response delivery | Internal Stage 39 Teacher/coordinator; authenticated student-facing delivery is **not implemented** | [Stage 39](docs/STAGE_39_TEACHER.md) |
| Scheduler dashboard or HTTP administration API | **Not implemented** | — |

## Architecture

Each subject has one authoritative document. This section is a summary and a
map, not the authority.

**Verified boundaries** (enforced by Import Linter — 12 active contracts in
`.importlinter`):

| Package | Owns | Must not become |
|---|---|---|
| `composition/` | The composition root: builds the typed dependency graph, selects concrete adapters, contributes jobs and schedules | A service locator; a second composition root |
| `lifecycle/` | Ordered initialisation, rollback, readiness transitions, shutdown, resource release | An implementation selector |
| `contracts/` | Versioned message and model contracts at subsystem boundaries | A place for business logic |
| `background/` | Job execution: registry, submission, Taskiq adapter, worker entrypoint | A scheduler |
| `scheduling/` | *When* to run: recurrence, occurrence identity, store seam, dispatch handoff | A job executor |
| `identity.py`, `security.py`, `conversation_history.py`, `relationship_discovery*.py`, `context/`, `database/` and root `migrations/` | Provider-neutral scope; Stage 34 investigation; Stage 33B versioned provenance, durable run/outbox interfaces and bounded graph | Scope values do not authenticate; no verified producer/public route/live student-data model flow; lifecycle never runs migrations |
| `registries/` | Lookup of selected adapters | The decision of which adapter to use |
| `core/` | Pure logic and protocols | Infrastructure imports |
| `adapters/` | Concrete implementations behind registry protocols | Composition decisions |

The intended dependency direction is outer → inner. Import Linter and focused
tests enforce specific listed edges; they do not claim to forbid every possible
reverse dependency. The full boundary map and exact contract scope:

[`docs/ARCHITECTURE_BOUNDARIES.md`](docs/ARCHITECTURE_BOUNDARIES.md).

### Composition and lifecycle are separate

- **Composition** assembles the dependency graph and chooses implementations.
- **Lifecycle** initialises components in dependency order, rolls back on
  failure, transitions readiness, shuts down and releases resources.

Neither owns the other. Startup order and readiness transitions:
[`docs/LIFECYCLE_OPERATIONS.md`](docs/LIFECYCLE_OPERATIONS.md).

## Deliberately not implemented

Listing these is part of the documentation contract — a reader must be able to
tell what does not exist:

- ❌ WhatsApp and Telegram handlers
- ✅ Database migration framework, Stage 25 identity, Stage 26 scoped authorization and Stage 27 object metadata/RLS control plane; ❌ selected object-byte provider, signed transfers, authenticated student upload flow and production role provisioning
- ❌ A durable PostgreSQL-backed schedule store; Stage 20's only shipped store remains volatile/in-memory
- ❌ Tutor logic and the intelligence layer
- ❌ A production model caller, configured gateway account/endpoint, or working student-facing inference flow; Stage 31 supplies an opt-in adapter implementation but the default remains fake and no live gateway has been verified
- ❌ An authenticated conversation producer, public history endpoint, or production conversation records; Stage 33 provides a private persistence contract/adapter, schema, and bounded exact retrieval only
- ✅ Initial internal Stage 34 Notebook-first bounded investigator with serializable continuation; ❌ authenticated student ingress, production source producer, Stage 32 token-budget integration, Teacher, or student-facing context flow
- ✅ Initial internal Stage 35 owner-scoped Notebook foundation; ❌ durable historical backfill/checkpoint worker, live student memory producer, deployment role provisioning, production privacy approval, or completed 100-session benchmark/evaluation suite
- ❌ Message router and student-facing channel manager
- ❌ Scheduler dashboard, HTTP administration API, workflow engine
- ❌ Cost-control / budgeting, hosting management
- ❌ Production deployment manifests
- ❌ Stage 28 lifecycle policies, automated expiration/deletion, archival, backup or restore machinery

Prometheus is not used; telemetry is OpenTelemetry behind an optional extra.

## Project layout

```text
src/waxprep/
├── main.py            # FastAPI app, health endpoints, lifespan wiring
├── scheduler.py       # Independent scheduler process entrypoint
├── worker.py          # Independent worker process entrypoint
├── config.py          # Settings (WAXPREP_ env prefix, SecretStr secrets)
├── id.py              # Opaque standard-library UUIDv7 WAX IDs
├── identity.py        # Provider-neutral principal, tenant and identity contracts
├── composition/       # Composition root: typed graph, adapter selection, bundles
├── lifecycle/         # State machine, supervisor, ordered init/rollback/shutdown
├── contracts/         # Versioned DTOs, envelopes, schemas, compatibility
├── registries/        # Adapter lookup (channel, model, tool)
├── adapters/          # Fake adapter implementations (prove the architecture)
├── background/        # Job execution: registry, submission, Taskiq adapter
├── scheduling/        # Recurrence, occurrence identity, store seam, dispatch
├── database/          # Optional PostgreSQL runtime, source-owner persistence, lexical retrieval and pgvector adapters
├── retrieval/         # Provider-neutral bounded retrieval contracts, source federation and Stage 38 hybrid coordination
├── embeddings.py      # Stage 38 provider-neutral profiles, vectors and Notebook indexing contracts
├── context/           # Internal bounded Context Intelligence investigation and source capabilities
├── storage.py         # Provider-neutral object metadata values and byte-provider contract
├── conversation_history.py # Provider-neutral original-text history values and persistence contract
├── observability/     # Logging, telemetry, metrics
├── secrets/           # Secret boundary, inventory, redaction
├── errors/            # Typed taxonomy, HTTP mapping, retry
├── middleware/        # Request ID, correlation, exception handling
├── supplychain/       # SBOM, trust report, dependency policy
├── ci/                # Acceptance engine, evidence, workflow audit
└── detector/          # Hardcoding detection
```

`services/`, `core/` and `messaging/` remain boundary placeholders; `context/` has the initial internal Stage 34 investigation capability, with no student-facing caller. `composition/` — not `services/` — is the composition root.

## Health endpoints

| Endpoint | Meaning |
|---|---|
| `GET /health/liveness` | The process is alive. Always `200` while running. |
| `GET /health/readiness` | Mandatory initialisation is complete and the app will accept work. Returns `503` with a bounded `reason` when not ready. |

Readiness reasons are a closed, documented vocabulary
(`lifecycle_not_ready`, `registries_not_initialized`,
`configuration_not_loaded`, `channel_registry_not_initialized`,
`model_registry_not_initialized`, `tool_registry_not_initialized`).
Operational meaning of each: [`docs/OPERATIONS_RUNBOOK.md`](docs/OPERATIONS_RUNBOOK.md).

## Where to read next

| Need | Document |
|---|---|
| Everything, indexed | [`docs/README.md`](docs/README.md) |
| Rules for agents and contributors | [`AGENTS.md`](AGENTS.md) |
| Engineering rules | [`docs/ENGINEERING-STANDARDS.md`](docs/ENGINEERING-STANDARDS.md) |
| Package boundaries | [`docs/ARCHITECTURE_BOUNDARIES.md`](docs/ARCHITECTURE_BOUNDARIES.md) |
| Setup, branch, test, PR workflow | [`docs/CONTRIBUTING.md`](docs/CONTRIBUTING.md) |
| Test layout and CI categories | [`tests/README.md`](tests/README.md) |
| Settings catalogue | [`docs/CONFIGURATION_REFERENCE.md`](docs/CONFIGURATION_REFERENCE.md) |
| Stage 21 database decision and connection runtime | [`docs/DATABASE_ARCHITECTURE.md`](docs/DATABASE_ARCHITECTURE.md) |
| Stage 22 schema ownership, Alembic migration/versioning, execution and rollback policy | [`docs/DATABASE_MIGRATIONS.md`](docs/DATABASE_MIGRATIONS.md) |
| Stage 24 transaction scope, isolation limits and integrity testing | [`docs/DATA_TRANSACTIONS.md`](docs/DATA_TRANSACTIONS.md) |
| Stage 25 identity, external subject mapping, tenant membership and access checks | [`docs/IDENTITY_AND_TENANCY.md`](docs/IDENTITY_AND_TENANCY.md) |
| Stage 26 request authorization scope, RLS/security test limits and privacy engineering | [`docs/DATA_SECURITY_AND_PRIVACY.md`](docs/DATA_SECURITY_AND_PRIVACY.md) |
| Stage 28 lifecycle architecture boundaries; no policy values or execution mechanisms | [`docs/DATA_LIFECYCLE_MANAGEMENT.md`](docs/DATA_LIFECYCLE_MANAGEMENT.md) |
| Stage 33 private conversation-history boundary and current data contract | [`docs/CONVERSATION_HISTORY.md`](docs/CONVERSATION_HISTORY.md) |
| Stage 33B relationship-candidate discovery boundary and research | [`docs/RELATIONSHIP_DISCOVERY.md`](docs/RELATIONSHIP_DISCOVERY.md) |
| Stage 34 Context Intelligence contracts, tools, bounded investigations and limitations | [`docs/STAGE_34_CONTEXT_INTELLIGENCE.md`](docs/STAGE_34_CONTEXT_INTELLIGENCE.md) |
| Stage 35 Student Notebook domain, provenance, access, lifecycle, and known gaps | [`docs/STAGE_35_STUDENT_NOTEBOOK.md`](docs/STAGE_35_STUDENT_NOTEBOOK.md) |
| Stage 36 Notebook knowledge claims | [`docs/STAGE_36_NOTEBOOK_KNOWLEDGE.md`](docs/STAGE_36_NOTEBOOK_KNOWLEDGE.md) |
| Stage 37 current retrieval contract and implementation boundaries | [`docs/SEARCH_RETRIEVAL.md`](docs/SEARCH_RETRIEVAL.md) |
| Stage 38 semantic retrieval, provider profiles, storage and acceptance gates | [`docs/STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md`](docs/STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md) |
| Stage 29 typed model interaction boundary and its implementation limits | [`docs/STAGE_29_IMPLEMENTATION_REPORT.md`](docs/STAGE_29_IMPLEMENTATION_REPORT.md) |
| Current model-adapter composition boundary; no model catalogue or routing subsystem | [`docs/MODEL_ADAPTER_ARCHITECTURE.md`](docs/MODEL_ADAPTER_ARCHITECTURE.md) |
| Approved Stage 27 object-storage specification and provider-selection gates | [`docs/STAGE_27_OBJECT_STORAGE_SPEC.md`](docs/STAGE_27_OBJECT_STORAGE_SPEC.md) |
| Scheduling contract | [`docs/SCHEDULING.md`](docs/SCHEDULING.md) |
| Background execution | [`docs/BACKGROUND_EXECUTION.md`](docs/BACKGROUND_EXECUTION.md) |
| Lifecycle | [`docs/LIFECYCLE_OPERATIONS.md`](docs/LIFECYCLE_OPERATIONS.md) |
| Operations | [`docs/OPERATIONS_RUNBOOK.md`](docs/OPERATIONS_RUNBOOK.md) |
| CI and acceptance | [`docs/CI_ACCEPTANCE_POLICY.md`](docs/CI_ACCEPTANCE_POLICY.md) |

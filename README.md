# WaxPrep

WaxPrep is a Python engineering foundation for an AI tutoring product. The
foundation — lifecycle, composition, contracts, background execution and
time-based scheduling — is implemented and verified. The tutoring product
itself (channel handlers, database, tutor logic, model orchestration) is **not**
implemented.

**Status:** foundation, Stages 01–20. See
[Current implementation status](#current-implementation-status) for what exists
and what deliberately does not.

The full documentation index is [`docs/README.md`](docs/README.md). Working
agreement for contributors and coding agents: [`AGENTS.md`](AGENTS.md).

---

## Contents

- [Quick start](#quick-start)
- [Commands](#commands)
- [Branch protection on `main`](#branch-protection-on-main)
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
# or
uv run uvicorn waxprep.main:app --host 0.0.0.0 --port 8000
```

Detailed setup for each environment: [`docs/ENVIRONMENT_SETUP.md`](docs/ENVIRONMENT_SETUP.md).

## Commands

Verified against `pyproject.toml` and `.github/workflows/quality-gate.yml`:

| Command | What it does |
|---|---|
| `make check` | The local quality gate: lint, format check, mypy, Import Linter, contract check, semgrep, lockfile check, supply-chain gate, CI workflow audit, tests, coverage |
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

## Branch protection on `main`

This repository is maintained by **one person**. The protection below is
deliberately tuned for that: it stops the dangerous things without pretending
there is a second reviewer to approve them.

### What is enforced

| Setting | Value | Why |
|---|---|---|
| Required status check | **`CI Acceptance — Independent Evidence Verification`** | That one job verifies the evidence of every other job, so requiring it is equivalent to requiring the whole gate. |
| Required approvals | **0** | There is no second person to approve. |
| Force pushes | **Blocked** | Published history on `main` cannot be rewritten. |
| Branch deletion | **Blocked** | `main` cannot disappear. |
| Enforce on admins | **Off** | Escape hatch. See "If you must push directly" below. |
| Strict / up-to-date branch | **Off** | The gate already runs on the PR head; strict would re-run everything after every merge. |

### The one thing that will stop you pushing

If you see an error like this:

```
remote: error: GH006: Protected branch update failed for refs/heads/main.
remote: error: Required status check "CI Acceptance — Independent Evidence Verification" is expected.
```

it means an update to `main` arrived without a successful `CI Acceptance` run
for that commit, and the writer was **not** an admin — a collaborator pushing
a branch, a bot, or a merge attempt before CI finished. Nothing is broken:
either wait for the check, or push as the admin (see below).

### How to push — the normal path

Open a pull request. CI runs automatically on the PR; when
`CI Acceptance` turns green, merge.

```bash
git switch -c my-change
# ... edit ...
git add -A && git commit -m "feat: my change"
git push -u origin my-change
gh pr create --base main --head my-change --fill
# wait for CI, then:
gh pr merge --merge --delete-branch
```

Merging through GitHub creates the merge commit **on the server**, so the
required check applies to the PR head — this is why the normal path is not
blocked by the required check.

### If you must push directly (emergency)

`enforce_admins` is **off**, and that is what makes this workable for one
person: an admin is exempt from the required-check gate. You — or anyone
holding your access token — can therefore push straight to `main` when you
genuinely need to. Force-push and deletion stay blocked regardless.

If a direct push is rejected anyway (for example because GitHub decided the
commit's check had not run), you have three options:

1. **Preferred — re-run the gate, then push.** Run the acceptance workflow on
   the commit you are pushing, and let it finish green.
2. **Change the policy deliberately.** Edit
   [`.github/branch-protection.json`](.github/branch-protection.json) and apply
   it (below). The change is visible in review, which is the point.
3. **Temporarily remove the requirement** via GitHub → *Settings → Branches →
   `main` → Edit*. Put it back afterwards — `protection --check` will tell you
   if you forgot.

### The policy is a file, so drift is visible

Intended protection lives in [`.github/branch-protection.json`](.github/branch-protection.json).
Changes to it go through review like any other change.

```bash
# Verify the live settings match the committed policy (read-only):
uv run python -m waxprep.ci.cli protection \
  --repository <owner>/<repo>

# Show the exact request body without sending it:
uv run python -m waxprep.ci.cli protection \
  --repository <owner>/<repo> --apply --dry-run

# Apply the committed policy (needs a token with admin on the repo):
uv run python -m waxprep.ci.cli protection \
  --repository <owner>/<repo> --apply
```

`protection` with no `--apply` is the check: it exits `1` and prints `DRIFT:`
lines when anything differs from the policy. It never reads a token itself —
`gh` owns the credential.

### Who can push with the maintainer token

Anyone who possesses the repository's access token (a fine-grained PAT with
**Administration: write** on this repository) can push to `main` in any way the
settings above allow — because `enforce_admins` is off. That is intentional:
the token is the maintainer's authority. Treat it like a password, and note its
expiry date. If that token leaks, rotate it before anything else; protection
settings do not help against a stolen admin token.

---

## Current implementation status

Verified against the code at this commit. Labels follow
[`docs/DOCUMENTATION_GOVERNANCE.md`](docs/DOCUMENTATION_GOVERNANCE.md).

| Capability | Status | Where |
|---|---|---|
| Configuration with `WAXPREP_` env prefix, validation, secrets as `SecretStr` | Implemented | `config.py`, `docs/CONFIGURATION_REFERENCE.md` |
| ASGI app, middleware, correlation IDs, exception handling | Implemented | `main.py`, `middleware/` |
| UUIDv7 identity | Implemented | `id.py` |
| Registry pattern with fake adapters | Implemented | `registries/`, `adapters/` |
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
| Database, migrations, durable adapters | **Not implemented** | — |
| Tutor logic, model orchestration, tool execution | **Not implemented** | — |
| Scheduler dashboard or HTTP administration API | **Not implemented** | — |

## Architecture

Each subject has one authoritative document. This section is a summary and a
map, not the authority.

**Verified boundaries** (enforced by Import Linter — 10 contracts in
`.importlinter`):

| Package | Owns | Must not become |
|---|---|---|
| `composition/` | The composition root: builds the typed dependency graph, selects concrete adapters, contributes jobs and schedules | A service locator; a second composition root |
| `lifecycle/` | Ordered initialisation, rollback, readiness transitions, shutdown, resource release | An implementation selector |
| `contracts/` | Versioned message and model contracts at subsystem boundaries | A place for business logic |
| `background/` | Job execution: registry, submission, Taskiq adapter, worker entrypoint | A scheduler |
| `scheduling/` | *When* to run: recurrence, occurrence identity, store seam, dispatch handoff | A job executor |
| `registries/` | Lookup of selected adapters | The decision of which adapter to use |
| `core/` | Pure logic and protocols | Infrastructure imports |
| `adapters/` | Concrete implementations behind registry protocols | Composition decisions |

Dependency direction is outer → inner and is never reversed. The full boundary
map, the Import Linter contract names and the diagram:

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
- ❌ Database schema, migrations, PostgreSQL/Redis configuration
- ❌ Tutor logic and the intelligence layer
- ❌ Model orchestrator and tool executor
- ❌ Message router and student context manager
- ❌ A durable production schedule store (the store protocol exists; the only
  shipped implementation is in-memory and volatile)
- ❌ Scheduler dashboard, HTTP administration API, workflow engine
- ❌ Cost-control / budgeting, hosting management
- ❌ Production deployment manifests

Prometheus is not used; telemetry is OpenTelemetry behind an optional extra.

## Project layout

```text
src/waxprep/
├── main.py            # FastAPI app, health endpoints, lifespan wiring
├── scheduler.py       # Independent scheduler process entrypoint
├── worker.py          # Independent worker process entrypoint
├── config.py          # Settings (WAXPREP_ env prefix, SecretStr secrets)
├── id.py              # UUIDv7 identity
├── composition/       # Composition root: typed graph, adapter selection, bundles
├── lifecycle/         # State machine, supervisor, ordered init/rollback/shutdown
├── contracts/         # Versioned DTOs, envelopes, schemas, compatibility
├── registries/        # Adapter lookup (channel, model, tool)
├── adapters/          # Fake adapter implementations (prove the architecture)
├── background/        # Job execution: registry, submission, Taskiq adapter
├── scheduling/        # Recurrence, occurrence identity, store seam, dispatch
├── observability/     # Logging, telemetry, metrics
├── secrets/           # Secret boundary, inventory, redaction
├── errors/            # Typed taxonomy, HTTP mapping, retry
├── middleware/        # Request ID, correlation, exception handling
├── supplychain/       # SBOM, trust report, dependency policy
├── ci/                # Acceptance engine, evidence, workflow audit
└── detector/          # Hardcoding detection
```

`services/`, `core/`, `messaging/` and `context/` exist as boundary placeholders
and hold no product implementation. `composition/` — not `services/` — is the
composition root.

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
| Scheduling contract | [`docs/SCHEDULING.md`](docs/SCHEDULING.md) |
| Background execution | [`docs/BACKGROUND_EXECUTION.md`](docs/BACKGROUND_EXECUTION.md) |
| Lifecycle | [`docs/LIFECYCLE_OPERATIONS.md`](docs/LIFECYCLE_OPERATIONS.md) |
| Operations | [`docs/OPERATIONS_RUNBOOK.md`](docs/OPERATIONS_RUNBOOK.md) |
| CI and acceptance | [`docs/CI_ACCEPTANCE_POLICY.md`](docs/CI_ACCEPTANCE_POLICY.md) |

# Engineering Standards — WaxPrep

**Status:** Active — authoritative engineering rules
**Version:** 2.0
**Last updated:** 2026-11-29

> **Philosophy.** Standards are guardrails, not bureaucracy. The goal is
> readable, consistent, safe code that stays flexible as real channels, context
> and teaching logic arrive later.

> **Land, not house.** We are building land, not a finished house with
> pre-built rooms. Unrelated components must not become tightly coupled. Clear
> boundaries protect flexibility.

This document owns the mandatory engineering rules. It is referenced by
[`AGENTS.md`](../AGENTS.md), [`docs/CONTRIBUTING.md`](CONTRIBUTING.md) and
[`docs/PR_REVIEW_CHECKLIST.md`](PR_REVIEW_CHECKLIST.md); those documents link
here rather than restating these rules.

---

## Contents

1. [Purpose, authority and applicability](#1-purpose-authority-and-applicability)
2. [Mandatory versus advisory language](#2-mandatory-versus-advisory-language)
3. [Scope and stage discipline](#3-scope-and-stage-discipline)
4. [Open-world extensibility philosophy](#4-open-world-extensibility-philosophy)
5. [Architecture and dependency direction](#5-architecture-and-dependency-direction)
6. [Composition and lifecycle responsibilities](#6-composition-and-lifecycle-responsibilities)
7. [Contracts and compatibility](#7-contracts-and-compatibility)
8. [Configuration and secrets](#8-configuration-and-secrets)
9. [Error handling and cancellation](#9-error-handling-and-cancellation)
10. [Logging and observability](#10-logging-and-observability)
11. [Async, concurrency and resource ownership](#11-async-concurrency-and-resource-ownership)
12. [Testing and regression protection](#12-testing-and-regression-protection)
13. [Security and dependency management](#13-security-and-dependency-management)
14. [Documentation and comments](#14-documentation-and-comments)
15. [CI and quality-gate acceptance](#15-ci-and-quality-gate-acceptance)
16. [Pull request and review expectations](#16-pull-request-and-review-expectations)
17. [Exceptions to standards](#17-exceptions-to-standards)
18. [Mandatory rules — quick reference](#mandatory-rules--quick-reference)

---

## 1. Purpose, authority and applicability

These rules apply to every change in `src/`, `tests/`, `contracts/`,
`.github/`, `security/` and `docs/`.

When a rule here disagrees with another document, this document wins for
engineering practice; [`docs/ARCHITECTURE_BOUNDARIES.md`](ARCHITECTURE_BOUNDARIES.md)
wins for package boundaries; [`docs/DOCUMENTATION_GOVERNANCE.md`](DOCUMENTATION_GOVERNANCE.md)
wins for documentation ownership. The precedence order is recorded in
`DOCUMENTATION_GOVERNANCE.md`.

## 2. Mandatory versus advisory language

| Word | Meaning |
|---|---|
| **Must / Never** | Mandatory. A PR that violates it is rejected. |
| **Should** | Default. Deviate only with a stated reason in the PR. |
| **May / Prefer** | Advisory. Reviewer judgement. |

The quality gate is mandatory and blocking. A passing gate does not by itself
make a change acceptable — see §15.

## 3. Scope and stage discipline

**Scope rule.** Work only within the assigned stage or task. Do not implement
adjacent or future-stage capabilities without explicit approval. Design the
current stage so that legitimate future extension remains possible, but do not
implement those future capabilities now.

Practically:

- The assigned task, issue or stage brief is the scope boundary.
- If you find an unrelated defect, record it separately with evidence. Do not
  fix it inside an unrelated change.
- Do not add a dashboard, cost-control or budgeting system, hosting
  administration, tutor behaviour, messaging integration, workflow engine or
  any other future product capability unless it is explicitly assigned.
- Never mark a feature implemented because a protocol, interface, registry or
  placeholder exists.

## 4. Open-world extensibility philosophy

WaxPrep must not assume the currently known implementations are the only ones
that will ever exist. Potentially extensible dimensions include model
providers, messaging channels, adapters, tools, job handlers, recurrence
strategies, storage implementations, telemetry exporters, secret sources and
external integrations.

**This does not mean every dimension gets a registry today.** A dimension earns
an abstraction when the current requirement needs one.

### 4.1 The pattern, when a seam is required

1. Define the smallest stable contract the current consumer needs.
2. Keep core logic dependent on the contract, not a vendor or concrete class.
3. Put concrete selection and assembly in the composition boundary
   (`src/waxprep/composition/`).
4. Register implementations through the existing registry or composition
   mechanism, not a new one.
5. Validate duplicate names, invalid registrations and missing required
   implementations according to the real contract.
6. Test the default implementation **and** at least one alternative when the
   extension is a genuinely supported capability.
7. Document how to add an implementation without editing unrelated core logic.
8. Avoid runtime discovery or plugin loading unless the current requirement
   needs it.

### 4.2 Anti-patterns

Never:

- hardcode a list of all future providers in core logic;
- scatter `if provider == "x"` branches through the application;
- create a registry for a single private helper with no extension requirement;
- build a generic plugin framework before real plugin consumers exist;
- create abstract base classes that merely mirror one implementation;
- make every class configurable for hypothetical future use;
- add unused extension hooks;
- implement future providers just to prove extensibility;
- use dynamic imports or reflection where explicit composition is simpler;
- add a second registry when an existing one owns the same responsibility.

### 4.3 Finite contracts are allowed

**Finite-state rule.** Open-world extensibility does not prohibit finite enums
or state machines. A bounded lifecycle state machine, a fixed severity set, a
protocol version, or a closed set of internal execution states may correctly use
enums or explicit branches. Do not confuse an inherently finite state model with
an extensible catalogue of providers or strategies — and do not make a closed
enum stand in for an extensible provider/strategy catalogue.

### 4.4 No speculative abstraction

**No speculative abstraction rule.** Every abstraction must have a present
responsibility, a real consumer, or a requirement in the assigned stage.
"Might be useful later" alone is not sufficient justification.

Before adding an abstraction, registry, protocol, dependency, background
process, configuration switch or framework, answer:

- What current requirement needs it?
- Which current component consumes it?
- What concrete behaviour does it enable or protect?
- Why is the existing architecture insufficient?
- What tests demonstrate its value?
- What complexity does it add?

If you cannot answer these, do not add it.

## 5. Architecture and dependency direction

The composition root is `src/waxprep/composition/` — **not** `services/`.
`services/`, `core/`, `messaging/` and `context/` are boundary placeholders with
no product implementation.

### 5.1 Actual package ownership

| Package | Responsibility | May import from | Must not import from |
|---|---|---|---|
| `core/` | Pure logic and protocols | standard library | any `waxprep.*` infrastructure, FastAPI, SDKs |
| `registries/` | Lookup of selected adapters | its own base, typing | concrete adapters, composition, background, scheduling |
| `adapters/` | Concrete implementations | registry protocols (structural), SDKs | registry internals, composition, background, scheduling |
| `contracts/` | Versioned boundary contracts | stdlib, Pydantic | composition, lifecycle, background, scheduling |
| `composition/` | Composition root, typed graph, bundles | most packages, by design | must not be imported by inner packages |
| `lifecycle/` | Init/rollback/readiness/shutdown | contracts, errors, observability | composition, background, scheduling |
| `background/` | Job execution, submission, Taskiq adapter | contracts, lifecycle, errors, registries | scheduling |
| `scheduling/` | Recurrence, occurrence identity, store seam, dispatch | contracts, lifecycle, errors, observability, background (handoff) | background internal execution |
| `main.py` | ASGI app assembly | FastAPI, config, composition, lifecycle, middleware | `core/` internals |

The rules above are summarised from the Import Linter contracts. The
authoritative map, the contract names and the diagram are in
[`docs/ARCHITECTURE_BOUNDARIES.md`](ARCHITECTURE_BOUNDARIES.md); the contracts
themselves are executable in `.importlinter` (11 active contracts, IDs 1 and 3–12; ID 2 is explicitly disabled).

A conceptual layer diagram such as `interfaces → infrastructure → application →
domain` is **not** the actual package layout and must never be presented as if it
were. When a conceptual model is useful, label it conceptual and map it to the
real packages in the same table.

### 5.2 Dependency direction

Dependency direction is outer → inner and is never reversed. A package that
needs something from a package that may not import it must receive it through
composition (constructor injection), not by importing it.

## 6. Composition and lifecycle responsibilities

**Composition rule.** Concrete implementation selection and dependency-graph
assembly belong in the composition boundary. Lifecycle orchestration owns
ordered initialisation, rollback, readiness transitions, shutdown and resource
release. Do not collapse these responsibilities or create a second composition
root.

| Concern | Owner | Must not |
|---|---|---|
| Which concrete adapter is used | `composition/` | be decided by `registries/` or a service locator |
| Graph construction, lifetimes, overrides | `composition/` | initialise resources itself |
| Ordered init, rollback, readiness, shutdown | `lifecycle/` | select implementations |
| Adapter lookup at runtime | `registries/` | know which adapter was chosen or why |

There is exactly one composition root. `register_defaults()` exists on the
registries for tests and legacy convenience; it is **not** the production
startup path. Production selection goes through
`CompositionRoot` → `AdapterSelection`, and `src/waxprep/composition/application.py`
registers the selected adapters by their own names.

## 7. Contracts and compatibility

**Contract rule.** Prefer explicit, typed contracts at subsystem boundaries.
Preserve compatibility deliberately. Changes to contracts require tests and
documentation of their impact.

- Contracts live in `src/waxprep/contracts/` and are immutable Pydantic models.
- Contract identity and compatibility classes are defined in code and explained
  in [`docs/CONTRACT_EVOLUTION.md`](CONTRACT_EVOLUTION.md).
- JSON Schema publications under `contracts/schemas/` are generated; CI checks
  for drift and baseline compatibility. Do not hand-edit generated schemas.
- A backwards-incompatible change requires a compatibility decision recorded in
  `contracts/compatibility-decisions.toml` and a test that proves the boundary.

## 8. Configuration and secrets

- All settings are typed and validated at load; the catalogue is
  [`docs/CONFIGURATION_REFERENCE.md`](CONFIGURATION_REFERENCE.md). Do not
  maintain a second settings list.
- Environment variables use the `WAXPREP_` prefix.
- Secrets are `SecretStr` and must never be logged, serialised, printed or
  placed in fixtures, examples or error messages. The redaction layer runs
  *before* output; do not rely on it as the only control.
- Defaults must be safe for development and must fail closed for anything that
  would be unsafe in production (for example, volatile storage where durability
  is required).
- Never add a credential or endpoint for an integration that is not implemented.

## 9. Error handling and cancellation

- Use the typed taxonomy in `src/waxprep/errors/`; do not raise bare
  `Exception` where a category exists.
- The category→HTTP mapping is a public contract
  ([`docs/ERROR_HANDLING.md`](ERROR_HANDLING.md)). Do not add a new HTTP status
  for an existing category without updating that document and its tests.
- Retries are bounded, jittered and cancellation-aware. Never write an unbounded
  retry loop.
- Every `await` in a shutdown or cleanup path must remain cancellation-aware.
  Do not swallow `CancelledError`.
- A `# noqa: BLE001`-style broad catch is acceptable only with a comment stating
  why the failure must not escape.

## 10. Logging and observability

- One logging contract (`configure_logging`), fixed UTC/JSON schema. Do not add
  a second logging configuration path.
- Never log secrets or personal data. Redaction is defence in depth, not the
  primary control.
- Correlation and trace identifiers propagate through middleware; do not
  regenerate them mid-request.
- Metric labels must be low-cardinality. Use route *templates*, never raw paths
  or identifiers, as label values.
- Telemetry is OpenTelemetry behind an optional extra and degrades to a no-op
  when absent. Exporter failures must never break a request (fail-open for
  export, fail-closed for correctness).

## 11. Async, concurrency and resource ownership

- A resource is owned by exactly one component, which is responsible for
  releasing it. The lifecycle `AsyncExitStack` releases in reverse order.
- Do not spawn a background task without an owner that will await or cancel it.
  Unowned tasks are a defect.
- Blocking work must not run on the event loop.
- Shared mutable state across concurrent schedulers or workers must be protected
  by the store contract (atomic claim, compare-and-swap), not by an in-process
  lock presented as a distributed guarantee.

## 12. Testing and regression protection

**Testing rule.** Tests must prove behaviour and important failure modes, not
merely object construction or happy-path existence. Add regression coverage for
defects. Do not weaken assertions or delete meaningful tests to obtain a passing
gate.

- Test categories and directories are described in `tests/README.md`.
- Coverage is measured with branch tracking enabled and enforced at
  `fail_under = 100` for both line and branch coverage. A new guard clause needs
  a test for each outcome; do not lower the threshold.
- A structurally unreachable branch (for example a defensive `hasattr` on a node
  that always has the attribute) may be marked `# pragma: no branch` **only**
  with an adjacent comment explaining why it cannot be exercised. Never use the
  pragma to silence a reachable, untested branch.
- Regression tests live in `tests/regression/` and name the bug they guard.
- Architecture rules are tested in `tests/architecture/` and also enforced by
  Import Linter. Do not weaken either to make a change pass.
- Prefer real code paths. Mock only at true I/O boundaries, and state why.

## 13. Security and dependency management

- No secrets, tokens, credentials, private keys or real user data in the
  repository, ever — including tests, fixtures, docs and screenshots.
- New dependencies require justification, a licence compatible with the project
  policy, and a passing supply-chain gate.
- pip-audit runs without blanket ignores. Vulnerability exceptions are scoped
  per advisory, package and version in
  `security/dependency-policy/vulnerability-exceptions.toml` and expire.
- Do not add a dependency to avoid writing a small amount of standard-library
  code.

## 14. Documentation and comments

**Documentation rule.** Documentation and code-side explanations are part of the
change. Update affected documentation in the same PR, or explain why there is no
documentation impact.

- Module docstrings describe current responsibility, not the stage that created
  the module.
- Comments explain *why*, not *what*. Remove comments that describe removed
  behaviour or obsolete ownership.
- The rules for truth labels, update triggers and source docstrings are in
  [`docs/DOCUMENTATION_GOVERNANCE.md`](DOCUMENTATION_GOVERNANCE.md).

### Naming and file conventions

These are the concrete conventions the rules above rely on:

| Element | Convention | Example |
|---|---|---|
| Packages & modules | `snake_case` | `core/`, `protocols.py`, `request_id.py` |
| Classes | `PascalCase` | `BaseRegistry`, `FakeChannelAdapter` |
| Functions & variables | `snake_case` | `get_context`, `correlation_id` |
| Constants | `UPPER_SNAKE_CASE` | `MAX_RETRY_COUNT`, `DEFAULT_TIMEOUT` |
| Protocols | Clear noun or `XxxAdapter` | `ChannelAdapter`, `ContextProvider` |

Never name packages after learner categories, academic levels, subjects or
ability groups. Name them after architectural roles.

Keep `__init__.py` thin: state the boundary, re-export the public API, and say
what the package allows and disallows.

## 15. CI and quality-gate acceptance

**Acceptance rule.** Local checks are useful but do not replace final CI
acceptance. The exact commit proposed for merge must satisfy the existing
required evidence and acceptance process.

- `make check` runs the local gate. It is **not** identical to CI: CI also runs
  a smoke test, generates and uploads evidence, and makes an acceptance decision
  bound to the exact commit.
- Acceptance is decided by `ci-acceptance` from evidence bound to
  `github.sha` — not from a green summary. See
  [`docs/CI_ACCEPTANCE_POLICY.md`](CI_ACCEPTANCE_POLICY.md).
- Never weaken, skip, downgrade or rename a blocking check to obtain green.

## 16. Pull request and review expectations

- Keep a PR coherent and reviewable. Separate broad documentation restructuring
  from implementation changes where practical.
- Use the repository PR template
  (`.github/pull_request_template.md`) including the documentation-impact
  section.
- A reviewer checks the whole diff, not only the main implementation file, and
  verifies the documentation-impact statement.
- The operational checklist is
  [`docs/PR_REVIEW_CHECKLIST.md`](PR_REVIEW_CHECKLIST.md).

## 17. Exceptions to standards

A standard may be deviated from only when all of these hold:

1. There is a concrete technical reason.
2. The deviation is stated in the PR description.
3. The alternative is documented where the code lives.
4. The reviewer explicitly accepts it.

"The gate made me do it" and "it was faster" are not reasons. Never satisfy a
standard by disabling it.

## Mandatory rules — quick reference

These ten rules are the ones most often cited in review. Each is expanded above.

1. **Scope** — only the assigned stage or task; no unrequested future capability.
2. **Open-world** — do not encode today's implementations as a permanent closed universe when the requirement needs extension; use the existing seam and registry.
3. **No speculative abstraction** — every abstraction has a present responsibility and a real consumer.
4. **Finite state** — enums and state machines are valid for genuinely bounded contracts; do not use a closed enum as an extensible catalogue.
5. **Composition** — selection and graph assembly in `composition/`; ordered init, rollback, readiness and release in `lifecycle/`; no second root.
6. **Contracts** — explicit, typed boundaries; deliberate compatibility; tests and documented impact for changes.
7. **Testing** — prove behaviour and failure modes; add regression coverage; never weaken a gate.
8. **Documentation** — documentation is part of the change; update it in the same PR or explain why none is affected.
9. **Acceptance** — the exact final commit must pass the existing CI acceptance.
10. **Explicit exclusion** — no dashboard, cost control, hosting administration, tutor behaviour, messaging integration, workflow engine or other future capability unless explicitly assigned.

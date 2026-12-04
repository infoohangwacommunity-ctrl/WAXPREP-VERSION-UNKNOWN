# Model Adapter Architecture Decision

**Status:** Active — authoritative for model-adapter selection and Stage 30 boundaries  
**Owner:** Generic model-adapter registration, composition ownership, and exclusions from model catalogues/routing  
**Decision date:** 2026-12-04

## Decision

WaxPrep will **not implement Stage 30 as a model catalogue, model-identity system, capability registry, model-role system, or routing engine**. Those features have no identified application consumer or operational requirement in the current repository, and the user approved not building that design.

Keep the existing `ModelAdapter`, `ModelRegistry`, and generic adapter registration/name mechanism. The composition root selects the concrete adapter; the registry remains an implementation-registration mechanism, not the authority that chooses an adapter. The internal registration key and `ModelAdapter.name` identify a software adapter implementation only. They must not be treated as an external provider model ID, deployment ID, model version, model capability, or application role.

This decision **does not mark Stage 30 as completed**. Its construction-roadmap disposition is:

| Stage | Status |
|---|---|
| 30 | **Not required as a standalone subsystem.** The proposed catalogue/routing work is removed from the active implementation tasks; the number is retained for historical traceability. No Stage 30 capability is claimed as implemented. |
| 31 and later | Keep their existing numbers and scopes; do not renumber or shift their work because Stage 30 is not a standalone implementation requirement. |

The review of the proposed standalone Stage 30 scope is closed; the stage is not marked complete. Any future roadmap change requires its own explicit review.

## Current repository evidence

Verified against canonical `main` at `8fe01c2434329d44a0cb5eeb3cdd3ca3262b4fa0`:

- `CompositionRoot._select_adapters()` supplies one selected `ModelAdapter` through `AdapterSelection` (currently the deterministic fake by default).
- Application startup registers the selected adapter under its generic `.name` in `ModelRegistry`.
- The model registry is not currently used to invoke a model: there is no production `ModelRegistry.get()` call and no call to `AdapterSelection.model.generate()` in application source. The registry is included in application state and checked by readiness; registration names are included in startup logging.
- `ModelAdapter.generate` and the typed Stage 29 request/response values define a local invocation seam. They do not provide inference, a production caller, or external communication.

Accordingly, retaining the existing registry preserves the already-approved composition shape, but it must not be described as a working runtime model-dispatch system. Readiness proves local composition/registration state only; it does not probe an external service or prove inference works.

## Responsibility boundaries

- **Composition** selects and supplies the concrete adapter.
- **`ModelRegistry`** registers and looks up internal adapter implementations. It does not select, rank, classify or route models.
- **`ModelAdapter`** remains the provider-neutral, typed in-process invocation port established by Stage 29.
- **An external communication adapter**, if later approved for a real consumer, owns protocol translation, external request/response validation, and translation of external failures to WaxPrep errors. Its lifecycle follows the existing lifecycle architecture.
  An external API may require a selector for a resource or deployment; its meaning and source belong to that adapter's later reviewed configuration contract. That selector is not a WaxPrep model identity and does not create a routing policy.
- **Deployment-specific values**, if a chosen external interface actually requires them, are configuration for that adapter and must follow the existing validated configuration and secret-handling rules. They do not imply a repository-owned catalogue or a routing policy.

## Explicit exclusions

This decision does not authorize:

- a model/vendor/deployment catalogue, internal model entities, capability matching, model roles, rankings, classifiers, or automatic/difficulty-based routing;
- multiple destinations, fallback, failover, retries, or model selection policies;
- a model-provider SDK, endpoint, credentials, deployment setting, external adapter, or live inference;
- changing the existing registry, readiness, or composition behavior beyond the narrow terminology clarification recorded alongside this decision;
- token/context budgeting, tutoring or context-intelligence behavior, tool execution, conversation persistence, or streaming.

A future real product consumer and an actually selected external interface are prerequisites to designing any external adapter behavior. The adapter contract, configuration, errors, security, lifecycle, observability, testing and acceptance criteria must be specified in that later task before implementation. No provider or deployment choice is made here.

## Why this fits the current architecture

The repository's architecture assigns implementation selection to `CompositionRoot` and lookup of selected implementations to registries. A provider-independent local port already exists. An internal model catalogue or routing layer would duplicate selection and add policy without a present consumer. Conversely, an external protocol may require its own target selector; that is a transport/configuration fact to handle within a future approved adapter, not a reason to invent a separate application model-identity subsystem.

This decision keeps those concepts separate and applies the repository's open-world rule proportionately: preserve the existing generic seam, but add no speculative catalogue, registry, routing engine, settings, dependency, or provider integration.

## Revisit trigger

Reopen this decision only when a concrete production caller and a real operational requirement demonstrate that the current composition-selected adapter cannot meet the requirement. State the caller, required behavior, operational owner, and failure/security/lifecycle constraints. Do not infer a need for catalogues or routing merely from the existence of a service-side model or deployment selector.

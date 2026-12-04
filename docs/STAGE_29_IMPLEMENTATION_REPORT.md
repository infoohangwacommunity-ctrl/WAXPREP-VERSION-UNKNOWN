# Stage 29 — Model Interaction Boundary Implementation Report

**Status:** Historical — implementation evidence  
**Specification:** [`STAGE_29_MODEL_GATEWAY_SPECIFICATION.md`](STAGE_29_MODEL_GATEWAY_SPECIFICATION.md)  
**Implementation snapshot:** PR #54; final head and merge commit are recorded by the repository metadata  
**Scope:** Local provider-neutral `ModelAdapter` request/response contract only

## 1. Outcome

Implemented the approved Stage 29 typed invocation port. The existing `ModelAdapter` is the single application boundary; no separate pass-through `ModelGateway` service was added because the repository has no production caller or gateway-owned policy. The default composition continues to select the deterministic fake.

The change does **not** add AI inference, an application caller, a public API, an external service client, model selection/routing, external wire translation, token accounting, conversation persistence, tutoring behavior or streaming.

## 2. Implemented contract

- `ModelInteractionRequest` is a frozen, strict `ContractModel` with one non-empty, UTF-8-encodable `text` value.
- `ModelInteractionResponse` is a frozen, strict `ContractModel` with one non-empty, UTF-8-encodable `text` value and a required completion outcome.
- `ModelCompletion` has exactly `completed` and `incomplete` values.
- Empty text and lone surrogate values are rejected; whitespace-only text is accepted as specified. No arbitrary maximum text length is introduced.
- The local call is not serialized. No message envelope, JSON Schema, published schema version, manifest item, or compatibility baseline was added.
- `ModelAdapter.generate` now accepts the typed request and returns the typed response. `ModelRegistry` rejects non-async `generate` functions, uninspectable signatures, and methods that do not accept exactly one required positional request argument. Registration remains atomic on validation failure.
- `FakeModelAdapter` returns deterministic placeholder text with `completed`; it remains a fake, not an inference implementation.

## 3. Error, cancellation, composition and privacy

The registry does not wrap adapter exceptions or catch `asyncio.CancelledError`; errors and cancellation propagate unchanged. No retry, timeout setting, client resource or telemetry instrument was added. Composition and lifecycle ownership remain with the existing `CompositionRoot`, `AdapterSelection`, registry initialization and lifecycle system. No interaction text is logged or added to telemetry.

## 4. Verification evidence

Local verification before PR submission:

- Combined Stage 29 contract, registry, fake, composition, architecture, and registry-property selection: 444 passed.
- Focused model-contract/model-registry selection: 100% statement and branch coverage for `model_interaction.py` and `registries/model.py`.
- Ruff on all changed Python files: passed.
- Documentation integrity: passed for 79 Markdown files; local links, index entries, and status roles verified.
- Full local suite: 2,188 passed, 7 skipped and 9 xfailed; 39 failed in this sandbox. Thirty-seven failures require the `git` executable, which is unavailable here. Two process/network integration tests could not communicate in this environment. These are unrelated repository-wide test-environment failures; hosted exact-head CI is required before acceptance.
- Hosted exact-head checks: the required hosted CI and independent acceptance results are listed on the implementation PR.

A fake and hermetic tests establish contract and boundary behavior only. They do not prove a live model service, model quality, external protocol conformance, billing behavior or deployment readiness.

## 5. Follow-on boundaries

A later product task must identify a real application consumer and its actual needs before expanding these semantics. Routing remains the responsibility of Stage 30; external communication adapters remain Stage 31; token/context budgeting remains Stage 32; streaming remains Stage 49. Any future serialized contract requires a concrete approved consumer and the established Stage 17 contract publication/evolution process.


### Later successor-stage decision (2026-12-04)

The follow-on sentence above records the Stage 29-era roadmap assignment. The later approved architecture decision rejects implementing a model catalogue, roles, capability registry or routing subsystem as Stage 30, while retaining the existing generic adapter registry. See [`MODEL_ADAPTER_ARCHITECTURE.md`](MODEL_ADAPTER_ARCHITECTURE.md); it does not change what Stage 29 implemented.

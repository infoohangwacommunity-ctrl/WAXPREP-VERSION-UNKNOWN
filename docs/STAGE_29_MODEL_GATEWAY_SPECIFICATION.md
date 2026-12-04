# Stage 29 — Model Gateway Implementation Specification

**Status:** Active — approved Stage 29 implementation specification  
**Owner:** Model interaction boundary and contract semantics  
**Basis:** Accepted research in [`reviews/2026-12-04-stage-29-model-gateway-research.md`](reviews/2026-12-04-stage-29-model-gateway-research.md)  
**Repository snapshot reviewed:** `21e5a7af6d57d18706cb05cd0bfc23d8589e4c08`  
**Approval:** The user explicitly approved this specification on 2026-12-04. Approval authorizes only the Stage 29 scope in §8 and acceptance criteria in §9; it does not authorize later stages or external-service integration.

> **Successor-stage note (2026-12-04):** This approved specification remains authoritative for Stage 29. Its §3.3 suggestion that Stage 30 might own model identities, capability assignment, selection and routing is superseded by [`MODEL_ADAPTER_ARCHITECTURE.md`](MODEL_ADAPTER_ARCHITECTURE.md). No such Stage 30 subsystem is approved or required by this decision.

> **Scope boundary:** This specification authorizes only the source-code and test changes in §8. It does not authorize routing, external communication, or any excluded capability. No such implementation is included in this document change.

## 1. Purpose and approval record

This specification defines the smallest useful, provider-neutral application boundary for a future model interaction, without selecting a service, adding routing, building external communication, or inventing a gateway façade that only forwards a call.

**Approval recorded:** The user approved this contract and scope on 2026-12-04. This authorizes only the Stage 29 work in §8; it does not authorize later stages or any external-service integration.

## 2. Current repository facts

Verified against the snapshot above:

- `src/waxprep/registries/model.py` defines `ModelAdapter` with `name` and `async generate(prompt: str) -> str`. `ModelRegistry` validates and registers adapters; its production selection is not the selection authority.
- `src/waxprep/adapters/fake_model.py` returns deterministic placeholder text. It is not inference.
- `src/waxprep/composition/root.py`, `composition/bundles.py` and `composition/application.py` select and register the fake through the existing composition and lifecycle architecture. `ApplicationDependencies.adapters.model` already carries the selected model implementation.
- A repository-wide source scan found no production caller of `ModelAdapter.generate`, no current model-invocation use case, no provider SDK/configuration, and no real model implementation. Readiness checks registry initialization; that is not a model invocation.
- `docs/INTERNAL_COMMUNICATION_CONTRACTS.md` says typed local calls do not need a redundant message envelope. `docs/CONTRACT_EVOLUTION.md` governs serialized/published contract versions and schema baselines. These obligations apply when a boundary is actually serialized or independently versioned; they do not automatically make every local Python protocol a published JSON contract.
- `docs/ERROR_HANDLING.md`, `docs/DEPENDENCY_INJECTION_AND_COMPOSITION.md`, `docs/APPLICATION_LIFECYCLE.md` and `docs/OBSERVABILITY_AND_LOGGING.md` already own errors/retries, composition, resource lifecycle and telemetry respectively.

These facts constrain the design: Stage 29 cannot honestly claim to deliver a user-facing tutor or working AI inference. Its concrete output is a tested internal contract seam, not a production model service.

## 3. Approved architectural decisions

### 3.1 The actual first caller

**There is no actual application caller in the repository today.** Do not invent a Tutor, Context Intelligence, Judge, Notebook, chat-history or HTTP request path merely to demonstrate a gateway.

The initial consumer for Stage 29 is therefore limited to contract conformance tests and the existing fake implementation. A later product component must become the first production caller through its own approved task. That task must state what it needs from the interaction and may require a reviewed contract revision before the component is implemented.

This is an explicit limitation, not a deferred implementation hidden behind a fake end-to-end claim.

### 3.2 No forwarding service or duplicate protocol

Do **not** add a `ModelGateway` service class that receives a request and immediately forwards it unchanged to `ModelAdapter`; there is no current consumer or routing, policy, resource, transformation or other gateway-owned behavior to justify that second hop.

For this stage, evolve the existing `ModelAdapter` protocol into the **single provider-neutral application invocation port**. The Stage 29 “gateway” is that typed port and its contract semantics—not a separate network service, class, registry, wrapper, or dependency-injection mechanism. The existing selected implementation is supplied through `CompositionRoot` as it is today. Callers, when they exist, receive the typed port through normal composition and do not look up adapters from a global or registry.

Keep the `ModelRegistry` and composition ownership as currently designed. Do not add a second `ModelGateway` Protocol alongside `ModelAdapter`. If a later real consumer requires a distinct coordinator with meaningful policy or orchestration, record that requirement and revise the architecture before introducing one.

### 3.3 Delegation seam and later-stage integration

The sole invocation seam is the typed `ModelAdapter` protocol:

- Stage 29 defines its WaxPrep-owned request/response meaning and updates the fake to satisfy it.
- Stage 30 may later own model identity, capability assignment, selection and routing; it can supply a selected implementation through the existing composition mechanism. Routing does not enter this Stage 29 contract.
- Stage 31 may later implement external communication adapters against the approved Stage 29 port. Wire formats, SDK objects, credentials and service-specific errors stay inside those adapters.
- No call in Stage 29 invokes a registry by model name, selects an external service, or creates a provider client.

This direct-port approach avoids a pass-through service now while leaving a stable injection seam for a future actual consumer.

## 4. Approved first interaction semantics

Because no product caller exists, the Stage 29 contract is deliberately a **conformance-level, one-shot text interaction**, not a tutoring or conversation contract:

- `ModelInteractionRequest` carries one non-empty UTF-8 text input in `text`. It has no role list, instruction precedence, history, attachments, tools, model identifier, capability list, token budget, sampling controls or implementation-specific extension fields.
- `ModelInteractionResponse` carries one non-empty UTF-8 text output in `text` and a required `completion` outcome. `ModelCompletion` has exactly the values `completed` and `incomplete`; a consumer must not mistake truncated/interrupted output for completed output.
- The common contract makes no guarantee about educational quality, factual correctness, safety suitability, refusal classification, citations, multimodal content, a particular number of internal generation steps, or token/cost usage.
- Request and response text must be UTF-8 encodable; invalid Unicode scalar data is rejected. Empty input or output is invalid. Whitespace-only text is not specially rejected by this contract.
- If an implementation cannot truthfully produce the supported result semantics, it must raise a typed WaxPrep failure rather than silently discard requested meaning or return success-shaped empty/incomplete content.
- The fake may return a deterministic completed response for valid requests. Its behavior is clearly test/development-only and must never be described as AI inference.

Do not expand the approved contract based only on hypothetical future modalities or capabilities. A later real consumer that needs different semantics requires a separately reviewed contract revision.

### Validation and representation

Implement `ModelInteractionRequest`, `ModelInteractionResponse` and `ModelCompletion` as immutable, strictly typed Python values using the existing Stage 17 `ContractModel` conventions for strict field types, immutability and unknown-field rejection. Apply no arbitrary text-size or timeout limits in this stage.

The local Python invocation does **not** imply JSON serialization. No message envelope is added to ordinary in-process calls. **JSON Schema generation, published schema files, manifest entries and compatibility-baseline changes are not Stage 29 requirements unless the approved design introduces a serialized, persisted, queued, cross-process or independently versioned contract.** If such a boundary becomes necessary, stop and revise the spec to identify the concrete consumer and apply Stage 17/contract-evolution policy.

## 5. Failure, cancellation, retry and resources

- The model port returns only a valid response or raises a WaxPrep error according to the existing Stage 15 taxonomy. Do not create a second model-specific error taxonomy without evidence that the current taxonomy cannot express a real failure.
- External adapters, if introduced in Stage 31, own translation from external exceptions, HTTP codes, headers and malformed wire payloads into safe WaxPrep failures. No SDK exception, credential, raw body or untrusted external message may escape the adapter boundary.
- Do not map external credential failure to the end user's authentication/authorization. The owning Stage 31 spec must establish the appropriate classification and cause handling.
- Cancellation propagates unchanged through the port. A resource-owning implementation performs cleanup in `finally`. No component converts caller cancellation into a success value, ordinary provider rejection, or retry.
- No Stage 29 timeout setting or deadline is introduced: there is no caller SLA or network client. A real transport deadline belongs to the relevant caller/adapter boundary and needs concrete workload evidence in its own approved scope. A timeout must never be represented as proof that the external operation was not processed.
- No automatic retry, fallback, replay or retry wrapper is introduced. The repository retry helper remains opt-in and retry decisions remain tied to a real call site's operation semantics. The accepted research documents the duplicate-processing and duplicate-usage risk.
- The Stage 29 port and fake own no network client or other acquired resource, so they add no lifecycle component. Any later external client is owned by its Stage 31 implementation under the existing Stage 16 lifecycle.

## 6. Composition, observability and security

- Reuse `AdapterSelection.model`, `CompositionRoot`, the existing model registry lifecycle and typed dependency bundles. Update types only as required by the approved interface change.
- Keep a single composition root. No service locator, second registry, dynamic plugin loading, public HTTP API, standalone process or new deployment assumption.
- Do not add request/response content to logs, traces, metric attributes or exception context. Keep prompt/input, output, user identifiers and credentials out of telemetry. No new telemetry instrument is needed for a contract with no production caller.
- Do not add external service names, model catalogues, endpoints, credentials, SDKs or vendor-specific structures to the Stage 29 source contract.

## 7. Required tests and evidence

All Stage 29 tests are hermetic; they require no paid account, external network or real inference service.

1. Contract tests: valid request/response construction; strict typing; immutability; unknown-field rejection; invalid/empty request behavior as approved; and distinction between completed and incomplete response.
2. Fake conformance tests: deterministic behavior; satisfies the exact typed port; clearly remains a fake; no inference or network behavior.
3. Port/registry tests: protocol registration validation accurately checks the revised callable interface; duplicate registration behavior remains unchanged; invalid registrations fail without partially mutating the registry.
4. Composition tests: existing root selects and supplies the fake; no second selector, gateway wrapper, registry lookup in application components, or global dependency locator is added.
5. Failure tests: WaxPrep errors propagate without leaking raw content; `asyncio.CancelledError` propagates and is not caught/retried; no implicit retries or timeout configuration are added.
6. Architecture/static checks: no external SDK or HTTP dependency enters Stage 29, no forbidden import boundary is crossed, and no request/response content is added to telemetry.
7. Documentation checks: current docs describe only the implemented local boundary and fake limitation; active-document index and status roles remain correct.
8. Run all mandatory repository quality gates on the exact PR head. Report local vs hosted evidence separately; do not imply that a fake proves real inference or provider conformance.

### JSON Schema acceptance gate

Do not require a schema artifact merely because a Python contract type exists. Only run schema generation/check/baseline compatibility for this change if an explicitly approved serialization or publication boundary is part of the final scope. If so, the PR must explain the concrete consumer, wire boundary and compatibility promise and must follow Stage 17's schema/versioning rules.

## 8. Approved implementation scope

In-scope:

- Replace the current string-to-string `ModelAdapter.generate` annotation with `async generate(request: ModelInteractionRequest) -> ModelInteractionResponse`.
- Add immutable `ModelInteractionRequest(text: str)`, `ModelInteractionResponse(text: str, completion: ModelCompletion)`, and `ModelCompletion` values `completed` / `incomplete`, as specified in §4.
- Update `FakeModelAdapter`, `ModelRegistry` validation and existing composition typing/tests to conform without adding a forwarding service.
- Add hermetic conformance and regression tests in §7.
- Update the existing authoritative model/contract/composition documentation and index as needed; keep documentation aligned with this approved specification.

Out of scope:

- Any gateway service/wrapper, application caller, endpoint, HTTP proxy or microservice.
- Model identities, hardcoded catalogues, capabilities, route selection, role assignment or routing policy (Stage 30).
- External SDKs, API clients, credentials, provider-specific contracts, wire translation or live inference (Stage 31).
- Token estimates, context windows, budget allocation, usage-based cost accounting (Stage 32 or later as roadmap directs).
- Conversation persistence, retrieval, user/student identity or personalization.
- Tutor, Teacher Engine, Context Intelligence, Judge, Notebook or learning behavior.
- Tool/function calling, structured-output modes, multimodal interactions, streaming or incremental response delivery (Stage 49).
- Automatic retries, fallback, rate-limit scheduling, queues, persistence, deployments, hosting, databases or storage changes.
- JSON Schema publication, contract manifest/baseline edits, unless the serialization gate above is explicitly approved.
- Product-level latency/SLO values or arbitrary global input limits.

## 9. Acceptance criteria

The Stage 29 implementation can be accepted only if the approved spec is followed and all of the following hold:

- A single typed provider-neutral `ModelAdapter` invocation port replaces the current string-only signature; there is no duplicate `ModelGateway` protocol or pass-through service.
- The approved one-shot text request/response semantics are explicit, validated and tested, including completion vs incomplete output.
- Existing fake adapter and composition remain the only implementation path in this stage; no real inference claim, external dependency, catalogue, route or credential is introduced.
- Existing composition/lifecycle/error/telemetry ownership remains authoritative; cancellation propagates, no automatic retry is added and no user/model content leaks to telemetry.
- JSON Schema and compatibility baselines are untouched for a local-only call boundary; if serialization is approved, the concrete contract consumer and Stage 17 evidence are present.
- Stage 30 routing and Stage 31 communication concerns remain absent, and the seam for their later implementation is documented.
- All hermetic tests and exact-head mandatory CI acceptance pass.
- The implementation PR is evaluated against this explicitly approved specification; implementation changes remain limited to its scope.

## 10. Approved decisions and change control

The user approved this specification on 2026-12-04, including the following decisions:

- No production caller exists, so Stage 29 adds no application caller or pass-through service.
- `ModelAdapter` remains the one invocation port, with the approved text request/response types and `completed`/`incomplete` outcome.
- The contract is local-only; schema publication is not required absent an explicitly approved serialized boundary.
- Stage 29 owns typed error propagation and caller cancellation behavior, but no timeout configuration or automatic retry.
- Stage 30 routing, Stage 31 external communication, and all exclusions in §8 remain outside this implementation.

If implementation evidence shows a criterion cannot be met safely or consistently, stop and request a specification revision before expanding scope.

## 11. Research review evidence

The PR description carries the primary source references needed to reproduce the external-format, error, streaming and retry comparisons. Those named sources and service-specific links are intentionally kept out of repository documentation. They are evidence of differing external semantics, not recommendations, implementation dependencies or a service choice.

# Stage 29 Model Gateway — Research and Architecture Assessment

**Status:** Review (non-authoritative) — research deliverable, not an approved implementation specification  
**Research date:** 2026-12-04  
**Repository snapshot:** `1c3532d5da0f7f84866672e87ee3bdc4e730bbcb` (current `main` when checked)  
**Task authority:** Updated repository file `the task`, which says Stage 29 is research-first and that implementation is not yet approved

> **Decision gate:** This report records evidence and recommendations only. The current task explicitly withholds approval to implement. It adds no source code, contract model, schema, endpoint, configuration, external-service integration or lifecycle change. A Stage 29 specification and implementation scope must be approved before coding.

## 1. Executive finding

WaxPrep has a small `ModelAdapter` protocol, a deterministic `FakeModelAdapter`, a `ModelRegistry`, and explicit composition that selects the fake. It has **no model gateway service, no real inference integration, and no request path that invokes a model**. The current protocol (`generate(prompt: str) -> str`) is a placeholder boundary, not a complete contract for real model interactions.

Research supports a provider-neutral, typed, one-shot request/response boundary, but it does **not** support copying any one external API shape or designing a universal representation of every present and future model capability. Message-oriented, response-oriented, and candidate-and-content-part interfaces disagree on input roles and blocks, output item structure, completion reasons, usage accounting, streaming events, and error/retry semantics. A request/response contract should therefore express only WaxPrep-owned meaning and reject unsupported semantics explicitly; external wire objects must remain inside Stage 31 adapters.

The current evidence is not enough to freeze a detailed message/content/metadata schema: WaxPrep has no real gateway consumer, selected interaction use case, external adapter, or routing model yet. The safe next step is to review and approve a narrow Stage 29 specification that identifies the first supported interaction and its semantics. Do not jump directly from this research task to production code.

## 2. Repository inspection

Inspected the live `main` tree at the SHA above, including:

- `src/waxprep/registries/model.py`: `ModelAdapter` exposes `name` and `async generate(prompt: str) -> str`; `ModelRegistry` checks those attributes and registers by name.
- `src/waxprep/adapters/fake_model.py`: `FakeModelAdapter` returns deterministic placeholder text. It is explicitly not an inference capability.
- `src/waxprep/composition/bundles.py` and `src/waxprep/composition/root.py`: `AdapterSelection` includes one selected model adapter; `CompositionRoot` owns implementation selection and registers adapters. This is the existing composition boundary.
- `src/waxprep/contracts/interfaces.py`, `contracts/models/base.py`, `docs/INTERNAL_COMMUNICATION_CONTRACTS.md`, and `docs/CONTRACT_EVOLUTION.md`: typed request/response protocols and strict, frozen, versioned contracts already exist. Local calls do not need a message envelope; published/serialized contracts use the established version/schema machinery.
- `src/waxprep/errors/taxonomy.py`, `errors/retry.py`, `docs/ERROR_HANDLING.md`: shared failure taxonomy and bounded retry helper exist. Retry is opt-in because repeating a particular operation may not be safe; cancellation is not retryable.
- `docs/DEPENDENCY_INJECTION_AND_COMPOSITION.md`: there is one explicit composition root, no external service client in application components, no plugin discovery and no second DI mechanism.
- `docs/OBSERVABILITY_AND_LOGGING.md`: existing logs and telemetry have a fixed owner. Prompts, model output, credentials and request/response bodies are excluded from ordinary telemetry by default.
- `pyproject.toml`: the project targets Python `>=3.14,<3.15`; asyncio cancellation behavior is relevant to any future async call boundary.

There are no model request/response contract models, no service that calls `ModelAdapter.generate`, no external SDK dependency, no external-service configuration, no ModelGateway lifecycle resource, and no current tests proving an end-to-end model invocation. A fake response and a registry registration are not evidence of an implemented AI capability.

## 3. Findings from primary technical sources

Official primary API references for several different interaction styles were consulted on the research date. The neutral descriptions below preserve the observed technical differences without naming external model providers; no implementation-specific URLs are reproduced in this repository document. These examples are **not** recommendations or a selection for WaxPrep.

| Source | Observed API fact | Architectural implication |
|---|---|---|
| Response-oriented API reference and streaming events | Responses are structured output-item collections, with multiple content/item kinds and a large event vocabulary for streaming; an API-level successful HTTP response is not itself a single text field | Do not model the application contract as an unqualified external response object or assume `str` fully represents a response |
| Message-oriented API and streaming documentation | A response is a message with content blocks, usage and stop information; SSE has message-start, content-block start/delta/stop, message delta/stop, ping and error events. Stream errors may arrive after HTTP 200; new event types may be added | Completion, partial output, errors and stream event semantics cannot be treated as interchangeable with other interfaces; streaming should remain a separately owned future contract |
| Candidate-and-content-part generation API reference | Responses may contain multiple candidates, content parts, prompt/candidate safety information, finish reasons, model version and usage metadata; standard and streaming methods are distinct | A gateway must not collapse relevant safety/completion semantics into an empty string or assume one candidate and one text block |
| Response-oriented API error guide | HTTP 429 covers rate limiting and also billing/credit/spend-limit cases; some 429s are not recoverable by retry. Retry-After guidance exists for some errors | Status code alone is not a safe retry classification; external adapters must interpret documented codes/headers before translating errors |
| Message-oriented API error and rate-limit documentation | Multiple causes share status/type; spend-cap errors can be 429 without `retry-after`, while retry guidance may honor `x-should-retry`, status and `retry-after`; streaming errors have separate handling | Retry semantics are interface- and operation-specific; a generic gateway must not blindly retry every transient-looking status |
| Python `asyncio` task documentation | Cancellation raises `CancelledError` at an await point; cleanup belongs in `finally`, and cancellation should generally propagate after cleanup | The gateway/adapters must preserve cooperative cancellation, not turn it into a success-shaped response or an automatic retry |
| OpenTelemetry GenAI conventions/material | GenAI semantic conventions are evolving; prompt and output content can be captured only with explicit instrumentation choices and can expose sensitive information | Reuse WaxPrep's telemetry owner; keep user content and credentials out of telemetry by default; add only bounded operational attributes |

### Retry and ambiguous completion

A network timeout or disconnect can occur after an upstream service has accepted and processed a request but before WaxPrep receives its response. Retrying can therefore create another model operation and additional usage. External SDKs may also retry internally; layering a second WaxPrep retry loop can multiply attempts. The Stage 29 boundary should propagate a classified failure and cancellation; it should not promise exactly-once generation or turn on automatic retries without a concrete operation-level safety and billing decision.

### Format translation and capability mismatch

Provider independence does not mean every implementation must support every capability, nor that all external formats can be losslessly collapsed into one smallest common schema. A future adapter must translate the semantics WaxPrep actually requested, retain any defined response meaning, and fail with an explicit unsupported/invalid-response outcome when faithful translation is impossible. It must not silently discard a requested capability or accept arbitrary external dictionaries as a substitute for a stable contract.

## 4. Architecture recommendations for the Stage 29 specification

These are recommendations for review, not an approval to implement them.

### A. Boundary and ownership

- Define one internal application-facing Model Gateway capability. It should be a typed local request/response boundary, not a public HTTP endpoint or a new standalone microservice absent a real requirement.
- Reuse Stage 17's `ContractModel`, `RequestHandler` pattern, validation and compatibility tooling where serialized/published contract data is required. Ordinary in-process invocation should not be wrapped in `MessageEnvelope` just to repeat version metadata.
- Keep external SDK classes, URLs, headers, native request/response bodies, external model names and external exception types outside the application-facing contract.
- Keep implementation selection in `CompositionRoot`. The registry remains a registry, not a router or implementation selector. Do not add another DI container, runtime plugin discovery or an extra protocol hop unless a concrete consumer demonstrates why it is needed.
- The first composition seam may be a single already-selected model-execution implementation; Stage 30 can own selection/routing and Stage 31 can own external adapters. The exact delegation seam must be fixed in the approved specification so Stage 29 does not pre-implement those stages.

### B. Request/response semantics

- Retire `prompt: str -> str` as the long-term semantic contract; do not pretend it covers structured messages, multiple output blocks, completion state or metadata.
- Define a typed, immutable request and response with explicit meaning and validation. Do not pass mutable dict/list payloads or SDK objects through the gateway. Stage 17's deep immutability and `extra="forbid"` policy is appropriate.
- Keep the initial supported interaction deliberately bounded. A text-only, one-shot completed-response interaction is a plausible first slice, but must be approved against an actual first consumer. Do not add multimodal content, tool calls, JSON/schema modes, external-specific extensions, model selection identifiers, token budgets or streaming simply for hypothetical future use.
- Do not settle field names/roles/content-block shapes until the first interaction semantics are agreed. Roles, instruction precedence and content segmentation can vary between external interfaces; define WaxPrep meaning first, then have adapters map it or explicitly reject unsupported semantics.
- Preserve completion meaning needed by the consumer: an incomplete/truncated result, refusal/blocked result or malformed response must not masquerade as a completed blank string. Which response metadata belongs in the common contract (such as a bounded completion outcome or usage facts) remains a specification decision tied to the initial consumer. Do not expose arbitrary opaque external metadata to solve that question.
- Do not include route/model identity in the application request unless Stage 30 explicitly defines the routing contract. Do not make the gateway itself choose a model.

### C. Errors, deadlines and cancellation

- Translate outbound adapter failures into existing WaxPrep error types at the adapter boundary; never leak external SDK exceptions, raw response bodies, credentials or untrusted upstream error text.
- Preserve the distinction between invalid request, upstream rejection, authentication/configuration failure, rate limiting, temporary unavailability, timeout, malformed/incomplete response and caller cancellation. The current taxonomy is a starting vocabulary; document any ambiguity before adding or reusing a type.
- Do not infer retryability from HTTP status alone. A 429 can be rate limiting or an exhausted spend/quota limit. Adapter mapping must use available external error codes and retry headers; absence of safe evidence means no blind retry.
- Stage 29 should not add an independent retry engine or implicit retry. Any later retry must be opt-in at a call site with a justified idempotency/duplicate-cost policy and must account for SDK retries to avoid retry multiplication.
- Cancellation should propagate through gateway and adapter and release owned resources in `finally`. A deadline/timeout must be bounded and distinguishable from external cancellation. No numeric timeout or retry budget is justified by the repository today; derive values from an approved SLA and Stage 31 transport behavior rather than inventing defaults.
- Do not claim a timeout proves the upstream model did not process the request.

### D. Observability and resource lifetime

- Reuse the existing OpenTelemetry/logging pipeline and correlation conventions. No second observability SDK or model-specific exporter.
- Default telemetry must not include prompt/message text, model output, tool arguments, user identifiers, auth tokens, credential-bearing URLs, or raw external response/error bodies. Metric labels must be bounded and low-cardinality.
- Add a model-operation span/metric only when an actual invocation operation exists and its fields are reviewed against current OTel conventions and privacy requirements. Attribute only safe bounded metadata such as operation outcome and duration; model identity and implementation attributes are Stage 30/31 concerns.
- ModelGateway should own no external client. If Stage 31 adapters later acquire HTTP clients or SDK resources, use existing Stage 16 lifecycle ownership and explicit application lifetime; do not construct a new client for every request or create an untracked global client.

### E. Conformance and verification

- Contract unit tests should prove strict validation, immutability, malformed/unsupported request rejection and response completion distinctions without a live external-service.
- A reusable adapter conformance suite should exercise valid request/result, error translation, malformed/incomplete response, cancellation, no-content leakage and metadata preservation for every implemented adapter; it must not imply external provider correctness when run against a fake.
- Gateway tests should prove it delegates only through the injected contract, propagates cancellation/errors, never chooses routes itself, does not retry, and does not depend on external SDK packages.
- Composition tests should prove one implementation is supplied through the existing root and that the gateway is not discovered or assembled through a second mechanism.
- Tests for external SDK/wire translation belong with Stage 31 adapters and should use deterministic HTTP mocks for unit coverage; live external-service tests, if later needed, require an approved isolated account and are not required for generic Stage 29.
- Maintain the repository's exact-head CI and contract schema/baseline gates. New contract versions must follow Stage 17 evolution policy; do not rewrite published schema versions.

## 5. Stage ownership matrix

| Stage | Owns | Must remain out of Stage 29 |
|---|---|---|
| 29 — Model Gateway | Provider-neutral invocation semantics, typed application boundary, completion/error/cancellation contract, delegation seam | External-service names/SDKs, routing catalogue, model policy, actual external clients, token budgeting, streaming, tutor intelligence |
| 30 — Model Registry and Routing | External model identities, capability/role assignment, selection/routing | External wire translation and external client ownership unless explicitly revised |
| 31 — AI Provider Adapters | External SDK/HTTP protocols, credentials/configuration, request/response translation and implementation-specific error/retry interpretation | Gateway-owned learning intelligence or route policy |
| 32 — Token/context budget | Token estimates, context limits, allocation and overflow policy | Model gateway request assembly beyond the approved interaction contract |
| 33–40 | Conversation, CI, Notebook, teacher and Judge responsibilities as roadmap defines | Persistent student data, context construction or pedagogical decisions inside gateway |
| 49 — Streaming and response handling | Incremental event/stream contracts and delivery behavior | Streaming implementation or provider event normalization in Stage 29 |

One unresolved sequencing issue for the formal specification: Stage 29 needs an invocation boundary, while external adapters are Stage 31 and model routing is Stage 30. The specification should state what Stage 29 can implement using the existing fake and injected seam, and exactly how later routing/adapters replace or plug into that seam without creating a second gateway or moving selection into it.

## 6. Recommended decisions to settle before coding

1. **First supported interaction:** What is the actual initial consumer/use case? If none exists yet, is Stage 29 limited to defining/publishing the boundary rather than an executable gateway service?
2. **Input semantics:** Is the initial request one text prompt, ordered text messages with roles, or another deliberately narrow form? Who defines role semantics and instruction precedence?
3. **Output semantics:** Which typed content and completion outcomes must the first consumer distinguish? Is usage metadata required now, or deferred to Stage 32?
4. **Unsupported features:** How does the contract represent unsupported modalities/capabilities without a closed implementation catalogue or a silent downgrade?
5. **Delegation:** Does a gateway service call the current selected adapter contract directly, or is a named executor/router seam required to respect Stage 30/31 sequencing? Avoid a redundant pass-through protocol.
6. **Deadlines:** Which caller/application deadline applies, where is it configured, and which layer enforces connection/read/total deadlines? Values need workload/SLA evidence.
7. **Retry:** Confirm no implicit Stage 29 retries. If later retries are required, define one retry owner and deduplicate SDK-level retries; account for ambiguous processing and duplicate usage.
8. **Error mapping:** Which existing error classes express external model-service configuration/authentication distinctly from the end user's authentication? Avoid mapping external-service credential failure to caller authentication failure.
9. **Usage and response metadata:** Identify fields with real consumer value and safe common meaning; keep implementation-specific values inside adapter internals until a real consumer requires them.
10. **Lifecycle/telemetry:** Confirm whether the gateway itself owns no resources; external clients remain Stage 31/Stage 16. Select only safe telemetry attributes and no prompt capture by default.

## 7. Candidate acceptance criteria for an approved Stage 29 implementation

The eventual specification can refine these, but should require at minimum:

- One documented provider-neutral gateway boundary with strict typed request/response models and explicit supported semantics.
- No external SDK, endpoint, request/response type, external exception, implementation catalogue or implementation-selection branch in the gateway/application contract.
- Explicit, tested rejection or typed failure for unsupported operations and malformed/incomplete responses; no silent lossy conversion or success-shaped empty result.
- Error cause preserved internally without exposing raw upstream response text, request body, prompts, secrets or SDK exception types across the boundary.
- Caller cancellation propagates; cleanup runs; timeout is distinct from cancellation; no claim of upstream non-processing after timeout.
- No hidden retry or model-selection logic in the gateway. Retry and routing ownership are explicit and tested as absent at this stage.
- Existing composition and lifecycle ownership is reused; no public endpoint, standalone service, extra DI mechanism or external client is introduced without explicit approval.
- Conformance tests cover both fake and boundary behavior, with no live paid provider required for Stage 29.
- Documentation, JSON Schema and compatibility baselines are updated with the contract under existing Stage 17 governance.
- Full exact-head quality gate passes, including required coverage, architecture, static analysis, integration and independent acceptance checks.

## 8. Explicit non-goals for the research deliverable

This report does not authorize an external service or model choice; an implementation catalogue or route; a live API credential or SDK; a gateway HTTP endpoint/microservice; Tutor/CI/Judge/Notebook behavior; token estimation/budgeting; conversation persistence; tools/function calling; image/audio/video modalities; structured-output or implementation-specific extensions; streaming; automatic retries/fallback; request/response content logging; or production operational SLO/timeout values.

## 9. Primary research references

Official primary documentation was consulted on 2026-12-04 for three distinct external interaction styles: response-oriented request/response and streaming APIs; message-oriented request/response, streaming, error and rate-limit behavior; and candidate-and-content-part generation APIs. Provider-specific names and URLs are intentionally omitted from this repository artifact to keep the research provider-neutral while preserving the technical observations above. The Python asyncio and OpenTelemetry sources remain directly cited below.

- Python, [asyncio coroutines and tasks](https://docs.python.org/3/library/asyncio-task.html), including cancellation propagation and cleanup guidance.
- OpenTelemetry, [GenAI observability](https://opentelemetry.io/blog/2026/genai-observability/); conventions are evolving and content capture is sensitive.
- WaxPrep repository sources listed in §2, especially `docs/INTERNAL_COMMUNICATION_CONTRACTS.md`, `docs/CONTRACT_EVOLUTION.md`, `docs/ERROR_HANDLING.md`, `docs/DEPENDENCY_INJECTION_AND_COMPOSITION.md` and `docs/OBSERVABILITY_AND_LOGGING.md`.

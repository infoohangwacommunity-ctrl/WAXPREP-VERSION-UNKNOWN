# Stage 31 Provider Adapter — Research and Draft Implementation Specification

**Status:** Review (non-authoritative) — research and draft scope only; not an approved implementation specification  
**Research date:** 2026-12-04  
**Repository snapshot:** `561430f461e90003247c5d60870c1618e1ec139e` (live `main` when checked)  
**Task authority:** Latest `the task`, updated in commit `561430f461e90003247c5d60870c1618e1ec139e`

> **Decision gate:** This report records repository evidence, external research, and a proposed implementation boundary. It does **not** approve source-code changes, choose an external service, supply credentials, or mark Stage 31 completed. The user must review and approve a final specification before implementation. A concrete external service/API and an actual production caller remain unresolved prerequisites for a production integration.

## 1. Executive finding

WaxPrep has a typed, asynchronous, provider-neutral model invocation port and a deterministic fake, but no production caller and no real inference implementation. HTTPX is already a direct runtime dependency, but a source scan found no HTTPX import, `AsyncClient`, outbound model request, or production `ModelAdapter.generate()` call in `src/waxprep`. There is no model-inference target configuration or inference-service credential currently declared or active; unrelated database and telemetry settings/secrets do exist.

The proposed Stage 31 responsibility is technically coherent as an adapter boundary: translate the current WaxPrep request/response contract to and from **one specifically approved external protocol**, isolate transport and provider errors, and own the transport resource through existing application lifecycle/composition boundaries. It is not yet possible to write a complete wire-level implementation specification because no external service/API, deployment configuration, operational caller, latency objective, or provider-specific response/error contract has been selected.

**Recommendation:** approve this document only as a research result and a draft scope. Preserve the Stage 30 decision. Before implementation, identify the first real caller and approve one concrete integration target and its operational/privacy requirements. Then complete the protocol-specific request, response, authentication, error, timeout, and completion mapping in a final Stage 31 specification. Do not choose a service merely to make the stage implementable.

## 2. Scope of investigation and current repository facts

The live `main` SHA was verified as `561430f461e90003247c5d60870c1618e1ec139e`. Its newest commit is `Update the task` (`2026-12-04T13:33:19Z`) and changes only `the task`; the underlying model code is unchanged from the previously reviewed snapshot. The task's older repository-SHA statement is therefore stale. Stage 30's updated disposition remains in the README and active model-adapter architecture decision.

Relevant source and design facts:

- `src/waxprep/registries/model.py` defines `ModelAdapter.generate(request: ModelInteractionRequest) -> ModelInteractionResponse` as an async protocol. `ModelRegistry.register` validates adapter shape and stores the implementation under its internal name. The registry does not select an implementation.
- `src/waxprep/contracts/models/model_interaction.py` defines a strict local contract: one non-empty UTF-8 text request; one non-empty UTF-8 text response; completion is exactly `completed` or `incomplete`. The contract has no model ID, roles/messages, attachments, tools, token budget, streaming fields, or external API payload.
- `src/waxprep/adapters/fake_model.py` is the default deterministic placeholder. It is not inference and owns no network resource.
- `CompositionRoot` chooses one implementation in `AdapterSelection`; lifecycle wiring registers it. No production call site invokes `ModelRegistry.get()` or `ModelAdapter.generate()`.
- `pyproject.toml` already lists HTTPX as a direct runtime dependency. No provider SDK is declared. `src/waxprep` currently has no HTTPX use, reusable outbound client, or model-specific timeout setting.
- Application lifecycle owns ordered initialization, rollback, resource cleanup, cancellation, and application-instance isolation. Existing `create_app()` instances are independently composed; a future external client must not be an unmanaged module-global resource.
- The error taxonomy already includes validation, configuration, dependency unavailable, dependency timeout, rate limited, provider rejected, and programming/invariant categories. Retry is opt-in at each operation; there is no global retry decorator. The taxonomy is dependency-neutral.
- Existing configuration uses typed `Settings`, `WAXPREP_` environment variables, `SecretStr`, unknown-setting detection, and value-free diagnostics. No model endpoint or model credential is currently configured or active.
- Telemetry is optional and currently instruments HTTP server requests, readiness, and errors. The logging and telemetry guidance prohibits request/response bodies, student messages, prompts, outputs, credentials, and unbounded error text. No outbound model-call span or metric currently exists.

These facts mean a Stage 31 adapter can be specified as an implementation boundary, but it must not be described as a functioning tutor, a model service already in use, a selected provider, or a working inference path.

## 3. Research findings

### 3.1 Reuse the existing application port; do not add a general gateway

The Stage 29 port already receives and returns the small WaxPrep-owned values. Stage 30's model catalogue, identity, capability, role, and routing proposal was rejected as a standalone subsystem. Stage 31 should implement the existing port for a concrete external protocol, not add another gateway façade, registry, provider selector, plugin loader, or universal `if service == ...` adapter.

A provider-independent application contract does not make external wire formats identical. Request bodies, authentication, response structures, completion reasons, usage fields, and error semantics are specific to the chosen external API. Each genuinely needed protocol should be isolated in its own implementation; do not add multiple implementations just to demonstrate extensibility.

### 3.2 HTTPX is available, but resource ownership still needs a design

HTTPX documents `AsyncClient` for async applications and connection pooling. Its guidance warns against repeatedly creating clients in hot loops and supports explicitly closing a reusable client. HTTPX has separate connect, read, write, and pool timeout classes; the documented default timeout is an inactivity timeout, not a whole-operation service-level objective.

Accordingly, if the selected protocol uses HTTP, the default design to review is one reusable `AsyncClient` per application instance, injected into the selected adapter and closed exactly once through the existing lifecycle. Do not create a client per request, store an unmanaged global client, or have import-time network effects. Exact ownership/wiring, pool limits, timeout values, and shutdown ordering still need to be fixed in the final specification against the actual API and workload. No production latency/SLA evidence exists to choose arbitrary model-call timeout values.

HTTPX `MockTransport` can return deterministic responses without network access, making it suitable for hermetic protocol tests. The tested transport should verify actual method/URL/headers/body and provide canned success, error, and malformed responses; do not require real external credentials in routine CI.

### 3.3 Transport timeouts, HTTP statuses, and retry are distinct decisions

A client timeout is not proof that the server did not receive or process a request. A read timeout, write timeout, connection reset, or caller cancellation can occur after the external service began processing. For an inference operation, a repeated POST may duplicate usage or side effects. The repository's retry policy correctly leaves retries to the operation owner and makes them opt-in.

The draft therefore proposes **no automatic retries**. The selected API's actual response contract must determine whether any failure is safely retryable, whether an idempotency facility exists, and how a server retry hint should be interpreted. A generic HTTP 429 means rate limiting and may include `Retry-After`, but the HTTP standard does not define a universal vendor-specific quota/billing error taxonomy. Do not make every 429 automatically retryable. Do not combine hidden SDK/transport retries with application retries.

Use the existing WaxPrep error taxonomy. Translate transport/library exceptions at the adapter boundary to reviewed safe WaxPrep errors, preserving causes where appropriate. Do not leak raw exception messages, response bodies, request URLs with sensitive values, credentials, or external exception types. External service credentials are deployment/service credentials, not the student's authentication; do not report them as an end-user login failure. Final classification of auth rejection, quota, temporary rate limiting, malformed response, and unsupported completion must be specified against the chosen service.

Timeout configuration, if needed, should distinguish connect/read/write/pool behavior and be bounded by a real workload objective. A transport inactivity timeout and a total operation deadline are not interchangeable. No deadline value or replay behavior is approved in this draft.

### 3.4 Response translation must preserve the small Stage 29 meaning

The application contract returns exactly one text value and one completion state. A concrete adapter specification must map the chosen API's successful end-of-generation case to `completed`, and only map documented truncation/interruption to `incomplete` when that mapping is faithful. It must not silently return empty output, invent text, discard meaningful status, concatenate ambiguous candidates, or translate unsupported tool/multimodal payloads as if they were ordinary text.

If the external result cannot be faithfully represented by the existing contract, return a safe typed failure and stop; expanding the Stage 29 contract would require a separately approved contract change. A real provider protocol is needed before exact completion-reason mapping can be specified.

### 3.5 Security and endpoint control

Reuse the existing `SecretStr`, environment validation, redaction, and operational secret inventory. Credentials must not be committed, logged, serialized, exposed in exceptions, or attached to spans. Do not place credentials in query strings. Never let student input choose the outbound URL or host.

If endpoint configuration is introduced for the eventual adapter, define its owner, source, allowed scheme/host policy, redirect behavior, TLS verification, and local-development exceptions against the chosen deployment model. Server-side request forgery guidance recommends allowlisting when destinations are known and warns that redirects can bypass destination validation. The final spec should therefore explicitly decide redirect behavior and validate operator-controlled endpoints; it should not add an arbitrary user-controlled URL or an unrestricted generic proxy.

No provider/API credential, endpoint, or deployment target is approved by this research.

### 3.6 Observability and sensitive content

WaxPrep's current observability contract excludes request/response bodies and prompts/outputs. The current OpenTelemetry GenAI semantic-conventions repository says its GenAI conventions are **in development**; it identifies instructions, user messages, and model output as sensitive and often large, says instrumentation should not capture them by default, and gates content capture behind explicit opt-in. This supports WaxPrep's existing stricter no-content telemetry rule; it does not require adopting those conventions or adding a telemetry dependency now.

If a real inference caller later exists and telemetry is approved, record only bounded, low-cardinality operational facts such as outcome and duration. Do not record prompt/output, credentials, request/response bodies, raw URLs, user identifiers, or unconstrained model/deployment identifiers. Review trace, metric, exception, and HTTP-client instrumentation separately: HTTP client instrumentation must not accidentally capture bodies or sensitive headers. Do not add model-call metrics or spans merely to demonstrate the adapter while no production caller exists.

### 3.7 CI and integration-test boundary

Routine tests should be hermetic and use HTTPX's built-in `MockTransport`. Cover both the WaxPrep contract and exact protocol translation. Do not make routine CI depend on external availability, billable calls, credentials, or an internet connection. If a separate live smoke test is ever approved, it must be an explicit opt-in operational check, isolated from blocking hermetic CI and must not expose credentials or request content.

## 4. Draft implementation specification — proposed, not approved

### 4.1 Purpose

Implement one independent external-protocol adapter for the existing Stage 29 `ModelAdapter` port, only after a concrete external API, real consumer, and deployment requirements are approved. The adapter translates the one-shot text request and supported text/completion response; it does not become an application gateway or model-selection subsystem.

### 4.2 Proposed in-scope work (conditional)

1. Add one protocol-specific adapter that structurally implements the current `ModelAdapter`; keep the Stage 29 contract unchanged.
2. Use the existing HTTPX dependency if the approved protocol is HTTP-based, unless the final research provides a concrete reason otherwise. Add no SDK/dependency by default.
3. Keep wire serialization, headers, auth, status/body parsing, and provider-specific errors inside that adapter.
4. Inject a reusable transport client and give its acquisition/release one application-instance lifecycle owner; preserve composition's responsibility for selecting the adapter and lifecycle's responsibility for resources.
5. Add typed validated configuration and secret registration only for values the chosen integration actually needs. No unused settings or placeholder credentials.
6. Translate successful output and completion semantics only where the concrete API permits a faithful mapping. Translate external failures into the existing WaxPrep error taxonomy with safe messages and preserved causes.
7. Add deterministic transport-level and adapter-conformance tests. Verify no hidden retries and no leakage through logs, traces, metrics, exceptions, or HTTP responses.
8. Update the authoritative configuration, error, lifecycle, observability, and adapter documents that the final code actually changes; update the index and report exact-head hosted acceptance.

### 4.3 Proposed hard exclusions

No new gateway, registry, model catalogue, model identities, roles, capability matching, selection or routing; no second external target or fallback; no dynamic plugin system; no conversation persistence, token budgeting, Context Intelligence, Notebook, tutoring behavior, tools, streaming, or multiple candidates; no arbitrary provider SDK; no public inference endpoint; no automatic retries, fallback, or response replay; no logging/telemetry of prompts, outputs, credentials or raw bodies; no live credential or external service requirement in blocking CI.

Stages 32, 33, 34, 35, 39, 40, and 49 retain their existing roadmap responsibilities. This draft does not shift or implement them.

### 4.4 Required acceptance evidence for a later implementation

- The selected adapter satisfies the exact `ModelAdapter` signature and returns only valid `ModelInteractionResponse` values.
- Hermetic tests assert the protocol-specific request target, method, headers and serialized body without asserting secrets; the mock never requires external network access.
- Tests cover a valid completed response; the documented incomplete/truncated response; empty or missing text; malformed/incorrectly typed JSON; unsupported response shape; and each mapped error class.
- Tests exercise connect/read/write/pool timeouts as applicable, cancellation propagation, and shutdown cleanup. A timeout or cancellation must not be translated into success or blindly retried.
- Tests assert no retry occurs unless a separately approved, operation-safe retry contract is added; if one is approved, test attempts, total deadline, retry hints and cancellation behavior.
- Sentinel prompt/output/credential/error-body values are absent from captured logs, traces, metric labels, exception text, public responses, and test failure output.
- Lifecycle tests prove the client is created/released once per application instance, closes on normal shutdown and partial startup failure, and is not opened at import time.
- Composition/readiness remains local: no external inference call is used as a readiness probe unless a later approved operational design changes this rule.
- All repository quality gates and independent acceptance pass on the exact final PR head. A fake or MockTransport does not prove external service availability, account access, deployment correctness, quality, or billing behavior.

## 5. Decisions still required before the specification can be approved

A final implementation specification cannot honestly freeze the following without the user/product owner and a real integration decision:

1. **First production caller and use case:** Which WaxPrep component will invoke this adapter, what user flow does it serve, and why is implementing the adapter useful before or alongside that caller? Current source has no caller.
2. **External target:** Which service and specific API/protocol/version is approved? Which deployment configuration, regions, data-processing terms, and account prerequisites apply? None is selected here.
3. **Authentication and endpoint owner:** Which service credential mechanism is required and how is the secret supplied, rotated, revoked, and redacted? Is a custom endpoint required and who may configure it?
4. **Data and operational constraints:** Are student inputs allowed to leave the deployment, what applies to data retention/region, what are expected request sizes and concurrent load, and what latency/availability objective should determine connect/read/write/pool and total deadlines?
5. **Completion/error semantics:** Which external finish reasons map to `completed`/`incomplete`; what responses are not representable; how are auth/configuration, temporary rate limits, quota/billing exhaustion, malformed response, and upstream outage classified?
6. **Retry/idempotency:** Does this concrete operation have an idempotency guarantee or request key? Which failures may be repeated without duplicate processing/usage? What server hints are defined? Until answered, no retries.
7. **Telemetry/privacy approval:** What bounded metrics are useful to the real caller? Should any provider/model/endpoint identifiers be recorded? Default is no content and no high-cardinality or deployment-specific labels.

Until the applicable decisions are explicitly resolved, keep the document in draft/research status and do not add provider code, configuration, credentials, or source changes.

## 6. External-source research and citation notes

This review checked official references current at the time of research:

- [HTTPX async support](https://www.python-httpx.org/async/), [client pooling and lifecycle](https://www.python-httpx.org/advanced/clients/), [timeouts](https://www.python-httpx.org/advanced/timeouts/), [exception hierarchy](https://www.python-httpx.org/exceptions/), and [mock transports](https://www.python-httpx.org/advanced/transports/).
- [Python 3.14 asyncio tasks and cancellation](https://docs.python.org/3.14/library/asyncio-task.html).
- [HTTP semantics, RFC 9110](https://www.rfc-editor.org/rfc/rfc9110.html) and [additional status codes, RFC 6585](https://www.rfc-editor.org/rfc/rfc6585.html).
- The current [OpenTelemetry GenAI client-inference conventions](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/client-inference.md) and [GenAI span content-capture guidance](https://github.com/open-telemetry/semantic-conventions-genai/blob/main/docs/gen-ai/gen-ai-spans.md).
- [Twelve-Factor configuration](https://12factor.net/config) and the [OWASP SSRF-prevention cheat sheet](https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html).

These sources establish general transport, cancellation, retry, privacy, and endpoint-control constraints only. They do **not** establish WaxPrep's chosen provider, model, API payload, error semantics, or deployment settings.

The GenAI semantic-conventions URL cited by the updated task redirects to a newer repository; the current GenAI conventions in that repository label themselves development-stage, so their content-capture recommendations are treated as guidance rather than a stable WaxPrep contract. The task's citation text also contains an unreproducible search-result attribution and a provider-branded citation despite saying no provider branding was added. Reproducible links to generic research sources belong in review evidence; do not add provider-branded API details to active architecture documents before a provider choice is approved.

## 7. Research conclusion

Stage 31 is **research-ready but implementation-gated**. The existing typed port and dependencies are a reasonable start; they are not evidence of a connected service. The next safe action is user review of this draft and resolution of the actual consumer/external-target gates. Only then should a final provider-specific implementation spec be approved. No code, provider choice, external credential, API request, or Stage 31 completion claim is included in this deliverable.

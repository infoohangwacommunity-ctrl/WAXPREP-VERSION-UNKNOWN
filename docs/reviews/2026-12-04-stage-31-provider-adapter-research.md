# Stage 31 Provider Adapter — Research and Draft Implementation Specification

**Status:** Review (non-authoritative) — research and draft scope only; not an approved implementation specification  
**Research date:** 2026-12-04  
**Repository snapshot:** `561430f461e90003247c5d60870c1618e1ec139e` (live `main` when checked)  
**Task authority:** Latest `the task`, updated in commit `561430f461e90003247c5d60870c1618e1ec139e`

> **Decision gate:** This report records repository evidence, external research, and a proposed implementation boundary. It does **not** approve source-code changes, choose an external service, supply credentials, or mark Stage 31 completed. The user must review and approve a final specification before implementation. The user has now identified Teacher (Stage 39) as the intended first consumer and directed research to assess a provider-neutral adapter through a general AI Gateway, with LiteLLM as an initial candidate—not an approved dependency or deployment. The final gateway/API surface, deployment, and implementation details remain unresolved.

## 1. Executive finding

WaxPrep has a typed, asynchronous, provider-neutral model invocation port and a deterministic fake, but no production caller and no real inference implementation. HTTPX is already a direct runtime dependency, but a source scan found no HTTPX import, `AsyncClient`, outbound model request, or production `ModelAdapter.generate()` call in `src/waxprep`. There is no model-inference target configuration or inference-service credential currently declared or active; unrelated database and telemetry settings/secrets do exist.

The user’s intended direction is now clearer: keep WaxPrep provider-independent and have one WaxPrep-owned adapter communicate with a general AI Gateway; the gateway may translate to configured upstream providers. Teacher (Stage 39) is the intended first consumer. The selected gateway and its exposed protocol are not yet approved. The existing Stage 29 request contract has only one text field, so it cannot represent the user-approved requirement to keep Teacher instructions, the student message, and CI-selected context as separate organized inputs. A minimal typed contract revision is therefore necessary to evaluate and specify, but no source change is authorized.

**Recommendation:** keep this PR research-only. Preserve the Stage 30 decision. Update the draft to compare gateway approaches, evaluate LiteLLM first as a candidate, and capture the user’s three-field Teacher input requirement. Do not install or adopt a gateway, select an upstream AI provider, implement code, or imply that flexibility is universal. Before implementation, review a final specification covering the minimum request-contract extension, the chosen gateway-facing API, deployment/configuration ownership, provider capability gaps, data handling, errors, timeouts, retries, and operational failure behavior.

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

### 3.1 Keep WaxPrep’s application boundary; evaluate an external gateway as the adapter target

The Stage 29 `ModelAdapter` remains WaxPrep’s application-facing boundary. Stage 30’s model catalogue, identity, capability, role, and in-application routing proposal remains rejected as a standalone subsystem. The user now wants research into an external AI Gateway as the adapter’s target. That is not authorization to create another WaxPrep gateway façade or in-app router: the selected adapter would call one configured gateway API, while upstream provider routing/configuration—if any—belongs to the separately operated gateway. The exact boundary and ownership must be explicit in the final spec.

A gateway can normalize provider protocols, but it does not guarantee identical model capabilities, semantics, privacy terms, or output quality. The adapter must target one selected gateway-facing API/protocol and test that concrete translation boundary. Any upstream provider differences and unsupported features must be understood; no in-app multi-provider branching should be added.

### 3.2 HTTPX is available, but resource ownership still needs a design

HTTPX documents `AsyncClient` for async applications and connection pooling. Its guidance warns against repeatedly creating clients in hot loops and supports explicitly closing a reusable client. HTTPX has separate connect, read, write, and pool timeout classes; the documented default timeout is an inactivity timeout, not a whole-operation service-level objective.

Accordingly, if the selected protocol uses HTTP, the default design to review is one reusable `AsyncClient` per application instance, injected into the selected adapter and closed exactly once through the existing lifecycle. Do not create a client per request, store an unmanaged global client, or have import-time network effects. Exact ownership/wiring, pool limits, timeout values, and shutdown ordering still need to be fixed in the final specification against the actual API and workload. No production latency/SLA evidence exists to choose arbitrary model-call timeout values.

HTTPX `MockTransport` can return deterministic responses without network access, making it suitable for hermetic protocol tests. The tested transport should verify actual method/URL/headers/body and provide canned success, error, and malformed responses; do not require real external credentials in routine CI.

### 3.3 Transport timeouts, HTTP statuses, and retry are distinct decisions

A client timeout is not proof that the server did not receive or process a request. A read timeout, write timeout, connection reset, or caller cancellation can occur after the external service began processing. For an inference operation, a repeated POST may duplicate usage or side effects. The repository's retry policy correctly leaves retries to the operation owner and makes them opt-in.

The draft therefore proposes **no automatic retries**. The selected gateway API's actual response contract and its retry/fallback behavior must determine whether any failure is safely retryable, whether an idempotency facility exists, and how a server retry hint should be interpreted. A generic HTTP 429 means rate limiting and may include `Retry-After`, but the HTTP standard does not define a universal vendor-specific quota/billing error taxonomy. Do not make every 429 automatically retryable. Do not combine hidden SDK/transport retries with application retries.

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

WaxPrep's current observability contract excludes request/response bodies and prompts/outputs. The current OpenTelemetry GenAI semantic-conventions repository says its GenAI conventions are **in development**; it identifies instructions, user messages, and model output as sensitive and often large, says instrumentation should not capture them by default, and gates content capture behind explicit opt-in. The gateway research adds another log/telemetry boundary: self-hosting a gateway does not make its default logging, database, callbacks, backups, or upstream-provider handling safe by assumption. This supports WaxPrep's existing stricter no-content telemetry rule; it does not require adopting those conventions or adding a telemetry dependency now.

If a real inference caller later exists and telemetry is approved, record only bounded, low-cardinality operational facts such as outcome and duration. Do not record prompt/output, credentials, request/response bodies, raw URLs, user identifiers, or unconstrained model/deployment identifiers. Review trace, metric, exception, and HTTP-client instrumentation separately: HTTP client instrumentation must not accidentally capture bodies or sensitive headers. Do not add model-call metrics or spans merely to demonstrate the adapter while no production caller exists.

### 3.7 CI and integration-test boundary

Routine tests should be hermetic and use HTTPX's built-in `MockTransport`. Cover both the WaxPrep contract and exact protocol translation. Do not make routine CI depend on external availability, billable calls, credentials, or an internet connection. If a separate live smoke test is ever approved, it must be an explicit opt-in operational check, isolated from blocking hermetic CI and must not expose credentials or request content.

## 4. Draft implementation specification — proposed, not approved

### 4.1 Purpose

If later approved, implement one adapter for the existing Stage 29 `ModelAdapter` port that targets one selected AI Gateway API. Its intended first consumer is Teacher (Stage 39). The internal request must keep Teacher instructions, the student’s current message, and CI-selected context as separately identifiable organized inputs; a gateway-side wire representation must preserve their meanings and must not silently concatenate them. A minimal typed contract extension is necessary because the current Stage 29 request has only `text`; field names/types, CI uncertainty representation, and exact wire mapping remain to be specified and approved. The adapter does not implement gateway internals, upstream provider selection, or the Teacher.

### 4.2 Proposed in-scope work (conditional)

1. Add one gateway-protocol adapter implementing `ModelAdapter`. Propose and review only the smallest Stage 29 request-contract extension needed to carry the three distinct Teacher inputs; do not code it before explicit final-spec approval. Keep the response contract unchanged unless further evidence and approval justify otherwise.
2. Use the existing HTTPX dependency if the approved protocol is HTTP-based, unless the final research provides a concrete reason otherwise. Add no SDK/dependency by default.
3. Keep wire serialization, headers, auth, status/body parsing, and gateway-API-specific error translation inside that adapter.
4. Inject a reusable transport client and give its acquisition/release one application-instance lifecycle owner; preserve composition's responsibility for selecting the adapter and lifecycle's responsibility for resources.
5. Add typed validated configuration and secret registration only for values the chosen integration actually needs. No unused settings or placeholder credentials.
6. Translate successful output and completion semantics only where the concrete API permits a faithful mapping. Translate external failures into the existing WaxPrep error taxonomy with safe messages and preserved causes.
7. Add deterministic transport-level and adapter-conformance tests. Verify no hidden retries and no leakage through logs, traces, metrics, exceptions, or HTTP responses.
8. Update the authoritative configuration, error, lifecycle, observability, and adapter documents that the final code actually changes; update the index and report exact-head hosted acceptance.

### 4.3 Proposed hard exclusions

No gateway implementation inside WaxPrep, registry, model catalogue, model identities, roles, capability matching, or in-app selection/routing; no second WaxPrep adapter target, unapproved gateway/upstream fallback, or dynamic plugin system. Gateway candidates may be compared in research only. No gateway installation/deployment, database/bucket/hosting choice, or provider credential is authorized. No conversation persistence, token budgeting, CI/Notebook/Teacher/Judge logic, tools, Stage 49 streaming implementation, or multiple candidates; no automatic retries, fallback, or response replay without approved safe semantics; no logging/telemetry of prompts, outputs, credentials or raw bodies; no live credential or external service requirement in blocking CI.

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

1. **Intended consumer and use case:** User direction identifies Teacher (Stage 39) as the intended first consumer. Its teaching/adaptation behavior remains Stage 39 scope; Stage 31 is only its model-invocation boundary. Current source still has no production caller.
2. **Gateway target and API:** User directs research on provider-neutral gateway integration and names LiteLLM as the first candidate to evaluate, not an approved dependency. Which gateway and exact gateway-facing protocol/API version, operating model (self-hosted or hosted), upstream account/credential ownership, and allowed upstream routing are approved?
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

Stage 31 remains **research-ready but implementation-gated**. The intended first consumer (Teacher, Stage 39), the three distinct request-information categories, and the direction to investigate a provider-neutral gateway are now established by the user. LiteLLM is an initial candidate for evaluation only. The existing Stage 29 one-text request cannot express the required inputs and needs a minimal, explicitly approved extension. No gateway or upstream provider has been selected, no deployment was chosen, and no code, credential, live API request, or Stage 31 completion claim is included in this deliverable. See the following research update for gateway evidence and remaining decisions.
## 8. Research update — provider-neutral gateway direction (2026-12-04)

### 8.1 User-approved product direction; scope remains gated

The user clarified the intended architecture: WaxPrep should not hardwire the Teacher to one AI company. WaxPrep should retain its own stable typed contract; a selected adapter should speak to a general gateway, which can translate gateway requests to supported upstream providers. LiteLLM is a candidate to investigate first, not an approved dependency, deployment, vendor, or service. The user named Vercel AI Gateway, Portkey, and OpenRouter as other examples to compare. This direction does not authorize implementation or change the Stage 30 decision.

The intended initial application use case is Teacher (Stage 39): generate and adapt student-facing teaching responses using a current student message and CI-selected context. Teacher, CI, Notebook, and Judge behavior remain outside Stage 31.

The required internal request information is separate and semantically named: (1) Teacher instructions, (2) current student message, and (3) CI-selected context. The current `ModelInteractionRequest(text: str)` is insufficient. A minimal contract extension needs design review and approval. Context uncertainty representation remains unsettled. No choice has been made about whether the gateway wire request should use system/developer role plus structured user content, multiple messages, JSON content, or another supported representation. It must be researched and tested without assuming that role separation survives every gateway/provider translation unchanged. The user-provided example remains illustrative, not an approved schema:

- Teacher instructions: “Explain simply and adapt to the student's understanding.”
- Student message: “I don't understand the difference between a neuron and a nerve.”
- CI context: “The student understands cells but struggles with biological terminology.”

### 8.2 Candidate comparison from official documentation

| Candidate | Documented integration/deployment shape | Notable fit and limits for this investigation |
|---|---|---|
| LiteLLM | Its official docs describe a self-hosted gateway with an OpenAI-compatible API for many upstreams and a documented provider list; production guidance discusses Docker/Helm/Terraform, PostgreSQL, and optionally Redis. | Strong initial fit to investigate for a provider-neutral adapter and operator-controlled hosting. Operational cost/control plane is real. Its gateway can offer routing, fallbacks, retries, budgets, virtual keys, and logging; those are gateway features, not permission to build WaxPrep Stage 30 or enable fallback by default. Content logging can be disabled, but the deployment must audit all stores, callbacks, exceptions, metrics, backups, and access. Upstream providers still receive student data under their own terms.
| Vercel AI Gateway | Official docs describe a hosted endpoint, support for OpenAI Chat Completions, OpenAI Responses, and Anthropic Messages formats, provider routing/fallback, BYOK, and team security/data controls. The security page states prompts and responses are deleted after a request by default. | Less self-managed gateway infrastructure than self-hosting, but creates a hosted gateway data processor/account dependency. Its docs describe routing, request logs/observability, provider-key fallback behavior, and plan/terms dependencies; the gateway’s retention claim does not settle upstream provider retention or training. Exact controls, regions and log handling must be verified before use.
| Portkey / Prisma AIRS AI Gateway | Official docs describe a universal API across several request formats, provider switching, fallbacks, retries and load balancing; Portkey states the gateway is open source and documents self-hosting with vendor assistance. | Potentially relevant multi-format option, but exact self-hosting model, data processing and feature availability require deeper verification. Docs explicitly caution provider support differs by endpoint/capability.
| OpenRouter | Official docs describe a hosted unified API, direct REST/OpenAI SDK use, multiple API formats, provider routing and regional routing on specified business tiers. | Simpler hosted integration, but it is itself an external data processor and provider/model routing layer; the docs describe dynamic routing behavior. Its policy, regions, controls, account and model availability need a separate review.

This is an evidence-based shortlist, not a scorecard or final ranking. Public marketing counts (models/providers) do not demonstrate semantic compatibility for WaxPrep’s exact request or guarantee stable behavior. The architecture goal should be provider-neutrality at WaxPrep’s own contract boundary, not a promise that any model/provider can implement every future Teacher capability identically.

### 8.3 LiteLLM candidate findings and risks to test

Official LiteLLM docs state that the AI Gateway is self-hosted and presents an OpenAI-compatible endpoint, translating requests to its configured provider and returning an OpenAI-format response. Its provider list documents supported upstreams and model/provider-specific setups. This makes it technically plausible to test a single WaxPrep adapter against one gateway-facing protocol, while leaving upstream provider setup to gateway deployment configuration. It does **not** prove that every upstream supports the same request semantics or that the gateway can preserve the exact three-field Teacher input without loss.

The official quickstart demonstrates a chat-completions request and a response with a `finish_reason`, but that sample is not proof that WaxPrep’s three field meanings survive every configured upstream translation; that must be tested with the eventual gateway release and route. The quickstart also shows a lightweight no-database configuration, but documents that virtual keys and budgets/spend enforcement require a database; production guidance discusses PostgreSQL and optional Redis. This is operational overhead to investigate, not infrastructure authorization.

Official gateway docs also describe optional/available request logging, callbacks and metrics. The logging reference provides message redaction/disable settings; production guidance says to keep message logging and prompt storage off for sensitive workloads and separately inspect exceptions, callbacks, caches and backups. The security guide calls for private network access where possible, TLS, secret stores, scoped virtual keys, least privilege, pinned/verified releases, and review of logs/audit trails. Self-hosting can place gateway infrastructure under WaxPrep operator control, but it does not determine provider retention/training terms or remove upstream data transfer.

The gateway’s documented reliability features include retry and fallback controls. They must be treated as potentially duplicate/billable inference attempts with cross-provider data transfers and different model behavior. Stage 31 must not silently enable them; their safety and policy need explicit approval. A gateway adds an availability dependency: outage behavior, health checks, deadlines, circuit handling, and whether the application fails closed remain to be specified. The gateway’s administrative database and operational dependencies are deployment matters and must not be provisioned prematurely as part of this research PR.

For a later implementation test, confirm at minimum: (a) whether the chosen API can carry the three fields distinctly and losslessly; (b) provider capability gaps and rejected/unsupported parameters; (c) response stop/truncation mapping into WaxPrep’s text/completion response; (d) streaming compatibility as a future Stage 49 consideration only; (e) gateway/upstream authentication boundaries; (f) exact default/opt-in request-body logging and retention across every layer; (g) location, provider terms, and data residency; (h) retries/fallback defaults and duplicate-spend behavior; (i) timeout, gateway outage, and malformed-response behavior; and (j) security release/patch practices.

### 8.4 Updated architectural boundary

The intended direction is:

`Teacher (future Stage 39) -> WaxPrep-owned structured request -> selected ModelAdapter -> one configured gateway API -> gateway-configured upstream provider(s)`

The adapter must not know or hardcode a permanent AI-provider catalog, role/capability registry, or routing algorithm. A gateway model alias or route, if required by the selected API, must be supplied via reviewed operator-owned configuration and kept out of student-controlled input. The eventual selected gateway protocol is a concrete implementation dependency, even though the upstream provider remains configurable outside WaxPrep.

No production consumer currently calls `generate()`. This makes an integration test/transport test useful for proving protocol translation, but it does not establish production usefulness or justify deployment. Stage 31 should not claim multiple-provider capability until verified against the exact gateway release, API route and configured upstreams.

### 8.5 Additional official gateway sources

- [LiteLLM AI Gateway](https://docs.litellm.ai/docs/simple_proxy), [Docker quickstart and API example](https://docs.litellm.ai/docs/proxy/docker_quick_start), [provider matrix](https://docs.litellm.ai/docs/providers), [production best practices](https://docs.litellm.ai/docs/proxy/prod), [security best practices](https://docs.litellm.ai/docs/proxy/security_best_practices), [logging and message redaction](https://docs.litellm.ai/docs/proxy/logging), [virtual keys](https://docs.litellm.ai/docs/proxy/virtual_keys), [fallbacks/reliability](https://docs.litellm.ai/docs/proxy/reliability).
- [Vercel AI Gateway overview](https://vercel.com/docs/ai-gateway), [security/compliance entry point](https://vercel.com/docs/ai-gateway/security-and-compliance).
- [Portkey Universal API](https://portkey.ai/docs/product/ai-gateway/universal-api), [Portkey AI Gateway overview](https://portkey.ai/docs/product/ai-gateway).
- [OpenRouter quickstart](https://openrouter.ai/docs/quickstart), [provider routing](https://openrouter.ai/docs/guides/routing/provider-selection).

These official pages describe product features, not an independent security audit, availability guarantee, legal conclusion, data-processing approval, or compatibility test against WaxPrep’s desired request. Recheck them against a pinned release and the actual account/contract before any implementation or deployment approval.


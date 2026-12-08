# Stage 31 — Provider-Neutral Gateway Adapter Implementation Report

**Status:** Review (non-authoritative)  
**Owner:** Stage 31 model gateway adapter, its request contract evolution, configuration, lifecycle, tests and limits  
**Date:** 2026-12-04  
**Base inspected:** `561430f461e90003247c5d60870c1618e1ec139e`  
**Intended first consumer:** Teacher (Stage 39); no production caller is implemented

## Summary

With the user's explicit approval to begin Stage 31, this change implements one opt-in adapter for an OpenAI-compatible Chat Completions gateway API. It does **not** install/deploy a gateway, select an upstream AI provider, or add a second gateway inside WaxPrep. LiteLLM remains an initial gateway candidate from the research discussion; the code uses generic HTTPX and a generic gateway origin/route so another compatible gateway can be configured after its behavior and terms are reviewed.

The adapter preserves WaxPrep's provider-neutral `ModelAdapter` seam and keeps three internal request values distinct:

- `teacher_instructions`: required non-empty text;
- `student_message`: required non-empty text;
- `ci_context`: optional text, with `None` meaning no selected context.

The wire mapping sends instructions in a `system` message. It sends student text and CI context as separately named JSON properties inside the `user` message content. This avoids concatenating the three values into one unlabelled string. It is a specific adapter serialization, not a published WaxPrep wire contract or a guarantee that every upstream model will use the information identically. No separate CI confidence/uncertainty value exists in the current CI contract; this change does not invent one.

The response remains the Stage 29 one-text result plus `completed` / `incomplete`. The adapter maps Chat Completions `finish_reason="stop"` to completed and `finish_reason="length"` to incomplete. Other finish reasons and unsupported/non-text response shapes fail closed with a safe typed error.

## Implemented

- Added `GatewayModelAdapter` using the already-declared HTTPX dependency; no provider SDK or provider-branded API is added to core.
- Added optional `Settings` for enablement, origin-only gateway URL, operator-controlled route alias, `SecretStr` gateway credential, and a bounded request timeout. The adapter remains disabled by default; the fake remains the default.
- Gateway configuration requires HTTPS except IP-literal loopback HTTP in development/test; credentials are not embedded in URLs. Redirects are disabled. Student content cannot choose the destination or route.
- Added a structural lifecycle protocol for resource-owning model adapters. The app owns one reusable HTTPX client per application instance. Startup constructs the client but makes no network request; shutdown closes it. Readiness remains local.
- Mapped timeout, transport failure, authentication, authorization, rate limit, upstream/server failure, malformed responses, unsupported completion reasons, and empty/non-text results into the existing WaxPrep error taxonomy. No retries, fallback, stream, conversation state, or request-body logging are implemented.
- Added hermetic `MockTransport` tests for exact method, endpoint, authorization header shape, payload semantics, response mapping, status classes, timeouts/network errors, cancellation, no retry, lifecycle, and configuration/secret redaction.
- Updated Stage 29 request DTO consumers to the explicit three-field request; retained its response DTO.

## Deliberate boundaries and limitations

- No upstream provider, model, gateway deployment, region, account, live credential, or endpoint is configured or approved by this code change. It has not made a billable or live inference request.
- No application feature currently calls `ModelAdapter.generate()`. This is an adapter implementation, not an operational student tutor or production inference capability.
- The default `FakeModelAdapter` remains selected unless `WAXPREP_MODEL_GATEWAY_ENABLED=true` and all required gateway settings are supplied.
- No gateway installation, hosting, database, storage, or deployment provisioning is included.
- No in-app model catalogue, model identity/capability/role registry, selection or routing engine is added. Upstream provider configuration stays with the gateway operator.
- No gateway retries/fallbacks are enabled by WaxPrep. A gateway operator could configure those separately; duplicate billing, data transfer and semantics require review before enabling them.
- No prompts, outputs, credentials, raw response bodies or raw exception messages are intentionally logged or put into metric labels. Gateway/upstream logs and retention are outside WaxPrep's control and require deployment/privacy review before student data is sent.
- The request context has no confidence/uncertainty field. Teacher, CI, Notebook, persistence, token budgeting, tools, Judge and Stage 49 streaming remain outside this change.
- The response mapping supports only the tested Chat Completions text shape and two finish reasons. It does not claim capability parity among gateway upstreams.

## Configuration

The adapter is disabled by default. When deliberately enabled, supply all of:

- `WAXPREP_MODEL_GATEWAY_ENABLED=true`
- `WAXPREP_MODEL_GATEWAY_BASE_URL=https://<operator-controlled-gateway-origin>`
- `WAXPREP_MODEL_GATEWAY_ROUTE=<configured-gateway-alias>`
- `WAXPREP_MODEL_GATEWAY_API_KEY` from a protected deployment secret source
- Optional `WAXPREP_MODEL_GATEWAY_TIMEOUT_SECONDS` (default 60, bounded to 300)

HTTP is accepted only for IP-literal loopback during development/test. The URL must be an origin only, with no credentials, path, query or fragment. The route and credential are validated and are not derived from student input. No values are included in this report.

## Verification performed locally

- Focused contract, adapter, configuration, lifecycle/composition and related regression tests: **281 passed**.
- Ruff checks passed for changed Python files; mypy passed for the six changed source modules in the strict repository configuration.
- A full-suite run was attempted: **2,247 passed, 7 skipped, 9 xfailed, 39 failed** in this container. Many failures require the system `git` executable, which is unavailable here; the full-suite coverage result was **97.84%**, so the 100% coverage gate did not pass locally. These are not reported as a pass. Exact-head hosted checks and independent acceptance remain required.

The exact test commands/results and final PR head must be recorded after the full validation attempt. A passing mock transport test demonstrates adapter serialization/mapping only; it does not prove a gateway account, endpoint, upstream provider, data terms, availability, billing, response quality or production deployment.

## Follow-up gates

1. Team review of this implementation and contract extension.
2. Confirm the gateway-facing serialization and context semantics against a pinned gateway release and a reviewed upstream route before any live student data is used.
3. Review the actual gateway and upstream provider data processing, content logging/retention, region, credentials and operational ownership; do not assume self-hosting or a gateway's advertised defaults settle upstream terms.
4. Define CI-context uncertainty representation in the CI/Teacher contract when those roadmap stages are specified; do not infer a confidence score from context text.
5. Add no retry/fallback unless the product owner explicitly approves safety, duplicate-cost behavior, data-flow implications and tests.
6. Keep PR unmerged until team review, exact-head CI acceptance and independent acceptance all pass, and the user explicitly directs any merge.


### Gateway failure privacy limits

Model and embedding transport errors are translated without attaching the original
HTTPX error, which can retain requests and credentials. Model JSON and text
validation and both configured URL parser failures are similarly translated.
Embedding JSON/vector validation already suppresses the caught exception in
ordinary formatted traces. These protections preserve the bounded taxonomy and
retryability; they do not change the gateway status mapping or cancellation.

`from None` is not data erasure: an ambient caller exception can still be
retained as `__context__`, and the embedding JSON/vector exceptions remain
there too. Traceback frames can retain inputs, credentials and responses; never
capture frame locals or export raw exception objects. Other explicit gateway
status/validation errors still inherit ambient exception context, which may be
rendered if a caller logs them while handling another exception. The configured
HTTP typed-error handler logs bounded fields, and the managed telemetry span
disables automatic exception recording; other handlers, SDK instrumentation,
provider diagnostics and exporters require independent review. A synthetic
unexpected caller failure through the actual general HTTP handler has been
tested; it is not evidence of a real incident or of every call path.

# WaxPrep Configuration Reference — Stage 11

**Status:** Active — authoritative guidance.

## Overview

WaxPrep uses a single validated configuration model defined in `src/waxprep/config.py`.
All operational values are configured through `WAXPREP_` environment variables.
The same application binary runs in every environment; the hosting environment supplies
the appropriate values.

Configuration sources (in precedence order):

1. Explicit runtime or test overrides (where intentionally supported)
2. Operating-system environment variables
3. Local `.env` file
4. Validated development defaults

The application must not start with invalid configuration. Invalid configuration
produces a clear validation error without exposing secrets.

## Supported Settings

| Name | Environment Variable | Data Type | Default | Required in Production | Sensitive | Allowed Values / Validation | Purpose |
|------|---------------------|-----------|---------|----------------------|-----------|----------------------------|---------|
| Environment | `WAXPREP_ENVIRONMENT` | `Environment` enum | `development` | Yes — must be explicitly set | No | `development`, `test`, `staging`, `production` | Identifies the active deployment environment |
| Host | `WAXPREP_HOST` | `str` | `0.0.0.0` | Yes — must be explicitly set | No | Non-empty string | Network interface to bind the ASGI server to |
| Port | `WAXPREP_PORT` | `int` | `8000` | Yes — must be explicitly set | No | Integer 1–65535 | TCP port the ASGI server listens on |
| Log Level | `WAXPREP_LOG_LEVEL` | `LogLevel` enum | `INFO` | Yes — must be explicitly set | No | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` | Structured logging verbosity (case-insensitive) |

## Validation Rules

- **Environment**: Must be one of the four recognised values. Invalid values (including
  misspellings like `producon`) are rejected at startup with a `ValidationError`.
- **Host**: Must be a non-empty string. Whitespace-only values are rejected.
- **Port**: Must be an integer between 1 and 65535 inclusive. Zero, negative, floating-point,
  and non-numeric values are rejected.
- **Log Level**: Must be one of the five recognised levels. Values are normalised to uppercase,
  so `info` and `INFO` behave identically. Invalid values are rejected.
- **Defaults**: The development defaults themselves pass validation. The application cannot
  start with invalid defaults.
- **Production**: When `WAXPREP_ENVIRONMENT=production`, host, port, and log level must be
  supplied explicitly. Relying on development defaults in production is rejected.

## Configuration Source Precedence

1. **Explicit runtime/test overrides** — tests may set environment variables via monkeypatch.
   The running application receives values from the OS environment or `.env` file.
2. **OS environment variables** — `WAXPREP_*` variables set in the shell or container
   environment take precedence over the `.env` file.
3. **`.env` file** — A `.env` file in the working directory is loaded automatically by
   Pydantic Settings. This is for local development and controlled testing only.
4. **Validated defaults** — When no override is supplied, development defaults are used.

OS environment variables always win over `.env` file values.

Safe origin diagnostics are available via `Settings.configuration_sources()`, which reports
whether each field came from `environment`, `env_file`, or `default` without exposing values.

## Unknown Variable Detection

Pydantic Settings ignores unknown OS environment variables by default. This means a typo
such as `WAXPREP_PORRT=8000` would silently fall back to the default port without warning.

WaxPrep addresses this with an explicit check that inspects both the process environment and
the local `.env` file for unsupported `WAXPREP_` variables during `load_settings()`.
Known misspellings are mapped to their correct names and produce actionable warnings.

Known misspellings detected:

| Misspelled Variable | Correct Variable |
|---------------------|------------------|
| `WAXPREP_PORRT` | `WAXPREP_PORT` |
| `WAXPREP_ENVIRONMET` | `WAXPREP_ENVIRONMENT` |
| `WAXPREP_LOG_LEVEl` | `WAXPREP_LOG_LEVEL` |
| `WAXPREP_HOSTT` | `WAXPREP_HOST` |

Warnings are written to stderr with the prefix `WAXPREP_CONFIG_WARNING`. They include the
incorrect name, suggested correction, and source (`environment` or `env_file`). They never
include the variable's value.

Unrelated environment variables (e.g. `PATH`, `HOME`) are never flagged.

### Severity policy

- **Non-production**: unknown or misspelled `WAXPREP_` variables emit warnings; startup continues.
- **Production**: a known misspelling of a critical setting (`PORT`, `ENVIRONMENT`, `HOST`,
  `LOG_LEVEL`) blocks startup with a `ValueError` that names the misspelled variables only.

## Production Configuration Policy

Production deployments must:

- Explicitly set `WAXPREP_ENVIRONMENT=production`.
- Explicitly supply `WAXPREP_HOST`, `WAXPREP_PORT`, and `WAXPREP_LOG_LEVEL`.
- Never rely on development defaults for operational parameters.
- Correct any known critical misspellings before the process will start.

Database credentials are now represented by `WAXPREP_DATABASE_URL` as a
`SecretStr`; it is not logged or included in settings representations. Supply it
only through a protected secret source. Messaging credentials and product
integration secrets remain outside the current configuration model.

The optional PostgreSQL connection runtime is disabled by default. Enabling it
requires a URL and adds a mandatory database startup probe; it does not create
schema or run migrations. See [`DATABASE_ARCHITECTURE.md`](DATABASE_ARCHITECTURE.md).

## Stage 31 — Optional model gateway settings

The gateway adapter is disabled by default and does not make requests during
startup or readiness. When enabled, it uses the OpenAI-compatible Chat
Completions API surface at `/v1/chat/completions`; WaxPrep does not install a
gateway or select an upstream model provider.

| Variable | Type | Default | Required when enabled | Secret | Validation / effect |
|---|---|---:|---|---|---|
| `WAXPREP_MODEL_GATEWAY_ENABLED` | bool | `false` | no | no | Explicitly selects the optional gateway adapter; otherwise the fake remains selected. |
| `WAXPREP_MODEL_GATEWAY_BASE_URL` | `str` | — | yes | no | Origin-only HTTP(S) URL; HTTPS required except IP-literal loopback in development/test. No user-controlled destination. |
| `WAXPREP_MODEL_GATEWAY_ROUTE` | `str` | — | yes | no | Operator-configured gateway alias/route; one configured route, no WaxPrep routing policy. |
| `WAXPREP_MODEL_GATEWAY_API_KEY` | `SecretStr` | — | yes | **yes** | Gateway credential, required only when enabled; keep in protected secret storage. |
| `WAXPREP_MODEL_GATEWAY_TIMEOUT_SECONDS` | `float` | `60.0` | no | no | Positive, at most 300 seconds; applies to HTTP connect/read/write/pool timeout configuration. No automatic retry. |

When disabled, a supplied URL, route or API key is rejected instead of silently
ignored. The gateway credential is WaxPrep-to-gateway authentication; the
separately operated gateway may hold upstream provider credentials. No API key,
route or endpoint is supplied by this repository. Consult
[`STAGE_31_IMPLEMENTATION_REPORT.md`](STAGE_31_IMPLEMENTATION_REPORT.md) and
[`SECURITY_AND_SECRETS.md`](SECURITY_AND_SECRETS.md) before enabling it. Do not
send real student content until the gateway and every configured upstream's
retention, training, regional processing and logging behavior are reviewed.
The gateway may retry or route upstream according to its own configuration;
WaxPrep's adapter does neither and does not make those gateway policies safe by
itself.

Example (local development only; values are placeholders):

```dotenv
WAXPREP_MODEL_GATEWAY_ENABLED=true
WAXPREP_MODEL_GATEWAY_BASE_URL=http://127.0.0.1:4000
WAXPREP_MODEL_GATEWAY_ROUTE=teacher-route
WAXPREP_MODEL_GATEWAY_API_KEY=replace-with-a-local-test-secret
WAXPREP_MODEL_GATEWAY_TIMEOUT_SECONDS=60
```

Do not commit real values. The local HTTP exception is only for IP-literal loopback in
development/test; deployed environments require HTTPS.

## Stage 38 — Optional embedding provider settings

Embedding is a separate model capability from the Stage 31 text/chat adapter. It is disabled by default and does not contact a provider during startup. `WAXPREP_EMBEDDING_PROVIDER` identifies a composition-registered adapter factory; the built-in `openai_compatible` adapter only implements that wire format. Cohere/Voyage/local providers need their own factory/adapter and preserve their own request semantics; Anthropic does not offer a native embedding model according to its current documentation. Unknown provider identifiers fail closed rather than falling back to chat or guessing an API format.

| Variable | Type | Default | Required when enabled | Secret | Validation / effect |
|---|---|---:|---|---|---|
| `WAXPREP_EMBEDDING_GATEWAY_ENABLED` | bool | `false` | no | no | Explicitly enables a separate embeddings transport and lifecycle component. |
| `WAXPREP_EMBEDDING_PROVIDER` | str | `openai_compatible` | no | no | Provider-factory identity. New wire formats require a separately registered adapter. |
| `WAXPREP_EMBEDDING_GATEWAY_BASE_URL` | str | — | yes | no | Origin-only HTTPS URL; HTTP is accepted only for loopback in development/test. |
| `WAXPREP_EMBEDDING_GATEWAY_ROUTE` | str | — | yes | no | Operator-selected embedding model route, not the chat route. |
| `WAXPREP_EMBEDDING_GATEWAY_API_KEY` | SecretStr | — | yes | **yes** | Protected provider/gateway credential; redacted from settings and logs. |
| `WAXPREP_EMBEDDING_PROFILE_ID` | str | `operator-configured-v1` | no | no | Stable profile key partitioning incompatible vector spaces. |
| `WAXPREP_EMBEDDING_MODEL_VERSION` | str | `operator-configured` | no | no | Operator-supplied immutable model/version identifier; update only with a profile migration/reindex decision. |
| `WAXPREP_EMBEDDING_DIMENSIONS` | int | `768` | no | no | 1–2,000 for the initial PostgreSQL regular `vector` storage. Must match adapter output exactly. |
| `WAXPREP_EMBEDDING_OUTPUT_DIMENSIONS_PARAMETER` | bool | `false` | no | no | Sends dimensions only through provider adapters that support that field. |
| `WAXPREP_EMBEDDING_QUERY_PREFIX` / `WAXPREP_EMBEDDING_PASSAGE_PREFIX` | str | empty | no | no | Optional profile-specific input instructions for compatible adapters (e.g. local E5-style serving). |
| `WAXPREP_EMBEDDING_MAX_INPUT_CHARACTERS` | int | `8000` | no | no | 1–100,000; content chunks account for configured passage prefix. Character cap is not token accounting. |
| `WAXPREP_EMBEDDING_BATCH_SIZE` | int | `32` | no | no | Bounded batches of 1–64 inputs. |
| `WAXPREP_EMBEDDING_CHUNK_OVERLAP_CHARACTERS` | int | `200` | no | no | Must be smaller than max input; chunk spans are retained as half-open source offsets. |
| `WAXPREP_EMBEDDING_GATEWAY_TIMEOUT_SECONDS` | float | `30.0` | no | no | Positive, at most 300 seconds; no automatic retries. |

When disabled, provider URL, model route and credential values are rejected rather than ignored. The migration requires server-side pgvector files to be installed and an appropriately privileged migration identity; normal application queries do not install extensions. Review provider retention, training, residency, costs and data-protection terms before any real student text is sent. Embeddings are derived student data, not anonymous data. See [`STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md`](STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md).

## Stage 21 — PostgreSQL connection settings

| Variable | Type | Default | Required | Secret | Validation / effect |
|---|---|---:|---|---|---|
| `WAXPREP_DATABASE_ENABLED` | bool | `false` | no | no | Explicit opt-in. When true, a URL is mandatory and the database lifecycle component must pass its startup probe. |
| `WAXPREP_DATABASE_URL` | `SecretStr` | — | when enabled | **yes** | PostgreSQL URL using `postgresql://`, `postgres://`, or `postgresql+asyncpg://`. The first two forms normalize to asyncpg. |
| `WAXPREP_DATABASE_POOL_SIZE` | int | `5` | no | no | 1–100 persistent pool connections per process. |
| `WAXPREP_DATABASE_MAX_OVERFLOW` | int | `5` | no | no | 0–100 temporary overflow connections per process. |
| `WAXPREP_DATABASE_POOL_TIMEOUT_SECONDS` | float | `10.0` | no | no | Must be positive and at most 300 seconds. |
| `WAXPREP_DATABASE_POOL_RECYCLE_SECONDS` | int | `1800` | no | no | 0–86400; 0 requests no connection recycling. |
| `WAXPREP_DATABASE_CONNECT_TIMEOUT_SECONDS` | int | `5` | no | no | 1–120 seconds, passed to asyncpg. |
| `WAXPREP_DATABASE_TLS_MODE` | enum | `verify-full` | no | no | asyncpg TLS mode: `disable` or `verify-full`. The default validates CA and hostname; disabling TLS should be restricted to local development. |

The total per-process connection ceiling is `pool_size + max_overflow`. Multiply
by the number of worker/application processes and replicas when budgeting server
connections. Pool settings are defaults, not capacity guarantees. The password
must be URL-escaped when embedded in a URL. Prefer a managed secret value and
avoid placing it in shell history. The adapter does not enforce production TLS,
role privileges, schema version, or runtime health after the startup probe; see
the database architecture and later-stage security/operations requirements.

Example (dummy local credentials only; do not use in a deployed environment):

```bash
WAXPREP_DATABASE_ENABLED=true
WAXPREP_DATABASE_URL='postgresql+asyncpg://waxprep:local-only@127.0.0.1:5432/waxprep'
```

## Error Handling

| Situation | Outcome |
|-----------|---------|
| Valid configuration supplied | Application starts normally |
| Invalid environment name | `ValidationError` at startup; application does not start |
| Invalid log level | `ValidationError` at startup; application does not start |
| Port out of range | `ValidationError` at startup; application does not start |
| Non-integer port | `ValidationError` at startup; application does not start |
| Empty host | `ValidationError` at startup; application does not start |
| Production missing explicit host/port/log level | `ValidationError` at startup; application does not start |
| Misspelled `WAXPREP_` variable (non-production) | Warning printed to stderr; application continues with default |
| Critical misspelling in production | `ValueError` at startup; application does not start |
| Unknown `WAXPREP_` variable | Warning printed to stderr; application continues with default |

Validation errors and warnings do not expose secret values. Messages reference the field or
variable name and the rule that was violated — never the configured value.

## Files

- `src/waxprep/config.py` — Settings model, validation, unknown-variable detection, source diagnostics
- `.env.example` — Safe example with non-secret development defaults
- `.env` — Local overrides (excluded from Git via `.gitignore`)
- `tests/configuration/test_config.py` — Comprehensive configuration tests

## Quick Reference

The canonical startup method is `python -m waxprep.main` (or the `waxprep`
console script). It applies the validated `WAXPREP_HOST` and `WAXPREP_PORT` to
the actual Uvicorn listener.

```bash
# Development defaults (no environment variables needed)
uv run python -m waxprep.main

# Override via environment — the server binds 0.0.0.0:9000
WAXPREP_ENVIRONMENT=staging WAXPREP_PORT=9000 \
  uv run python -m waxprep.main

# Production (all operational settings must be explicit)
WAXPREP_ENVIRONMENT=production \
WAXPREP_HOST=0.0.0.0 \
WAXPREP_PORT=8000 \
WAXPREP_LOG_LEVEL=info \
  uv run python -m waxprep.main

# With .env file (copy .env.example to .env and edit)
cp .env.example .env
uv run python -m waxprep.main
```

Invoking `uvicorn waxprep.main:get_app` directly is supported for debugging and
auto-reload, but Uvicorn's own `--host`/`--port` defaults apply unless you pass
them explicitly. Use the entrypoint above for deployments.

---

## Stages 12–14 settings

Canonical catalogue. `ENVIRONMENT_SETUP.md` links here rather than repeating it.

| Variable | Type | Default | Required | Secret | Notes |
|---|---|---|---|---|---|
| `WAXPREP_TELEMETRY_ENABLED` | bool | `false` | no | no | Master switch for OpenTelemetry export |
| `WAXPREP_TELEMETRY_ENDPOINT` | str | — | **yes when enabled** | no | OTLP/HTTP trace endpoint |
| `WAXPREP_TELEMETRY_METRICS_ENDPOINT` | str | — | no | no | OTLP/HTTP metrics endpoint; defaults to the trace endpoint with `/v1/traces` → `/v1/metrics` |
| `WAXPREP_TELEMETRY_SAMPLE_RATIO` | float | `1.0` | no | no | 0.0–1.0; out of range fails startup |
| `WAXPREP_TELEMETRY_AUTH_TOKEN` | secret | — | conditional | **yes** | `SecretStr`; sent as a `Bearer` header on both OTLP exporters, never logged/serialized |
| `WAXPREP_LOG_JSON` | bool | `true` | no | no | `false` = console output for local dev |

### Validation rules added in these stages

- `telemetry_sample_ratio` outside `0.0–1.0` → validation error naming the field.
- `telemetry_enabled=true` with an empty endpoint → startup refused with a clear
  message. An explicitly enabled exporter without a destination is a
  configuration mistake, not something to ignore silently.
- A **missing SDK** while telemetry is enabled is *not* a startup failure: it
  degrades to `sdk_unavailable` and logs the reason. Packaging state must not
  block boot.

### Metrics endpoint and authentication behaviour

When enabled, telemetry builds real OTLP trace **and** metrics pipelines. If
`WAXPREP_TELEMETRY_METRICS_ENDPOINT` is omitted, the metrics exporter reuses
`WAXPREP_TELEMETRY_ENDPOINT`: a full `/v1/traces` URL becomes `/v1/metrics`, and a
bare base URL is passed through so the exporter appends the signal path itself.
A non-empty `WAXPREP_TELEMETRY_AUTH_TOKEN` is sent as
`Authorization: Bearer <token>` on both exporters; the value is never logged,
serialized, or included in `repr()`.

### Python support range

`pyproject.toml` declares `requires-python = ">=3.14,<3.15"`. Only Python 3.14 is
supported and tested. The previous open-ended `>=3.14` declaration implied 3.15
compatibility that dependency resolution (notably Semgrep's OpenTelemetry
constraint) does not provide, which broke Dependabot. Widen the range only after
the toolchain resolves and CI tests the new version.

### What is deliberately *not* configurable

There is no setting to disable redaction, to log request bodies, or to raise
metric cardinality. Those are safety properties, not operator preferences.

## Readiness reason vocabulary

`GET /health/readiness` returns `503` with a `reason` drawn from a closed set of
constants in `src/waxprep/main.py`. This vocabulary is part of the operational
contract; treat it as stable and documented.

| Constant | Value | Raised when |
|---|---|---|
| `READINESS_LIFECYCLE_NOT_READY` | `lifecycle_not_ready` | Lifecycle is not `READY` (not started, draining, stopping, stopped or failed) |
| `READINESS_CONFIGURATION_NOT_LOADED` | `configuration_not_loaded` | `settings.environment` is absent or empty |
| `READINESS_REGISTRIES_NOT_INITIALIZED` | `registries_not_initialized` | App state missing, or the registries component never became ready |
| `READINESS_CHANNEL_NOT_INITIALIZED` | `channel_registry_not_initialized` | The expected channel adapter is not registered |
| `READINESS_MODEL_NOT_INITIALIZED` | `model_registry_not_initialized` | The expected model adapter is not registered |
| `READINESS_TOOL_NOT_INITIALIZED` | `tool_registry_not_initialized` | The expected tool adapter is not registered |

Operational interpretation of each reason:
[`docs/OPERATIONS_RUNBOOK.md`](OPERATIONS_RUNBOOK.md#1-first-five-minutes).
Lifecycle state transitions:
[`docs/LIFECYCLE_OPERATIONS.md`](LIFECYCLE_OPERATIONS.md).

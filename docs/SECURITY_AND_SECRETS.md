# Security and Secret Management (Stage 12)

**Status:** Active — authoritative guidance.

**Owner:** Secret lifecycle, credential classification, redaction policy, incident response.
**Does not cover:** CI workflow implementation (see `CI_SECURITY.md`) or telemetry export (see `OBSERVABILITY_AND_LOGGING.md`).

---

## 1. Classification

WaxPrep separates three things that are often conflated:

| Class | Example | Handling |
|---|---|---|
| **Operational configuration** | `WAXPREP_HOST`, `WAXPREP_PORT`, `WAXPREP_LOG_LEVEL` | Ordinary settings. May appear in logs and docs. |
| **Secret** | API key, DB password, webhook signing secret, OTLP auth token | `SecretStr`-typed. Never logged, serialized, or committed. |
| **Secret metadata** | Name, purpose, owner, rotation interval | Safe to document. Never includes the value. |

Everything a secret needs is declared in `src/waxprep/config.py` using
`pydantic.SecretStr`. That type masks the value in `repr()`, `model_dump()`,
`model_dump_json()` and `str()`. The raw value can be obtained via an explicit `.get_secret_value()` call;
validation and consuming adapters may each do so. Masking is not an access
control or a guarantee that every sink or custom serializer is safe.

## 2. Source precedence

Highest priority first:

1. **OS environment variables** — injected by the hosting platform's protected
   variable store. This is the production path.
2. **Local `.env` file** — for development and controlled testing. Listed in
   `.gitignore` and never committed. The loader does not prohibit a dotenv file
   in production; excluding it there is deployment policy, not an enforced gate.
3. **Validated defaults** — optional credentials may be absent. When an enabled
   integration requires a credential, validation rejects a missing value.

`Settings` does not configure a mounted-secret directory or a per-secret file
source. A platform using mounted files must explicitly arrange for their values
to reach the process environment through a separately secured deployment
mechanism; mounting a file alone does not configure WaxPrep. Do not assume
that such a mechanism is provided by this repository.

There is deliberately **no secret in source, `pyproject.toml`, docs, committed
YAML/JSON, test snapshots, or issue text.** `.env.example` contains placeholders
only.

## 3. Where secrets must never appear

Redaction is defence-in-depth, not the primary control. Callers are expected not
to emit secrets at all. `src/waxprep/secrets/redaction.py` is integrated into
configured logging, but does not automatically intercept every output sink.
Other surfaces need their own safe-message contracts and explicit redaction.

Blocked sinks: application logs, trace attributes and span events, metric
labels, HTTP error responses, health/readiness payloads, CLI diagnostics,
exception messages surfaced publicly, and test snapshots.

### Redaction layers

1. **Key-name matching** — `password`, `api_key`, `x-api-key`, `client_secret`,
   `private_key`, `authorization`, `cookie`, `dsn`, `database_url`, …
   Separators are normalised, so `x-api-key`, `x_api_key` and `X Api Key` all
   match.
2. **Structural shapes inside strings** — `Bearer <token>`, `user:pass@` URL
   segments, `KEY=value` assignments, PEM blocks, and well-known provider token
   prefixes (GitHub, Slack, AWS, Google, Stripe, JWTs).
3. **Recursive container walking** with a depth and item budget, so a
   pathological payload cannot hang the process. A recognised PEM private-key
   header without a closing marker inside the bounded string is redacted through
   the end of that string, rather than emitting an incomplete key body.

Replacement is by a single `[REDACTED]` marker — never a partial mask, because a
partial mask of a short secret still leaks most of it.

Deliberate non-goals: redaction is **not** a substitute for access control,
rotation, or incident response. It also does not redact every word containing
`key` or `token`, because over-redaction destroys the diagnostics operators need.

## Identity, authorization and privacy boundary

WAX IDs and tenant IDs are not credentials. A typed request scope is not proof of authentication. Follow [`DATA_SECURITY_AND_PRIVACY.md`](DATA_SECURITY_AND_PRIVACY.md) for the Stage 26 authorization, RLS, encryption, logging and privacy limits; follow [`IDENTITY_AND_TENANCY.md`](IDENTITY_AND_TENANCY.md) for provider-subject ownership.

## 4. Secret inventory

Runtime credentials are optional by default; enabled integrations may require
them. The repository cannot establish which secrets are configured in a deployed
environment. This table registers implemented settings and future candidates;
add a row **before** wiring a new credential.

| Name | Purpose | Owner | Environments | Status | Rotation | Revocation | Notes |
|---|---|---|---|---|---|---|---|
| `WAXPREP_TELEMETRY_AUTH_TOKEN` | OTLP exporter credential | Platform/SRE | staging, production (only if the collector requires auth) | **Active** — wired into both OTLP exporters as `Authorization: Bearer <token>` | Rotate with the collector's credential; prefer short-lived tokens | Revoke at the collector, update the protected platform variable and restart; verify collector access policy and rejected exports | Optional. Absence is not an error; no header is sent. Whether unauthenticated exports are rejected depends on the collector. `SecretStr` masks routine representations; do not log or serialize the raw value. |
| `WAXPREP_MODEL_GATEWAY_API_KEY` | Authenticate WaxPrep to an explicitly configured model gateway | Platform/SRE | Only an environment that explicitly enables the adapter | **Implemented optional setting; deployment configuration unknown** | Rotate/revoke with the gateway operator; update protected variable and restart, then verify the old key is rejected | Remove/revoke in the gateway and deployment secret store | `SecretStr`; required only with `WAXPREP_MODEL_GATEWAY_ENABLED=true`; never commit or log. Gateway credentials are distinct from any upstream provider keys held by the gateway. Student text leaves WaxPrep when inference is invoked; the gateway and configured upstream providers have separate data-handling terms and retention. |
| `WAXPREP_EMBEDDING_GATEWAY_API_KEY` | Authenticate to the separately configured embeddings endpoint | Platform/SRE | Only an environment enabling the adapter | **Implemented optional setting; deployment configuration unknown** | Rotate with endpoint operator; update protected variable and restart | Revoke at endpoint and remove deployment secret | `SecretStr`; required when the embedding gateway is enabled. |
| `WAXPREP_DATABASE_URL` | PostgreSQL connection URL, potentially including credentials | Platform/SRE | Only an environment enabling PostgreSQL | **Implemented optional setting; deployment configuration unknown** | Rotate credentials with database operator; update protected URL and restart | Revoke the database credential and remove deployment secret | `SecretStr`; required when the database is enabled. |
| *(future)* channel webhook secret | Inbound verification | — | — | Not implemented | — | — | Do not create until a channel integration exists. |

**Rule:** do not list a hypothetical secret as active. Mark future candidates
explicitly as future.

## 5. Rotation and revocation

For any credential that supports rotation:

1. Issue the new credential at the provider (keep the old one valid).
2. Update the platform's protected variable store.
3. Deploy or restart so the process picks up the new value.
4. **Verify** the new credential works (successful export / successful call).
5. Revoke the old credential at the provider.
6. Record rotation metadata (date, operator, reason) — **never the value**.
7. Confirm the old credential now fails with a classified error.

**Rollback limit:** re-enabling a *compromised* credential is not an acceptable
rollback. Fix forward instead. The desired handling is a classified failure
(`AuthenticationError`/`ProviderRejectedError`) without retrying a permanent
authentication failure. `RetryPolicy` only retries `TRANSIENT` categories, but
is an opt-in helper rather than a guarantee for every call site. The Notebook
embedding worker currently catches general exceptions and schedules bounded
retries, including potentially permanent failures; verify and remediate that
path separately rather than assuming the policy is enforced there.

## 6. Encryption keys

WaxPrep does not yet encrypt application data itself. **Do not** introduce
encryption infrastructure speculatively. When a real use case exists, require a
separate design covering key generation and entropy, algorithm and purpose, key
versioning, envelope encryption, rotation and re-encryption, backup/recovery, and
compromise response. Never reuse a general API key as an encryption key merely
because it is available.

## 7. Incident response — accidental exposure

1. **Revoke first, investigate second.** Revoke the credential at the provider.
2. Assume compromise; do not rely on deleting the commit alone.
3. Purge the value from logs/traces if the platform supports deletion, and
   shorten retention for affected windows.
4. Rotate every credential that could have been co-located.
5. Record a post-incident note: what leaked, blast radius, detection path,
   and the control that failed.
6. Add a regression test that would have caught it.

## 8. Verification

Covered by `tests/secrets/test_redaction.py`,
`tests/observability/test_logging.py`, and
`tests/configuration/test_stage12_14_settings.py`, including:

- secrets masked in `repr()`, `model_dump()` and `model_dump_json()`
- sentinel values absent from startup logs and tracebacks, including a JSON
  stdlib record with exception and stack information
- bearer tokens, URL credentials, PEM blocks and provider tokens redacted
- unrelated safe values **not** destroyed
- depth/item budgets bound adversarial payloads

Public HTTP responses are asserted to contain no traceback, file path, exception
class, or exception message (see `tests/integration/test_stage12_15_integration.py`).

### Bounded authorization-scheme redaction

The logging redactor also scrubs any nonempty visible `Bearer` or `Basic`
credential, including a short prefix left by the string length limit. A truncated
URL authority with a colon is also masked even before the `@` is visible; this
can conservatively mask an ordinary host and port. This is conservative and can
redact ordinary prose following the authorization-scheme words. Pattern
redaction remains defense in depth: do not put credentials into logs, prompts,
traces, metrics, exceptions, URLs, or ordinary artifacts. Arbitrary secrets and
other partial structural patterns are not guaranteed to be recognized.

The configured root handler applies redaction to its records, and the configured
structlog processor redacts event fields before rendering. Independently attached
handlers, custom loggers, other exporters and traces are not automatically
covered by that handler; verify each sink and never rely on masking as an
egress boundary. A later pass may clip the replacement marker itself.

### Quoted assignment hardening

Recognized quoted sensitive header and assignment values are consumed through
an unescaped closing quote or the end of the bounded string, including escaped
quotes and incomplete values. This can over-redact subsequent text if a value
is malformed. It is still not general secret discovery: arbitrary object
representations, unrecognized field names, truncated markers, separate sinks,
and independently configured handlers require their own controls.
A second redaction pass over a previously redacted sensitive header may consume
additional safe text on the same line; the header path is not idempotent.

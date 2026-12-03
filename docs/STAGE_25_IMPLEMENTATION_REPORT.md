# Stage 25 Implementation Report — Identity and Tenant Ownership

**Status:** Historical — current identity contract is [`IDENTITY_AND_TENANCY.md`](IDENTITY_AND_TENANCY.md).
**Date:** 2026-12-03
**Baseline:** `765e01186718dec4c9f7b5d572cbac3d8a5cc7e1` (`main` after Stage 24 merge)

## Research and design

The provided Stage 25 brief distinguishes WAX ID generation from internal identity, tenant scope, membership and provider-issued identity. Research reviewed Python 3.14 UUIDv7, OIDC issuer/subject semantics, PostgreSQL constraint and RLS behavior, plus the current migration and architecture boundaries.

The implementation keeps a small initial model: principal, namespaced external identity, tenant and membership. Exact `(issuer, subject_type, subject)` uniqueness; first enrollment is atomic; linking does not transfer mappings; tenant access requires active membership. It does not infer identities from personal profile fields.

## Changes

- Switched new WAX ID generation to stdlib UUIDv7; kept all-version parsing compatibility.
- Added provider-neutral `waxprep.identity` value objects, errors and use-case-shaped repository protocol, fenced from database-provider imports.
- Added PostgreSQL identity metadata, Alembic migration and `PostgresIdentityRepository` for resolve/enroll, safe linking, new-tenant ownership and membership authorization.
- Added unit and live PostgreSQL 18/19 tests for provider namespace, UUIDs, concurrent enrollment, safe linking/conflicts and tenant access.
- Updated README, access/database/architecture/security/migration docs, tests index and documentation index.

## Explicit limits

No token/provider verification, authentication/session, login, profiles, invitations, account merging, content RLS, role provisioning, retention/encryption/deletion pipeline, audit trail, or user-facing flow. The verified-identity object is not proof by itself; the upstream caller must verify provider control. The membership method is not production content isolation on its own.

## Verification evidence

- Focused identity, migration and repository tests: **39 passed, 2 skipped**; the two skips require PostgreSQL service URLs not available locally.
- Hermetic identity-repository unit tests achieve **100% line and branch coverage** for `waxprep.database.identity`.
- Architecture and configuration tests: **145 passed**.
- The full unit directory selection was terminated by the sandbox at 25% (exit 137); no full unit-suite result is claimed. A separate full-suite attempt exceeded the command window without producing final counts.
- Ruff check/format: passed (224 files formatted); mypy: passed (117 files); Import Linter: 12 kept, 0 broken; documentation integrity: 71 Markdown docs passed.
- Alembic revision graph: one head, `25a000000000`; offline `upgrade head --sql` produced the identity tables and unique external identity index.
- Lockfile, workflow audit and dependency trust check: passed; zero dependency findings.
- Full local `pytest tests/` exceeded the local command time window and produced no final report; no full-suite pass is claimed.
- Hosted PR CI run **47179725983** passed the PostgreSQL 18/19 identity/migration job, 100% coverage gate, static quality, all test-category jobs, exploration, smoke test, and independent acceptance on implementation commit `d568ccc0ae26ed56d2df30d6dd27c573dc038ab6`. The PR checks provide separate acceptance evidence bound to each later commit; consult the current PR check summary for final-head status.

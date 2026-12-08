# Identity and Tenancy — Stage 25

**Status:** Active — authoritative for internal principal, external identity, tenant ownership and membership checks
**Owner:** Identity records and ownership boundary; provider authentication and deployment security remain external
**Research checked:** 2026-12-03

## Stage decision

WAX ID is an opaque internal identifier, not proof of who someone is, ownership, or permission. This stage establishes a minimal identity domain with four distinct concepts:

- **Principal:** stable, account-bearing internal identity. It has a WAX ID and lifecycle status, not a profile.
- **External identity:** provider namespace plus opaque subject mapped to one principal.
- **Tenant:** independent data-ownership scope with its own WAX ID.
- **Membership:** explicit principal-to-tenant relationship, initially `owner` or `member`, and `active` or `revoked`.

First resolution of a verified external identity atomically creates a principal, a distinct personal tenant, an owner membership and the mapping. One principal may have multiple tenants. No `Account` table duplicates the principal, and no student profile is required.

## WAX ID and provider subject

`generate_id()` now calls Python 3.14's standard-library `uuid.uuid7()` directly. New internal IDs use UUIDv7; no optional package or silent UUIDv4 fallback remains. `is_valid_id()` continues accepting any parseable UUID version for stored identifiers. A valid WAX ID is never an authorization check.

An external key is the exact case-sensitive `(issuer, subject_type, subject)` tuple. For OIDC, use verified `iss` and opaque `sub`; email/name/username are not account merge keys. For a future Telegram adapter, distinguish a user ID from chat ID and reject updates without a verified user actor. No display names, email, username, tokens, or profile claims are stored. A unique DB index prevents one external identity mapping to multiple principals, including concurrent enrollment races.

`VerifiedExternalIdentity` is a trust-boundary value type, **not** a verifier. The caller must authenticate/verify provider proof before constructing/passing it. This stage does not implement OIDC, JWT/signature/nonce/audience checks, passwords, login/session tokens, messaging bots, recovery, verification challenges, or linking UX.

## Operations and authorization

`PostgresIdentityRepository` uses the existing `PostgresDatabase.transaction()` scope:

- `resolve_or_enroll()` atomically creates the identity graph once; concurrent contenders re-read the winner's mapping after a unique-key conflict.
- `link_external_identity()` is idempotent for an existing link to the same authenticated principal. A link owned by another principal is rejected; no transfer, silent merge, or matching by personal details.
- `create_tenant()` creates an independent tenant and owner membership for an active principal.
- `authorize_tenant_access()` requires both an active principal and active membership in the exact requested tenant. An identifier supplied by a client is only a requested scope, not proof of access.

A later data operation must derive the principal from the trusted authentication boundary and check active membership in the same operation/transaction (or use a reviewed DB enforcement policy). The standalone access check is not a durable authorization token. Tenant-owned future queries must include the authorized tenant in their predicates; identity membership does not grant all resource-level permissions.

## Database constraints and row security

The Alembic revision creates `principals`, `tenants`, `tenant_memberships`, and `external_identities` in `waxprep`. DB constraints enforce lifecycle/role enumerations, foreign-key references, unique `(tenant_id, principal_id)` membership, and exact external-identity namespace uniqueness. The Stage 25 identity revision itself does not create profile, conversation, message or learning-content tables; later revisions add conversation and other bounded resource tables.

The checked-in identity-table revision does not configure RLS or provision a production runtime role; deployed roles, policies and grants have not been established here. Stage 26 adds transaction-local context and a disposable PostgreSQL RLS probe under a non-owner restricted test login. Stage 27 object metadata, Stage 33 conversation history and Stage 33B relationship-discovery and cross-source-link tables have migration-defined forced owner/tenant RLS policies and restricted-role integration test definitions; those tests do not provision production roles or authenticate requests, and definitions alone do not prove a hosted run passed. Table owners normally bypass policies unless the table is forced; superusers and roles with `BYPASSRLS` bypass them even when forced. A custom app-set GUC is not authentication and does not protect against arbitrary SQL or a compromised app process. New tenant-owned resource tables must specify default-deny/forced RLS, ownership/resource checks, real runtime grants and hosted adversarial tests in their schema-owning stage.

## Privacy and deferred work

Only pseudonymous provider subject identifiers needed to resolve an account and internal IDs/timestamps are stored. No provider token or profile data is accepted as a field. Never infer identity from names, emails, usernames, message text, chat ID or a client-supplied WAX ID. Linking requires upstream proof of the external subject and authenticated context for the target principal.

Deferred: student profile, login/auth provider integration, external subject proof, invitations, school/org admin, role hierarchy, account merging, membership management API, access token/session, end-to-end request authentication, production application of resource-table RLS and DB role provisioning, child-student privacy classification, application encryption/key management, retention/deletion, durable audit trail, incident response and UX. Stage 26's scope helper and RLS test fixture do not change these limits; see [`DATA_SECURITY_AND_PRIVACY.md`](DATA_SECURITY_AND_PRIVACY.md). This is an identity persistence foundation, not production authentication or a complete tenant isolation guarantee.

## Verification

- Unit tests assert standard-library UUIDv7 generation/order, old UUID-version parsing, exact namespaced-value preservation, and invalid/overlength identity component rejection.
- Required PostgreSQL 18/19 migration integration verifies Alembic metadata, concurrent first enrollment, idempotent resolution, namespace and subject-type separation, explicit linking, no-transfer conflict, multi-tenant ownership, membership/cross-tenant denial and inactive-principal denial; it downgrades its isolated CI database afterward.
- The destructive downgrade is only for an isolated CI database, not production data recovery. Alembic remains an explicit operator/deployment action, not app startup.

## Primary sources

- [OpenID Connect Core 1.0](https://openid.net/specs/openid-connect-core-1_0.html), issuer/subject claims and claim stability/uniqueness.
- [Telegram Bot API Message](https://core.telegram.org/bots/api#message): sender may be optional; `User` and `Chat` are separate object types.
- Python 3.14 [`uuid`](https://docs.python.org/3.14/library/uuid.html): `uuid.uuid7()` and parsing UUIDs independent of version.
- PostgreSQL [constraints](https://www.postgresql.org/docs/current/ddl-constraints.html) and [row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html), including owner and BYPASSRLS behavior.

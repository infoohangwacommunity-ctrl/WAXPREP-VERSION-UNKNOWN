# Data Security and Privacy — Stage 26

**Status:** Active — authoritative security/privacy engineering boundary for the current data foundation  
**Owner:** Trust boundaries, request authorization scope, database isolation requirements and privacy-by-design constraints  
**Research checked:** 2026-12-03 against PostgreSQL 19 docs, Nigeria Data Protection Act 2023, NDPC GAID 2025, OWASP guidance and the repository at `975bad55c8ec787d0533444e6a4d7c618cb9a239`

## Stage boundary

Stage 26 is a security and privacy engineering foundation, not proof of production student-data processing. The current schema has principal, tenant, membership and provider-subject identity records, Stage 27 object metadata, Stage 33 private conversation history, Stage 33B source-linked candidates/links, and Stage 35/36 owner-scoped derived Notebook notes and relationship claims/evidence with forced RLS. Stage 38 also defines PostgreSQL/pgvector derived Notebook-revision embeddings and work records; these can be sensitive derived data if populated. Notebook text, source excerpts and relationship provenance are derived personal data if real personal sources are supplied. The repository does not define a student profile, authenticated producer/ingress or document-processing feature. The repository alone does not establish a configured production gateway, an approved live student-data model path, a production database deployment or production records. `SecurityContext` is scope after a trusted boundary, not authentication.

The Stage 26 code adds a provider-neutral immutable `SecurityContext` and `PostgresDatabase.authorized_transaction()`. The latter clears prior scope, checks that the exact principal is active and has an active membership in the requested tenant inside the same database transaction, then installs transaction-local PostgreSQL settings for RLS-aware queries. It deliberately does not lock membership rows: PostgreSQL row-locking SELECT also requires UPDATE privilege, which a restricted runtime identity should not receive on identity tables merely to hold a lock. Membership is checked at operation entry; later protected-table policies should also include live authorization predicates where revocation must affect an already-open transaction. Ordinary infrastructure `transaction()` explicitly clears the settings and is not for future tenant-owned data access.

A `SecurityContext` is **not authentication, a credential, or an unforgeable capability**. No current request path derives a principal from a verified provider proof. A future caller must obtain the principal from a real authentication verifier and must not accept a user-supplied WAX ID or principal UUID as proof. The database adapter rechecks active membership, but cannot establish who is making the request.

## Current data inventory and classification

| Current item | Classification and risk | Existing handling / limit |
|---|---|---|
| Principal WAX ID, lifecycle status and timestamp | Pseudonymous account data; linkable when combined with mappings | Internal UUID and status only; no profile or learning record |
| External issuer, subject type and provider subject | Potential personal data even if pseudonymous; can identify/link an individual | Needed for identity resolution; no provider tokens, names, emails or profile claims are stored |
| Tenant ID and principal membership/role/status | Relationship and access-control data | Unique tenant/principal relationship; current repository checks active membership. Owner-scoped content schemas exist, but schema alone does not establish production records |
| `WAXPREP_DATABASE_URL`, telemetry credentials | Operational secrets | `SecretStr` and redaction controls; do not log or commit values |
| Request/correlation ID and telemetry | Operational metadata, may itself be linkable | Existing structured observability; correlation IDs are not identity or authorization evidence |
| Conversation-history text columns | Schema exists for original participant/assistant text, but no production conversation rows or authenticated caller are configured | Potentially personal if populated; minimize and review actual processing, access, provider use and lifecycle before real collection |
| Derived Notebook text, revisions, relationship claims/evidence and provenance references | Stage 35/36 internal schema/domain exists; no production records/population | Minimize stored content; source refs remain owner-scoped; Notebook-only deletion does not erase source stores/backups; review classification and provider/privacy requirements before any live-data processing |
| Student profiles, other learning records, files, prompts and model inputs | No product records or production producer are configured beyond Notebook's internal schema | Must be separately classified and minimized before collection/provider integration |

Do not infer from the existence of identity tables that WaxPrep currently holds a student profile or learning history. Data classification must be revisited when a real product data flow is proposed.

## Threat model

### Assets

- Confidentiality and integrity of identity mappings, tenant membership and future student-owned records.
- Correct binding of a request or delayed job to the authenticated principal and authorized tenant.
- Database credentials, provider proof, application/model context and future encryption keys.
- Availability and trustworthy, minimally revealing security diagnostics.

### Threats in scope

- Horizontal object-level access: a caller changes an object, tenant or principal identifier to reach another student's record.
- Missing or inconsistent tenant/owner predicates; accidental cross-student result joins.
- Stale or revoked membership, suspended principal, privilege escalation, impersonation or forged identity context.
- Connection-pool/session state leaking between asynchronous requests; cancellation, retry or worker reuse carrying stale scope.
- RLS disabled, incomplete or bypassed by an owner, superuser, `BYPASSRLS` role, unsafe grant or table-wide operation.
- Sensitive data copied into prompts, logs, errors, caches, retrieval results, embeddings or an external provider without authorization or need.
- Credential compromise, SQL injection, compromised application process, overbroad operator access and inadequate incident visibility.

### Trust boundaries and assumptions

- External identity proof must be verified by a future provider adapter before a principal ID is trusted. Stage 25's `VerifiedExternalIdentity` is a value object and does not verify a token or account control.
- The application process and code constructing `SecurityContext` are trusted by `authorized_transaction()`. The current repo has no incoming identity-verification path, so it cannot yet meet that assumption end to end.
- The DB TLS default is `verify-full` for the configured PostgreSQL connection. This code does not provision TLS for every future service link, database-volume encryption, backups, key management or a production network.
- A test role and ephemeral RLS fixture prove the behavior tested on CI's PostgreSQL images; they are not production deployment role provisioning or proof against compromised app code.

## Authorization contract

1. Authenticate first: derive the principal only from a verified, trusted identity boundary. A WAX ID, tenant ID or client-supplied principal ID is an identifier, never proof.
2. Deny by default. Validate the current principal status and active membership in the exact tenant for each protected unit of work.
3. Use `async with postgres_database.authorized_transaction(SecurityContext(principal_id, tenant_id)) as session:` for future database operations on tenant-owned rows. The authorization query and subsequent scoped work use the same transaction. It checks status at entry but does not lock identity rows (PostgreSQL requires UPDATE privilege for locking `SELECT`, which is intentionally not granted to the restricted app role). A revocation committed before the next operation is denied; an operation already authorized at entry may complete, so a future high-risk resource policy must re-evaluate any stricter live relationship semantics in the protected query.
4. A future repository must include both tenant and resource-level ownership/sharing predicates. Being an active member of a school tenant does not authorize access to every student's records in that tenant. Each read, insert, update and delete needs an explicit action/resource authorization rule.
5. A missing, revoked or inactive membership raises `TenantAccessDeniedError` before the protected session body is yielded. Do not return private data in an error or log.
6. `transaction()` clears request scope and is reserved for infrastructure work that does not read/write protected tenant data. It does not implicitly authorize a request.
7. Pass scope explicitly; do not use a mutable process-global "current student". One SQLAlchemy `AsyncSession` belongs to one task/unit of work and must not be shared across concurrent tasks.

The current application composition does not use these APIs for HTTP, messaging or background-job handling. No current endpoint can yet claim verified identity or student-resource authorization.

## PostgreSQL settings and RLS limits

The adapter uses `set_config('waxprep.principal_id', ..., true)` and the corresponding tenant setting, where `true` is transaction-local. It writes blank values at the beginning of **every** transaction, and writes the authorized scope only after an active membership check. This means old session-level values cannot be consumed through the adapter's next transaction (though session-level values reappear after the transaction ends, so every later transaction must clear them before queries). Success, exceptions and cancellation end the transaction; tests verify pooled-connection reuse.

PostgreSQL RLS uses policy expressions for row access; when enabled with no applicable policy, normal row operations default to deny. Table owners normally bypass RLS unless `FORCE ROW LEVEL SECURITY` applies; superusers and `BYPASSRLS` roles bypass it regardless. RLS does not cover every table-level operation (`TRUNCATE` and `REFERENCES` are outside row policies), so ordinary runtime privileges must omit unnecessary capabilities.

**Important trust limitation:** PostgreSQL accepts custom two-part configuration names as placeholders, and a normal database session can set custom settings. Therefore the `waxprep.*` settings are a scope handoff to policies, not cryptographic identity, and they do not defend against arbitrary SQL execution or a compromised application process that can set a different scope. Parameterized SQL, least-privilege roles, verified application identity, application-level object authorization and RLS are complementary controls. Do not present a custom GUC-backed policy as a security boundary against SQL injection or privileged database users.

Stage 26 adds a live CI test that creates a short-lived, non-owner, non-superuser, `NOBYPASSRLS`, low-privilege login role and a **disposable synthetic probe table** with `ENABLE` and `FORCE ROW LEVEL SECURITY`. It tests same-tenant/different-student isolation, missing and invalid membership, cross-tenant rejection, read/write denial, and the same one-connection pool serving concurrent interleaved requests without context bleed. The fixture is dropped after the test. It is **not** a product table, production RLS migration or claim that existing identity tables are RLS-protected.

### Production database role requirements — not provisioned here

A deployment must separate:

- a migration/schema-owner identity used only for reviewed Alembic operations; and
- a runtime login with `NOSUPERUSER`, `NOBYPASSRLS`, no schema creation, no ownership of protected tables, and only operation-specific grants.

Do not run a public-facing service using the migration owner, table owner or a superuser. Runtime login secrets, grants, role membership, credential rotation and hosting-specific TLS remain operator/deployment responsibilities. The repo has no provisioning system or separate migration URL/production environment, so Stage 26 does not create production logins or silently change migration ownership. Hosted CI uses an administrator for test schema/migration setup, then creates a separate restricted login to exercise the runtime security boundary.

When actual tenant-owned tables are introduced, the owning stage must add reviewed RLS policies for each table and operation (`SELECT`, `INSERT`, `UPDATE`, `DELETE`), scope on both tenant and the appropriate owner/relationship, default-deny behavior, row-security metadata checks, least-privilege grants, and PostgreSQL 18/19 tests as a non-owner role. No permissive fallback policy, superuser acceptance result or fake-only test can stand in for that proof.

## Other isolation boundaries — requirements for later stages

- **Memory/context:** no shared mutable current-user context. Construct per-request/job state after trusted auth; pass it explicitly and discard at completion/cancellation.
- **Cache:** any personalized output key must include the complete relevant ownership and conversation/version scope. Do not cache private-context answers globally. A context-free general answer may be shared only after proving it contains no user-specific data.
- **Retrieval/embeddings:** authorize and filter within the retrieval query before chunks or embeddings enter model context; post-filtering after retrieval is too late. Minimize model inputs and treat providers as separate data recipients.
- **Background work:** job payload IDs are untrusted references, not standing authorization. Re-resolve active principal/membership at execution/retry, create a fresh unit of work and clear scope after it. No current job carries student-owned context.
- **Files:** define owner, tenant, read/download grants and signed-link expiry at Stage 27 before storage exists.
- **AI providers:** use only the minimum authorized context; do not send unrelated identifiers or full histories. No provider calls exist in the current repo, and no live paid provider is needed for CI security tests.
- **Logging/audit:** record structured security event metadata (actor ID from trusted auth, tenant, action/resource type, outcome, timestamp and correlation ID) only where a real operation/audit sink exists. Do not log prompts, message bodies, tokens, full provider subjects or private record contents. Ordinary debug logs and a compliance audit trail are different systems; no durable audit sink or incident workflow currently exists.

## Encryption decision

- **In transit:** PostgreSQL client connections default to asyncpg `verify-full`; local development can explicitly disable TLS. This does not prove TLS on future HTTP, worker, model-provider or storage paths.
- **At rest:** infrastructure/database-volume encryption, snapshots and backup encryption depend on a real provider/deployment. WaxPrep does not provision or verify them, so the repository makes no at-rest encryption claim.
- **Application/field encryption:** not introduced without actual classified fields, query requirements and a managed key provider. If required later, use a maintained authenticated-encryption implementation, separate data keys from key-encryption keys through a managed KMS/envelope approach, version keys, and design rotation, recovery, access, compromise and search/index implications. Never invent an algorithm or store keys beside ciphertext. Passwords, if ever implemented, require a one-way password-hashing construction, not reversible encryption.

Encryption is selected by threat model and data sensitivity; it does not replace authorization. Avoid collecting or storing sensitive information when it is not needed.

## Privacy engineering and Nigeria-specific readiness

This is engineering guidance, **not legal advice or a compliance determination**. WaxPrep's target users and operations, controller/processor roles, lawful bases, vendors, countries, age flows and collection purposes are not yet implemented. A qualified Nigerian privacy professional/DPO must review real processing before launch.

- **Minimization and purpose:** collect and use only necessary data for an explicit purpose, restrict recipients and prepare accurate data-flow facts before a public notice is drafted. Do not create a final Privacy Notice or Terms from a hypothetical future system.
- **DPIA:** Nigeria Data Protection Act (NDPA) section 28 requires a DPIA before processing likely to result in high risk. The NDPC's GAID 2025 Article 28 also enumerates cases requiring a DPIA filing, including educational services processing student/pupil records, certain communications software, vulnerable data subjects and cross-border transfers; it requires vetting by a Commission-accredited/certified DPO. Assess applicability with a qualified professional before processing; this code cannot complete a DPIA without actual workflows and providers.
- **Children:** NDPA section 31 addresses parental/guardian consent when consent is the relied-on lawful basis and age/consent verification. The section also states exceptions, including specified education/medical/social-care processing under a confidentiality duty and a provision for children 13+ requesting electronic services. Do not convert this into a blanket claim that all educational processing always requires guardian consent; do not collect age/guardian evidence without a reviewed design.
- **Breach readiness:** NDPA section 40 places notification duties on controllers (including Commission notification within 72 hours for a breach likely to risk rights/freedoms, and immediate communication to affected people for high-risk cases); processors notify the engaging controller, and breach records must be kept. GAID adds interpretation/guidance. There is no incident-response workflow or audit datastore in this repo; actual controller/processor roles and response obligations require professional review.
- **Cross-border processing:** NDPA sections 41–43 require an applicable adequacy or statutory transfer basis and recording the transfer basis. This is not a blanket rule that every external AI service is prohibited or that consent is always the only basis. The gateway adapter can transmit caller-provided input when configured and invoked; repository code alone does not establish whether production data is sent. Evaluate the recipient, hosting location, contract, retention and transfer basis before live processing.
- **Major-importance status:** NDPC GAID 2025 Schedule 7 includes thresholds and designated sectors (including education) in its major-importance designation guidance. Applicability, category, registration and filing duties depend on WaxPrep's actual processing and organizational role. Have an accredited DPO assess before student-data processing; a user-count rule alone is not a complete determination.

## Stage 27/28/33 reconciliation

The supplied construction sequence assigns **Stage 27** object/file storage and **Stage 28** data-lifecycle architecture (retention, correction, expiration, deletion, recovery and archival concepts). Stage 28's [`DATA_LIFECYCLE_MANAGEMENT.md`](DATA_LIFECYCLE_MANAGEMENT.md) sets terminology and boundaries only; it introduced no data classifications, retention values, general deletion workflow or lifecycle machinery. Later stages added bounded Notebook operations and dependency enumeration, not a cross-store erasure policy. Stage 33's append/read contract and database schema do not set conversation retention, correction, deletion, or archival policy. Backup/restore and disaster-recovery implementation remain a separate Stage 69 / operations concern per the roadmap; they are not implied or implemented here.

## Verification and limits

- Provider-neutral value tests confirm scope immutability and do not pretend to verify identity.
- Adapter unit tests cover scope clearing, membership denial, locked active-membership check, success, exception and transaction rollback.
- Live PostgreSQL 18/19 CI tests use the actual `PostgresDatabase`, identity tables and separate restricted logins to check membership/RLS behavior; Stage 33 tests owner-private conversation append, concurrent ordering, bounded retrieval and cross-owner denial; Stage 33B additionally tests forced-RLS candidate persistence, cross-source exact-mention lookup and cross-owner/tenant denial using restricted roles.
- This does not constitute a penetration test, provider authentication test, application HTTP end-to-end test, production role provisioning, at-rest encryption verification, DPIA, legal opinion, incident response, object-storage security, AI-provider minimization test or guarantee against SQL injection/compromised application code. The Stage 33 RLS test covers its specific database contract only; it does not create an authenticated product endpoint or production records.
- Exact-final-commit hosted acceptance, including the 100% line/branch coverage and PostgreSQL 18/19 required jobs, remains mandatory.

## Primary sources

- [PostgreSQL 19 row security](https://www.postgresql.org/docs/19/ddl-rowsecurity.html), including default deny, owner/superuser/`BYPASSRLS` behavior and operations outside row policies.
- PostgreSQL [custom configuration options](https://www.postgresql.org/docs/19/runtime-config-custom.html), [setting parameters](https://www.postgresql.org/docs/19/config-setting.html), [role attributes](https://www.postgresql.org/docs/19/role-attributes.html), and [GRANT](https://www.postgresql.org/docs/19/sql-grant.html).
- SQLAlchemy [asyncio ORM guidance](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html) and [session transactions](https://docs.sqlalchemy.org/en/20/orm/session_transaction.html).
- [OWASP Authorization Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html), [API1:2023 BOLA](https://api-security.owasp.org/editions/2023/en/0xa1-broken-object-level-authorization/), [Cryptographic Storage](https://cheatsheetseries.owasp.org/cheatsheets/Cryptographic_Storage_Cheat_Sheet.html), and [Logging](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html).
- [Nigeria Data Protection Act 2023](https://ndpc.gov.ng/wp-content/uploads/2024/03/Nigeria_Data_Protection_Act_2023.pdf) (especially sections 24, 27–31, 39–43 and 44) and [NDPC General Application and Implementation Directive 2025](https://ndpc.gov.ng/wp-content/uploads/2025/07/NDP-ACT-GAID-2025-MARCH-20TH.pdf) (especially Articles 28, 33, 45 and Schedule 7).

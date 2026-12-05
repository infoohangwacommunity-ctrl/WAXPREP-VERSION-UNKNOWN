# Stage 33 Conversation History — Research and Specification Proposal

**Status:** Review (non-authoritative) — proposed specification; implementation is not approved  
**Research date:** 2026-12-05  
**Repository snapshot:** `9f4b0764433c77452231920104bdb0201074f964` (canonical `main` checked before this proposal)  
**Task authority:** Latest root `the task` at the snapshot above

> **Decision gate:** This document turns the task's Stage 33 research into a bounded proposal for review. It does not authorize source-code changes, migrations, a public conversation feature, production student-data processing, or implementation of Stage 33B. Recommendations below are not user-approved decisions. Resolve the decision gates in §10 and explicitly approve a final specification before implementation.

## 1. Executive summary

Stage 33 should establish the smallest reliable capability for preserving and retrieving original conversation records, independently of AI-derived context. The current repository supplies useful foundations—PostgreSQL/SQLAlchemy async access, one Alembic history, principal/tenant identity records, transaction-local authorization scope, a forced-RLS object-metadata example, and test patterns against PostgreSQL 18/19. It does **not** currently provide an authenticated conversation producer, conversation/message entities, a conversation persistence contract, or history retrieval.

The proposed boundary is therefore deliberately narrow:

- The conversation-history capability owns original, product-visible conversation records and the exact retrieval of those records.
- PostgreSQL remains the candidate authoritative relational store, using existing transaction, migration, composition, and lifecycle ownership rather than a new storage system.
- Source event time, WaxPrep receipt time, successful persistence time, and the stable order used by history are distinct concepts. Their exact semantics must be approved before schema or behavior is implemented.
- Successful durable acceptance means the relevant database transaction committed; it must never be represented by volatile in-memory fallback.
- Retrieval is exact, bounded, ordered, and authorized before content is returned. It is not general search, semantic retrieval, context selection, or graph traversal.
- Original records are not silently replaced by summaries, extracted facts, model prompts, or graph relations. Retention, deletion, correction authority, and lifecycle policy remain governed by Stage 28 and are not decided here.
- Stage 33B remains a separate proposed research/specification gate. Stage 33 must work without it.

A key blocker is that the product's conversation identity, participant/ownership model, record categories, canonical ordering semantics, and trusted producer are not yet specified. The document offers bounded recommendations, but these are owner decisions—not implementation details to guess.

## 2. Scope and verified repository baseline

The canonical repository snapshot was rechecked at `9f4b0764433c77452231920104bdb0201074f964`; the latest commit updates only the root task file. The repository tree and governing documents were inspected, along with the current identity, object-metadata, transaction, and migration code.

Existing foundations relevant to Stage 33:

- PostgreSQL is the selected primary relational database, accessed through SQLAlchemy 2.x and asyncpg. Database support is optional and disabled by default. A configured database is a required lifecycle component; the application does not provision a database or run migrations at startup.
- Alembic owns one reviewed migration stream. Migrations are operator/deployment actions; a generated migration is only a candidate and must be manually reviewed.
- Data access is consumer-owned: a capability defines narrow domain operations and an infrastructure adapter implements them. Do not leak sessions, SQLAlchemy models, SQL, or database configuration into domain/application contracts.
- `PostgresDatabase.transaction()` provides a fresh transaction/session; `authorized_transaction(SecurityContext)` checks active principal and membership, clears/sets transaction-local scope, and is not authentication. The repository has no incoming authentication verifier or trusted public conversation caller.
- The existing object metadata table uses tenant and owner predicates plus `ENABLE` and `FORCE ROW LEVEL SECURITY`; it is a useful migration/test pattern, not a reason to assume conversations have the same owner/sharing model.
- Stage 31 has a model adapter but no production `generate()` caller, live gateway configuration, or verified inference. Its internal instructions and CI context are not original conversation records.
- Stage 28 establishes no retention, correction, deletion, archival, or recovery policy. A conversation feature must not introduce such policy implicitly.

This proposal assumes the task's reviewed construction roadmap is intended to guide the existing canonical repository because that is the task's working context. The supplied reviewed roadmap's phrase “Zero existing implementation” and “reference material only” still needs reconciliation with the repository's Stage 21–31 implementations. If the roadmap describes a separate greenfield project, that must be clarified before treating its remaining stage scope as an implementation authority.

## 3. Purpose and non-goals

### Purpose

Provide a reliable, authorized capability to append and retrieve the original records belonging to a defined conversation, in an explicitly defined stable order, with database-enforced integrity and safe behavior under retries, concurrent writers, failures, and pagination.

### In scope for Stage 33, if approved

- Domain-level definitions for a conversation and an original conversation record, limited to real first-consumer requirements.
- A narrow append/read contract and PostgreSQL implementation through existing data-access and transaction boundaries.
- The minimum migration, keys, constraints, indexes, tenant/resource isolation, and tests required by that contract.
- Explicit write acknowledgement and database-unavailable behavior for any real feature that claims durable history.
- Bounded exact history retrieval with deterministic ordering and continuation semantics.
- A policy for duplicate/retried source events, but only for producers that supply a reliable namespaced event identity.
- Safe representation of object references if attachments are an actual initial consumer requirement; Stage 33 must not store object bytes.

### Explicitly out of scope

- Context Intelligence, Notebook, tutoring, model prompt construction, inference routing, or a production model caller.
- Stage 33B graph/relationship discovery; Graphiti, Cognee, GraphRAG, LightRAG, graph databases, or graph-derived context.
- Embeddings, semantic search, general search/filter infrastructure, or Stage 37/38 capabilities.
- Messaging transport integrations, webhook verification, channel routing, delivery acknowledgements, or burst-message grouping.
- Generic event sourcing, generic repository/query frameworks, a universal event catalogue, or a second persistence/migration/lifecycle system.
- Automatic summaries, independent summarization services, or summaries replacing original records. A future concrete consumer may request derived summaries; that would require its own design and provenance rules.
- Retention schedules, automatic expiry, erasure/deletion workflows, archival, legal holds, backup/restore, or disaster recovery.
- Authentication-provider integration, production runtime role provisioning, claims of complete end-to-end tenant isolation, or public exposure of a `SecurityContext`/principal UUID as proof of identity.
- A byte-storage provider or media-processing pipeline.

## 4. Proposed conceptual contract

These are domain concepts, not approved table names, field lists, or public API schemas.

1. **Conversation:** a stable logical grouping used to scope records and retrieval. A person's principal, tenant, external chat, login session, and conversation are not interchangeable identifiers. The product must define whether conversations are private one-to-one threads, can have multiple participants, can span channels, and how they are created/continued.
2. **Original record:** a product-visible conversational contribution that the approved feature intends to preserve. User-authored content and an assistant reply actually delivered to the user are plausible initial categories, but which categories count—including system notices, partial/incomplete responses, edits, and attachments—must be decided from the first real consumer.
3. **Derived information:** summaries, extracted facts, Notebook observations, CI selections, embeddings, graph relations, and model request artifacts are not original history records. They must not overwrite or masquerade as the original.
4. **Provenance metadata:** retain only the source and timing information needed by the approved operation. Do not persist entire raw transport payloads by default. Provider event identifiers, sender/device timestamps, delivery receipts, and other channel fields need a real producer contract and minimization review before being stored.
5. **Ownership and authorization:** every stored/retrieved record must be scoped to its conversation and approved tenant/resource ownership. Tenant membership alone is not authorization to every conversation in that tenant. No client-supplied principal or tenant ID is proof of identity.

The first implementation should use normalized relational entities and explicit foreign keys/constraints if that is accepted by the product owner; it should not store a whole mutable conversation as one repeatedly rewritten JSON document. Exact schema is intentionally deferred until the decisions in §10 are made.

## 5. Proposed write, idempotency, and ordering semantics

### 5.1 Separate clocks and order

A timestamp by itself is not a complete chronology contract. Distinguish, where a real producer supplies them:

- **Source time:** source-reported time of the event; potentially absent, delayed, duplicated, or inaccurate.
- **Receipt time:** when the trusted WaxPrep ingress observed the event.
- **Persistence time:** when the write committed successfully.
- **History order:** the deterministic order in which records are returned.

**Recommended initial default for owner review:** if the approved producer provides no trusted, semantically ordered source sequence, history order is per-conversation accepted/persisted append order. Preserve source time separately as descriptive provenance; do not silently reorder committed records later because a delayed source timestamp appears earlier. If the product instead requires source chronology or reconciliation of late events, define that ordering contract and user-visible correction behavior before implementation.

The database must enforce a unique, stable order key within a conversation. Do not rely on timestamp alone or unspecified SQL row order. PostgreSQL sequences are multi-user safe but not gapless and do not alone mean commit order; if the product requires append acceptance order, use a per-conversation serialization mechanism or another design proved against concurrent commits. Select the mechanism only after the ordering semantics are accepted.

### 5.2 Idempotency and retry

**Recommended default:** where a trusted producer supplies a stable event identity, its key is unique only within a defined source namespace and the target conversation/ownership scope. The database, not a preflight application read alone, enforces the approved uniqueness invariant. Replaying the same identity with equivalent approved content should return/recognize the same accepted record; reusing it with materially different content should produce a conflict rather than silently overwrite history.

This cannot be assumed for all producers. A producer with no reliable event identity needs a separately approved retry/deduplication rule; content-based deduplication is not proposed because distinct intentional messages can have identical text and content hashes may expose linkability. An uncertain network/commit outcome must not trigger an unsafe blind retry: the caller should resolve the outcome through the approved idempotency key or report an indeterminate/retryable result without claiming saved.

### 5.3 Transaction and acknowledgement

A record may be acknowledged as durably accepted only after the transaction containing its required integrity/order operations commits. This is the application-level commit boundary, not a blanket claim about a deployment's crash-durability, replication, backup, or restore guarantees; those depend on separately configured and tested operations. If the commit result is uncertain, do not claim success until the operation is resolved. Never acknowledge a durable-history write merely because a message was received, queued, or held in process memory. External delivery/provider calls cannot participate atomically in the PostgreSQL transaction; Stage 33 should not add an outbox or delivery workflow without a concrete consumer requirement.

When durable history is an enabled feature and PostgreSQL is unavailable, the proposed safe behavior is an explicit failure/unavailable result with no volatile-memory fallback. Whether app startup should fail, a specific endpoint should be unavailable, or a channel should refrain from sending an answer is a product/consumer decision; it is not established by the existing optional database setting.

## 6. Proposed exact retrieval and pagination

- Retrieve records only for one authorized conversation/resource scope; callers cannot obtain private content by guessing identifiers.
- Return an explicitly bounded page in the approved chronological direction. Every query specifies a unique ordering tuple; no reliance on implicit database order.
- Prefer a continuation cursor based on the stable ordering key (keyset/seek pagination) over unbounded offset pagination for long or concurrently appended histories.
- **Recommended semantics:** first page captures a high-water order key; later pages continue before/after the last returned key but not beyond that high-water mark. This gives one traversal a stable membership boundary for append-only new records without claiming an MVCC snapshot across HTTP requests. The cursor must be opaque or integrity-protected if exposed outside a trusted internal call, and bound to conversation and authorization scope; the actual cursor format is not decided here.
- Define whether historical-range reads use source time or history order; these answer different questions. Reject unbounded retrieval or require caller-selected page limits.
- A page/cursor is not a permanent authorization grant. Re-authorize each request using trusted identity and current membership/resource rules.
- Do not fetch private material first and authorize afterward. The authorization predicate must apply in the protected query/transaction before content is returned to a caller or model context.

A page spanning multiple separate requests is not automatically a consistent database snapshot. The recommended high-water approach is suitable only if approved writes do not insert older order keys or mutate record membership/content as part of ordinary history. If edits/retractions or source-time reordering are required, pagination and consistency need a stronger explicit model.

## 7. Security, privacy, and lifecycle constraints

- A real producer must derive principal context from a verified, trusted boundary. Stage 25's verified-identity value is not itself a verifier; Stage 26's `SecurityContext` is not authentication.
- A conversation record is tenant-owned protected data. If implementation introduces such rows, its migration must specify default-deny resource-level access, tenant and owner/participant semantics, forced RLS where appropriate, least-privilege runtime grants, and adversarial PostgreSQL 18/19 tests using a non-owner, non-superuser, `NOBYPASSRLS` login. Existing CI fixtures are evidence for their specific tested boundary, not production role provisioning.
- Keep message bodies, raw payloads, model prompts/responses, credentials, and full content out of ordinary logs, traces, and metric labels. Any operational diagnostics should use minimal, non-content metadata and be verified by tests.
- Minimize data to the approved purpose. Do not make legal-compliance or production-readiness claims from schema/test work. The actual data flow, users (including minors), controller/processor roles, vendors, regions, lawful basis, DPIA applicability, notice and rights handling require qualified privacy review before real student-data processing.
- Do not add retention durations, automatic deletion, correction policy, or archival merely because a source has been preserved. The data-owning stage must later revisit Stage 28 against the real workflow and qualified review.
- An attachment, if approved, should be an opaque reference to the Stage 27 object capability; verify current owner/tenant and object authorization when used. Never expose provider keys, signed URLs, transfer secrets, or object bytes through the conversation history contract.

## 8. Proposed architecture and implementation boundaries (conditional)

If this proposal is approved and the first consumer is defined:

1. Add the smallest immutable domain values and consumer-owned append/query contract beside the history capability. Avoid a general CRUD repository or generic event framework.
2. Implement a PostgreSQL adapter in the existing database infrastructure boundary. It receives the existing transaction/session capability through composition; domain code does not import SQLAlchemy or database settings.
3. Add only the reviewed conversation and record schema needed by that contract to the single Alembic stream, with named constraints, foreign keys, indexes, and the approved RLS policies. Hand-review generated SQL; do not run migrations during app startup.
4. Make append and retrieval operations use one fresh unit of work each. A shared `AsyncSession` must not cross concurrent tasks. Add constraint-level idempotency and the selected per-conversation ordering mechanism in the transaction.
5. Wire the capability only into the actual approved internal consumer. No public endpoint, messaging provider, model call, queue, or real-student dataset is implied by a database adapter alone.
6. Keep startup/config behavior honest: the database remains optional for unrelated app use, but a consumer promising durable history must not run in a mode that silently drops records. The exact feature-unavailable boundary must be specified with that consumer.

Do not begin this sequence until the unresolved product/security decisions are reviewed and recorded in an approved specification.

## 9. Acceptance evidence proposed for a later implementation

Acceptance should prove each approved contract, not merely that tests pass against mocks:

- Content and approved provenance round-trip without unintended alteration; non-approved raw payload fields, model instructions/context, and secrets are absent.
- Database constraints reject cross-scope references and duplicate namespaced event identities under concurrent inserts; retry after a simulated uncertain outcome does not duplicate accepted data.
- Ordering is deterministic for timestamp ties, delayed arrivals, concurrent writers, transaction rollback, and restart. Tests distinguish accepted-order behavior from source-time facts.
- A concurrent append race cannot duplicate order keys or lose an operation reported as committed. Gaps in an order sequence are permitted unless an explicit product requirement says otherwise; gapless IDs are not implied.
- Exact retrieval returns only the requested authorized conversation, is bounded, and follows a unique sort key. Cursor tests cover stable continuation, appends after the high-water boundary, altered/wrong-conversation cursors, and changed authorization.
- Cross-tenant, cross-principal, unauthorized-member, inactive-principal, and guessed-ID access are denied before content is exposed; test with a restricted non-owner PostgreSQL role, not only application fakes.
- Database disabled/unavailable, rollback, cancellation, constraint conflict, uncertain commit, and serialization/connection failures produce the approved behavior; no silent in-memory fallback or false success.
- Process restart retains committed rows; migrations upgrade from empty and prior schema and pass the PostgreSQL 18/19 matrix. Downgrade/data-loss semantics are explicitly reviewed rather than assumed safe.
- Logs/traces/metrics do not contain content, raw transport payloads, prompts, credentials, or signed object capabilities.
- A real consumer integration test proves the capability's contract is used correctly. A repository with only a test adapter and no production caller must report that limited status accurately.

Stage 33B, if separately approved later, needs separate provenance, uncertainty, contradiction, privacy-boundary, and retrieval-quality evaluation. It is not a Stage 33 acceptance criterion.

## 10. Decisions requiring owner review before implementation

The following are genuine product or trust-boundary decisions. The proposed defaults are recommendations for discussion, not settled requirements.

| Decision | Recommendation for review | Why implementation must wait |
|---|---|---|
| Roadmap authority | Confirm this roadmap governs the current canonical repository, or identify it as separate greenfield work | The reviewed roadmap's zero-implementation language conflicts with actual Stage 21–31 code |
| First real producer/consumer | Name the first trusted internal caller and the first operation it needs | Data-access guidance requires a real consumer; there is no authenticated channel or production caller today |
| Conversation and participant semantics | Explicitly choose private one-principal ownership first or define multi-participant/sharing requirements | Principal, tenant, external chat, and conversation are different identities; ownership drives schema and RLS |
| Original record categories | Decide whether Stage 33 stores user-authored text, delivered assistant replies, system notices, incomplete responses, attachment references, and/or corrections | “Conversation history” does not define which product-visible events are authoritative |
| Canonical order | Approve per-conversation append acceptance order as the initial canonical order, or require trusted source sequence/source-time reconciliation | Different semantics affect writes, late events, index design and pagination |
| Source identity/idempotency | Specify which producer has a stable namespaced event key and what happens without one or on conflicting replay | Provider IDs are not globally unique, and no producer exists yet |
| Corrections/withdrawals | Decide whether edits are new records, mutable current state, or another explicitly scoped representation; do not set retention/deletion policy here | Corrections affect original-record meaning, cursor stability, and later lifecycle integration |
| Database outage behavior | Approve fail-closed durable-history writes, and specify whether the first consumer returns unavailable, withholds a response, or handles another safe outcome | Database is optional at app level; the actual feature response/acknowledgement cannot be inferred |
| Initial page semantics | Approve bounded keyset pages with an order-key high-water mark, or specify a different consistency contract | Pagination has to match the accepted ordering and any edit/reordering behavior |
| Attachment scope | Confirm whether Stage 33 must support object references in its first slice | Stage 27 has metadata only; no byte provider or user-facing upload/download flow exists |
| Privacy/security readiness | Identify when qualified review and trusted authentication become available before real records are processed | Existing scopes/RLS tests do not authenticate users or establish legal/operational readiness |

No decision above is implicitly approved by the user's trust in the assistant. I recommend resolving the first four and canonical order before drafting concrete tables or a migration.

## 11. Stage 33B and later-stage boundary

Stage 33B remains a separate **proposed** research/specification gate. This proposal does not select or install Graphiti, Cognee, GraphRAG, LightRAG, a graph database, embeddings, or a relationship-extraction model. A future 33B review must determine whether it has distinct ownership and consumers from Stage 36 and reconcile its retrieval/embedding overlap with Stages 37 and 38 before either adds overlapping infrastructure.

Stage 33 must provide original record preservation and exact history retrieval even if Stage 33B is never approved. CI may later consume authorized history; it does not own or rewrite it. Notebook summaries, extracted learning observations, embeddings, and graph edges remain derived artifacts owned by their future stages and cannot become the authoritative record of what was said.

Preserve stage numbers and do not shift Stage 34 or later because 33B is proposed.

## 12. Research basis and source notes

Repository facts were checked against canonical `main` and the current task at the snapshot recorded above. Primary internal design authorities:

- [`DATABASE_ARCHITECTURE.md`](../DATABASE_ARCHITECTURE.md) — PostgreSQL, optional runtime and its limits.
- [`DATABASE_MIGRATIONS.md`](../DATABASE_MIGRATIONS.md) — one Alembic stream, operator execution, manual review, and migration test expectations.
- [`DATA_ACCESS.md`](../DATA_ACCESS.md) and [`DATA_TRANSACTIONS.md`](../DATA_TRANSACTIONS.md) — consumer-owned contracts, session isolation, transaction and retry limits.
- [`IDENTITY_AND_TENANCY.md`](../IDENTITY_AND_TENANCY.md) and [`DATA_SECURITY_AND_PRIVACY.md`](../DATA_SECURITY_AND_PRIVACY.md) — trusted identity boundary, tenant/resource authorization, RLS limits, and privacy review requirements.
- [`DATA_LIFECYCLE_MANAGEMENT.md`](../DATA_LIFECYCLE_MANAGEMENT.md) — no inferred retention, correction, deletion, archival, or lifecycle mechanism.
- [`STAGE_27_OBJECT_STORAGE_SPEC.md`](../STAGE_27_OBJECT_STORAGE_SPEC.md) — current object-metadata boundary and the fact that object bytes/provider are not selected.
- [`STAGE_31_IMPLEMENTATION_REPORT.md`](../STAGE_31_IMPLEMENTATION_REPORT.md) — adapter capability and explicit lack of production consumer/live inference.

External primary references consulted:

- PostgreSQL 19 [`SELECT`](https://www.postgresql.org/docs/19/sql-select.html), [`INSERT ... ON CONFLICT`](https://www.postgresql.org/docs/19/sql-insert.html), [sequence functions](https://www.postgresql.org/docs/19/functions-sequence.html), [row security](https://www.postgresql.org/docs/19/ddl-rowsecurity.html), and [transaction isolation](https://www.postgresql.org/docs/19/transaction-iso.html).
- SQLAlchemy 2.x [asyncio ORM guidance](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html), including one `AsyncSession` per concurrent task.
- Nigeria Data Protection Act 2023 and NDPC GAID 2025, already cited in the repository's security/privacy boundary: [Act](https://ndpc.gov.ng/wp-content/uploads/2024/03/Nigeria_Data_Protection_Act_2023.pdf) and [GAID](https://ndpc.gov.ng/wp-content/uploads/2025/07/NDP-ACT-GAID-2025-MARCH-20TH.pdf). These are research context only; this proposal makes no legal determination or compliance claim.

## 13. Review outcome requested

Please review the scope and decision register—especially the roadmap authority, first consumer, ownership/participants, record categories, and canonical ordering. Once those are resolved, this proposal can be revised into an approved implementation specification. Until that explicit approval, do not add Stage 33 source code, dependencies, migrations, tables, API routes, live database settings, message ingestion, or Stage 33B functionality.

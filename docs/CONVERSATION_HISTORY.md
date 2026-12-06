# Conversation History

**Status:** Active — authoritative for the initial conversation-history capability  
**Owner:** Private original text records, per-conversation accepted ordering, bounded append/read, metadata discovery and source-record resolution

## Purpose and boundary

The conversation-history capability stores and retrieves original text contributions for a private conversation. The relational record is authoritative for this history; later Context Intelligence, Notebook, search, embedding, graph, or model systems may consume authorized records but do not rewrite or replace them.

The first slice is intentionally small and usable without a messaging channel or a production Teacher caller. It defines one principal-owned conversation in one tenant and two record speakers: the owner (`participant`) and WaxPrep (`assistant`). It stores text only.

This capability is not authentication, a public conversation endpoint, a messaging adapter, an AI prompt store, a delivery system, a graph, a search engine, an event-sourcing framework, or a lifecycle manager. It does not decide whether a message was delivered by an external channel. A future trusted producer must decide when content is a conversation contribution and invoke the history operation only within its own approved flow.

## Domain and storage contract

`waxprep.conversation_history` owns immutable value types and the `ConversationHistoryRepository` protocol. `waxprep.database.conversation_history` implements that protocol with the existing PostgreSQL runtime. The adapter receives `PostgresDatabase` only at the infrastructure boundary and uses `authorized_transaction(SecurityContext)` for every operation. Composition remains the one implementation-selection boundary. Stage 34 now composes a read-only consumer of list, recent-read and record-resolution operations when a PostgreSQL runtime is selected; there is still no authenticated ingress, channel producer, or production conversation population.

The PostgreSQL schema contains:

- `conversations`: WAX conversation ID, tenant ID, owner principal ID, creation time, and a per-conversation last-record order used to serialize append allocation.
- `conversation_records`: WAX record ID, conversation and owner scope, positive order number, bounded speaker value (`participant` or `assistant`), original text, and database-recorded time.

The message table carries tenant and owner columns as well as a composite foreign key to the matching conversation scope. This makes RLS scope direct and prevents a record from claiming a different tenant/owner than its parent. The database enforces unique `(conversation_id, order_number)` and the allowed speaker values. The schema uses the existing `waxprep` namespace, central Alembic stream, explicit migration process, PostgreSQL 18/19 compatibility matrix, and stable named constraints.

Content is retained exactly as supplied: no trimming, normalization, classification, summarization, or automatic redaction is performed by the repository. Empty text is not rejected. The current implementation does not store external event identifiers, raw transport payloads, source-provided timestamps, provider acknowledgements, internal model prompts, attachments, or arbitrary metadata. Attachments require a later actual consumer and should reference Stage 27 objects rather than storing bytes here.

## Ordering and persistence semantics

The database assigns `order_number` by incrementing `conversations.last_record_order` and inserting the record in the same authorized transaction. Concurrent writers for one conversation serialize on the conversation row; separate conversations remain independent. The unique constraint is the final integrity guard. If the record insert or transaction fails, PostgreSQL rolls back the counter update with it. A sequence is not used because the required order is a conversation-local accepted append order, not a global ID or gapless business number.

`order_number` is the canonical history order. `recorded_at` is a database timestamp for the record; it is not source time and is not used to reorder the conversation. There is no external producer in the repository yet, so provider event time, delayed event reconciliation, and source-specific ordering are deliberately not invented.

An append is durably accepted at the application boundary only after its PostgreSQL transaction exits successfully. This is not a claim that a production deployment has been provisioned or that its crash durability, replication, backups, or restoration have been configured and tested. When a conversation capability is enabled, an unavailable database must be treated as an operation failure; the repository never claims durable success from volatile memory.

There is no source-event idempotency key, deduplication, automatic retry, delivery retry, retry queue, outbox, or exactly-once guarantee in this stage. If a caller cannot tell whether a commit completed, this repository does not silently repeat the append; a future idempotency/delivery stage must define that behavior for a real producer. Distinct intentional messages with the same text are preserved as distinct records.

## Exact retrieval and pagination

`get_recent_records` returns at most 100 records (default 50), in chronological order. The first request returns the latest page. When older records exist, `next_before_order` is the order number of that page's oldest record; passing it as `before_order` returns the next older page. The continuation value is an ordering position, not a credential or authorization grant. Every page request opens a fresh authorized transaction and applies conversation, tenant, and owner filters before returning text. No unbounded history response is exposed by this contract.

`list_conversations` returns at most 100 owner-private conversation metadata values, newest first, using the `(created_at, conversation_id)` keyset pair when continuing. It never reads or returns message content. `get_record_by_id` resolves one original record by its ID within the same trusted principal/tenant scope and returns `None` for missing or inaccessible records. These operations support Context Intelligence's source discovery and provenance resolution; metadata listing is not message-text search, and record-ID resolution is not authorization by identifier.

The database adapter backs metadata listing with an owner-scoped composite index added in migration `34a000000000`. Every call uses a fresh authorized transaction and repeats explicit owner/tenant filtering in SQL as well as the existing forced RLS policies.

Pagination is a sequence of bounded reads, not a single MVCC snapshot across requests. The current API adds records only at increasing order values, so new appends do not shift older-page boundaries. Editing, deletion, source-time reordering, and cursor persistence are not implemented.

An unknown or differently owned conversation produces an empty read page; append reports `ConversationNotFoundError`. This avoids disclosing whether another principal's conversation identifier exists. Invalid inputs are rejected before database work.

## Stage 37 lexical retrieval

The independent retrieval contract lives in `waxprep.retrieval`; the concrete PostgreSQL adapter lives in `waxprep.database.retrieval`. Stage 37 adds a generated `tsvector` projection from `content` and a GIN index on the source-owned `conversation_records` table. This does not copy conversation text into another database or make the index authoritative. The projection is maintained from the original source column by PostgreSQL.

`PostgresConversationRetrievalSource.search` searches the authenticated internal caller's entire authorized conversation-record scope with open-vocabulary PostgreSQL `websearch_to_tsquery` lexical matching and source-local `ts_rank_cd` ranking. It supports inclusive database-recorded-time bounds and deterministic `(rank, recorded_at, record_id)` keyset pages. Each page uses a fresh `authorized_transaction`, explicit tenant/principal predicates and the existing forced RLS policies. A cursor is query-bound continuation state, not an authorization credential; authorization is repeated on every page.

Search returns source references, locators, recorded time, strategy and score, not original record content. CI can resolve a search-discovered record only through the existing `conversation.resolve_record` source-owner capability. A lexical hit is not semantic relevance or truth, and the rank is not a probability. The first implementation does not correct spelling, infer synonyms, stem language, guarantee complete recall, or provide a stable snapshot across page requests. Its timestamp filter means `recorded_at`, not source event time, observation time or validity time.

The adapter and CI capability are internally composed. There remains no authenticated ingress, production source producer, public search route, or production conversation corpus. See [`SEARCH_RETRIEVAL.md`](SEARCH_RETRIEVAL.md) for the Stage 37 current contract, backend comparison and deferred work.

## Security and access control

Both tables have `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY`. Policies scope rows to the transaction-local principal and tenant established by `authorized_transaction`. Conversation records have only owner-scoped SELECT and INSERT policies; no UPDATE or DELETE row policy is created. The conversation row supports owner-scoped SELECT, INSERT and UPDATE for the atomic order counter. The repository exposes no edit/delete methods.

These controls complement, but do not replace, authentication. `SecurityContext` is constructible scope data, not proof of identity; the repository assumes a trusted internal caller. The current project has no verified authentication path or production runtime-role provisioning. RLS also does not protect against superusers or `BYPASSRLS` roles, and the transaction-local custom settings do not defend against arbitrary SQL in a compromised application process. The live CI test exercises a separate non-owner, non-superuser, `NOBYPASSRLS` role with the minimum grants needed for the tested operations. It is not production role provisioning or a public-endpoint security claim.

Content is never logged or included in metric labels by these operations. Do not add message bodies, raw payloads, credentials, model prompts, or object transfer capabilities to ordinary telemetry.

## Data lifecycle and privacy limits

This document sets no retention period, correction policy, erasure behavior, archive, legal hold, backup, or disaster-recovery mechanism. The repository has append/read operations only, but that is not a promise of immutable or legally permanent storage: privileged database operators can alter rows, and any future lifecycle operation must be separately authorized and designed under [`DATA_LIFECYCLE_MANAGEMENT.md`](DATA_LIFECYCLE_MANAGEMENT.md).

The initial text history is potentially personal data. The repository does not determine controller/processor roles, lawful basis, notice, age handling, DPIA applicability, cross-border transfer, or regulatory compliance. Qualified privacy review is required against the actual product flow before real student records are processed. No real student data or production database is used by this implementation.

## Explicit exclusions and later boundaries

- Stage 32 remains deferred; this capability does not add token counting or context budgeting.
- Stage 33B is a separate implemented relationship-candidate/provenance layer; it does not replace conversation history or adopt a graph library/backend. See [`RELATIONSHIP_DISCOVERY.md`](RELATIONSHIP_DISCOVERY.md).
- Stage 34 now consumes bounded conversation metadata, known-conversation pages and exact record resolution. It does not add full-text or semantic search, change conversation records, or create an authenticated producer/public route. See [`STAGE_34_CONTEXT_INTELLIGENCE.md`](STAGE_34_CONTEXT_INTELLIGENCE.md).
- Notebook-derived memories, Teacher behavior, and response delivery remain separate capabilities.
- Message grouping/burst handling, channel identity, external event idempotency, delivery retries, outbox and generalized idempotency remain later roadmap responsibilities.
- Stage 37 indexes original conversation text in place for owner-scoped lexical and opt-in fuzzy-lexical federation. It returns candidates, with original text resolved through this repository; recorded time is the database acceptance time, not provider event time. Embeddings/semantic retrieval remain Stage 38.
- Object bytes and content processing remain outside this schema; Stage 27 currently has metadata only.
- Stage 34 consumes the source-owned read operations internally. No production source producer, public endpoint, channel, authenticated caller, or real student-data flow is wired.

## Verification

The repository's blocking PostgreSQL integration runs migrations and real persistence operations on PostgreSQL 18 and 19. Stage 33 tests verify private owner scope using forced RLS and a restricted runtime-like test role; concurrent appends yield unique ordered records; read pages are bounded and chronological; cursor continuation returns older records; and cross-principal/cross-tenant attempts reveal no records. Unit tests cover value validation, exact text preservation, input validation, absent conversations, and page construction.

See [`STAGE_33_IMPLEMENTATION_REPORT.md`](STAGE_33_IMPLEMENTATION_REPORT.md) for the exact shipped commit, hosted evidence and limitations.

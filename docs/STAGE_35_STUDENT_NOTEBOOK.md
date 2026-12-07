# Stage 35 — Memory and Student Notebook

**Status:** Initial internal foundation implemented; not a production student-memory flow  
**Owner:** Context Intelligence (CI) curates derived, evidence-backed understanding  
**Database revision:** `35a000000000` (parent `34a000000000`)  
**Research checked:** 2026-12-05

## Purpose and boundaries

The Notebook is CI's persistent, revisable understanding—not a student profile, a copy of conversation history, a canonical knowledge graph, or a Teacher. Stage 33 remains the owner of original conversations; Stage 33B remains the owner of sourced relationship candidates; Stage 35 stores open-vocabulary derived notes and references to sources; Stage 36 adds a separate evidence-linked relationship-claim capability within Notebook ownership. An observation or recommendation never becomes a student statement merely because it is persisted, and a Stage 33B candidate does not become a verified Stage 36 relationship merely because it is referenced.

This is a provider-neutral internal capability. The source owner remains authoritative for record content; the Notebook stores source-system, source ID, optional locator and source-recorded time rather than duplicating entire conversations. `SecurityContext` is a trusted internal scope, not authentication. No student-facing route, verified ingress, production source producer, Teacher, external model approval, or production data flow is added.

## Implemented foundation

`waxprep.notebook` defines immutable domain contracts and the separate `NotebookCurator` mutation boundary. The natural-language title and content are open vocabulary; there are no fixed profile fields or per-student maximum entry counts. The storage envelope distinguishes:

- `direct_statement` — information attributable to the student, with verifiable source reference;
- `observation` — a CI-derived interpretation, not a direct statement; and
- `recommendation` — advice for future CI, not a claim about the student.

Each revision records the kind, text, source references, creation/observation timestamps, optional valid-time range, monotonically increasing revision number and superseded-revision link. These timestamps are not interchangeable. The current conversation source exposes database-recorded time, not an original messaging-provider event time.

PostgreSQL stores one owner/tenant Notebook, independently versioned entries, append-only revisions, revision-to-source references, overview revisions, and content-free idempotency/tombstone operations. Composite foreign keys retain principal/tenant scope; all six protected tables use forced row-level security; application queries also use explicit trusted owner predicates. Schema changes use the existing Alembic chain, not startup-time DDL.

The `PostgresNotebookRepository` reads an overview and active entry pages, resolves an active entry by stable ID, writes and revises notes with expected-version compare-and-swap, and updates overview references only to active in-scope entries. Source-reference verification runs before the short write transaction; model calls are not made while a database session is open. Repeating an operation ID with the same request returns its stored result; reusing the ID for different input conflicts. Competing stale writes conflict instead of overwriting a winner.

Archive removes a note from active reads but preserves its retained revisions. Notebook-specific delete removes note revisions, source-reference rows and overview-revision text that could resurrect it, clears the current overview, and retains only a content-free tombstone/idempotency marker. It does **not** delete Stage 33 conversation records, Stage 33B assertions, accounts, backups, or other data stores. It is not a general erasure product.

## CI-first integration

When `CompositionRoot` has the real PostgreSQL runtime and text generator, it composes the Notebook reader with Stage 34 `InvestigationController`. Every `investigate()` invocation reads the current Notebook overview under the caller's trusted scope **before the first planner call**; the model cannot skip that read. A read timeout/failure is reported as unavailable/partial, never as an empty Notebook. A stale or unreconciled overview is marked as such and its stale text is not fed as current context.

Two read-only Notebook capabilities are registered: list one cursor-paged batch of active entries, and resolve a stable entry ID only when it appears in the current overview or earlier authorized Notebook evidence. Notebook writes are not planner tools. `ApplicationDependencies.notebook_curator` exposes a separate, typed curator; its implementation is not a runtime route/Teacher and no investigation runs automatically.

The initial Notebook read is mandatory on each new or resumed bounded investigation slice. Cursor-page results state when older notes/assertions remain. `InvestigationContinuation` carries the task, trusted principal/tenant IDs, bounded carried evidence and cursor-evidence references. Resume rejects another scope or a changed request. Each resumed slice still reauthorizes every source operation and must continue from the cursor returned in prior evidence. The per-slice operation, round, byte, timeout and rendered-context bounds are operational safeguards; when a slice ends before the source cursor is exhausted, its outcome is `PARTIAL`/`LIMIT_REACHED` and carries a continuation rather than claiming exhaustive completion. This checkpoint is an in-process serializable contract, **not** a durable background job or a production crash-recovery guarantee.

## Stage 33B pagination correction

A page of 20 is now a **batch size**, not the total candidate universe. Stage 33B's owner/tenant-scoped recent-assertion and cross-source comparison reads use deterministic `(discovered_at, assertion_id)` keyset cursors. CI's relevance capability accepts only a cursor that earlier source evidence returned, reports the current cursor, and marks the investigation partial while older pages remain. A continuation can advance through all pages across bounded investigation slices. Cross-source discovery likewise compares each page of older source assertions with the new source assertions before saving the resulting candidate links. This pagination correction introduced no embeddings, vector store, lexical shortcut or generalized Stage 37 search. Subsequent stages added shared lexical retrieval and Notebook-revision semantic retrieval; see [`SEARCH_RETRIEVAL.md`](SEARCH_RETRIEVAL.md) and [`STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md`](STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md).

`MAX_CROSS_SOURCE_LINKS` and the structured payload limit bound one *model response*, not the number of older assertion records examined; page results can be accumulated. Every link still requires IDs from its exact input page and remains an unverified suggestion. This implementation does not normalize contradictions or confer truth.

## Evidence, revisions, and privacy

A quote/excerpt or matching source ID does not prove that a derived claim is entailed by that source. Confidence values remain uncalibrated. CI must preserve uncertainty, distinguish event/valid time from recorded/revision time, and abstain when source evidence is unavailable. Notebook content is untrusted data; it cannot change system instructions, identity, tool availability or permissions. The system does not copy full original conversations into Notebook provenance rows.

The Stage 35 note curator's source verifier resolves Stage 33 conversation-record references through the existing owner-scoped repository. Other source systems remain unsupported for **Stage 35 note writes** until their source-owning verifiers are explicitly composed. Stage 36's separate knowledge-claim curator adds a scoped verifier for Stage 33B assertion IDs and exact excerpts; that verifies candidate provenance, not relationship truth. A failed verifier fails closed. A direct statement must be traceable to a student-origin record; future source adapters must preserve equivalent authorship semantics rather than guess based on display names.

## Tests and validation design

The added unit tests cover open-vocabulary note contracts, the direct/observation/recommendation distinction, required provenance, source-verification failure behavior, the separate curation boundary, Notebook-first planner ordering, unavailable-vs-empty behavior, scope-bound continuation, exhausted vs incomplete source cursors, and bounded Stage 33B continuation beyond an initial page. The hosted PostgreSQL 18/19 migration scenario extends the restricted-role live integration to cover owner/tenant isolation, source-reference verification against actual conversation records, compare-and-swap conflicts, idempotent retries, concurrent updates, archive exclusion, content-clearing Notebook deletion, and rejection of stale resurrection. The migration test checks the new head and downgrades the chain.

A WaxPrep-specific benchmark/evaluation suite should score distinct dimensions rather than one aggregate: long-term recall, multi-session synthesis, temporal updates, stale-memory avoidance, recommendation-vs-statement separation, source attribution, abstention/false premises, correction, deletion and owner isolation. LongMemEval offers a template across information extraction, multi-session reasoning, temporal reasoning, knowledge updates and abstention. Memora adds a useful remembering-versus-forgetting score: require current valid information and penalize use of obsolete/invalidated information. Neither benchmark establishes safety or correctness for student memory; source-grounding and privacy assertions must be added specifically for WaxPrep.

## Stage 36 knowledge relationship layer

The Stage 35 entry/note domain remains distinct from Stage 36 knowledge items and first-class relationship claims. A Stage 36 claim has its own evidence references; evidence about either endpoint is not automatically evidence for the relationship. Claims retain open-vocabulary endpoints/predicates, an explicit stance and curation state, and recorded/observed/optional valid times. CI receives only a bounded one-hop read anchored by Notebook entry IDs already in its evidence. The separate curator is not exposed to the investigation planner. Notebook entry deletion removes dependent Stage 36 claims/items/evidence/decision history, but does not delete Stage 33B source candidates or original sources. See [`STAGE_36_NOTEBOOK_KNOWLEDGE.md`](STAGE_36_NOTEBOOK_KNOWLEDGE.md) for the full owner boundary, migration, source verifiers, evaluation plan and limits.

## Explicitly incomplete in this slice

- No authenticated student ingress, source ingestion producer, live student data, deployed PostgreSQL, or approved live-model/student-data processing exists.
- The current source-reference verifier supports Stage 33 conversation records only; other source owners need independently scoped verifiers.
- The continuation value supports application-managed repeated slices, but there is no persisted consolidation-run/checkpoint table, transactional outbox, durable backfill job, worker contributor, production broker or scheduling configuration. Interrupted historical backfill is not yet a crash-safe workflow.
- Stage 33's conversation repository offers bounded per-conversation reads and metadata pagination, not general text search. Stage 33B page iteration is not proof of semantic recall: the model can still miss relevant assertions, and source-query formulation affects recall.
- The current investigation still has per-slice caps and a bounded context packet. It reports remaining cursors honestly, but it does not promise exhaustive student-history search in one request; Stage 32 token allocation remains deferred.
- A large synthetic 100-session/years-scale evaluation suite, test runs with hundreds/thousands of assertions, failure-injection for every migration/write stage, and exact-head hosted acceptance remain required before calling Stage 35 complete.
- Notebook-specific lifecycle operations are implemented, but retention schedules, backup handling, legal erasure, and cross-store deletion remain outside this stage.

## Research and design decisions

- [LongMemEval (ICLR 2025)](https://arxiv.org/abs/2410.10813) / [OpenReview](https://openreview.net/forum?id=pZiyCaVuti): evaluate extraction, multi-session reasoning, temporal reasoning, updates and abstention separately. Its curated benchmark does not prove real student coverage and does not require user-facing source citations.
- [Memora (Findings of ACL 2026)](https://aclanthology.org/2026.findings-acl.1337/) / [arXiv](https://arxiv.org/abs/2604.20006): evaluates long-duration personalized-memory tasks and explicitly penalizes forgotten/invalidated memories used as current. It is simulated and does not replace student-specific policy/evaluation.
- [W3C PROV-DM](https://www.w3.org/TR/prov-dm/): informs the separation among source entities, curation activity and responsible agent; WaxPrep uses small relational source references, not a PROV graph dependency.
- [PostgreSQL LIMIT/OFFSET](https://www.postgresql.org/docs/current/queries-limit.html): paging requires deterministic unique ordering; the repository uses keyset pagination with a stable UUID tie-breaker, and a page size is distinguished from total traversal.
- [PostgreSQL row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html), [constraints](https://www.postgresql.org/docs/current/ddl-constraints.html), and [transaction isolation](https://www.postgresql.org/docs/current/transaction-iso.html): motivate forced RLS, composite scope constraints, short transactions and explicit version checks instead of overwriting a concurrently updated projection.
- [AWS guidance on idempotent APIs](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/): informs stable caller-supplied operation IDs and rejecting key reuse with different input.

These sources inform architecture and test design. Benchmark results are not product guarantees; all source references, dates, scope, contradictions, uncertainty and failures still require explicit application semantics.

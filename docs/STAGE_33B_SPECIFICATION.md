# Stage 33B — Cross-domain relationship discovery specification

**Status:** Active — authoritative implementation scope; real-source activation remains gated  
**Authority:** This specification supersedes the original Stage 33B proposal-only wording in the supplied New Construction Roadmap. It describes the current repository boundary and completion work, not approval to process real student records.  
**Last reconciled:** 2026-12-06  
**Architecture:** PostgreSQL remains authoritative; source-aware relational graph; no mandatory graph/vector service.

## Purpose

Stage 33B is WaxPrep's reusable, source-aware relationship-discovery and provenance capability. It derives open-vocabulary assertions and possible links from separately owned source records, preserves their revision, evidence, provenance, uncertainty and scope, and offers bounded candidate retrieval and graph paths to authorized internal consumers.

**Discovery is not truth.** Extraction, a verbatim quote, a semantic-support assessment, a link rationale, a retrieval rank, a graph path, and a model confidence are different things. None alone confirms a proposition, establishes causality, merges entities, or authorizes a teaching claim. Conflicting claims coexist. Original source owners remain authoritative.

The system does not assume every source is educational, every conversation should be processed, or that a fixed subject/predicate dictionary can anticipate the domain. It never identifies students by name similarity.

## Ownership and interfaces

- **Stage 33B owns:** source-versioned discovery activities; candidate assertion and link provenance; evidence-span anchors; run checkpoints; idempotency; candidate-generation coordination; unaccepted entity-mention and possible-match data contracts/storage only (no mention extractor, match generator or operational matching pipeline is implemented); bounded, partial-aware graph paths; privacy-safe evaluation contracts.
- **Source owners own:** original records, source revision IDs, content, authorization, owner/tenant scope, source correction and revision semantics. Stage 33B gets source content only through an explicitly registered source-owner resolver and does not copy a corpus.
- **Stage 19 owns:** execution transport. Stage 33B contributes typed jobs; the transactional outbox can publish an opaque revision event, not source text. Broker delivery may repeat; run keys and transactional batch identity make effects idempotent. If a bounded run remains partial, a continuation submitter must be composed; otherwise the handler raises a transport-visible failure rather than returning a successful deferred result that the Taskiq adapter would simply acknowledge.
- **Stage 25/26 own:** authenticated identity and authorization. `SecurityContext` is a post-authentication scope value, not proof of identity. Every database operation rechecks active membership and owner/tenant scope; a queue message is not student authentication.
- **Stage 28 owns:** lifecycle policy. Stage 33B can enumerate source-to-derived dependencies and execute only future authorized operations. This implementation does not choose retention periods, erasure rules, or deletion/correction policy.
- **Stage 29–32 own:** model registry/routing, provider I/O, and token/context accounting. Stage 33B records configured execution provenance; it does not create another registry or claim character bounds are token budgets.
- **Stage 34 owns:** task-specific investigation and relevance selection. Stage 33B supplies bounded, scoped candidate capabilities, not a controller.
- **Stage 36 owns:** Notebook knowledge claims and curation. A candidate assertion or edge is not promoted by reference.
- **Stage 37 owns:** shared lexical/exact/prefix/fuzzy retrieval. Stage 33B consumes its candidate references and does not add a second lexical engine.
- **Stage 38 owns:** provider-neutral embedding profiles, derived-vector storage and semantic retrieval. Its current registered vector source is active Notebook revisions; Stage 33B continues to use Stage 37 lexical candidate retrieval plus explicitly injected providers. No Stage 38 semantic assertion provider is registered by default; adding one needs a separately reviewed source-owner adapter and tests.
- **Stage 39 (future Teacher) owns:** teaching behavior. It may receive typed candidate/uncertainty context, but must not treat candidate paths as facts or infer a transitive relationship from a chain.

## Provenance and evidence model

A discovery key binds an owner-resolved source reference to a source revision, SHA-256 digest, source type, idempotency key and pipeline version. Optional occurrence/creation/modification timestamps keep distinct meanings. Before extraction, the source owner resolves the exact revision under the caller's active scope; the worker verifies returned scope, revision and digest. The new `ModelBackedDiscoveryProcessor` sends extraction and relationship-comparison work through the existing injected `generate_text` model-adapter port. `build_model_backed_discovery_processor(...)` is the composition seam: pass the same `AdapterSelection.model` chosen by `CompositionRoot`, the Stage 37 federation and the scoped assertion repository. With the configured gateway adapter, these calls use its real API route; with an explicitly selected test adapter they use that test adapter. No local deterministic or keyword heuristic is substituted for semantic judgment.

Evidence spans use half-open character offsets into that exact revision and preserve the exact quote, digest, revision ID, optional segment, evidence type and extraction method. The current extraction path accepts only exact source substrings. This proves quote presence, not semantic support. The model-backed verifier also uses the existing `generate_text` adapter (or an explicitly separate injected verifier adapter). It returns possible support outcomes `supported`, `partial`, `ambiguous`, `contradicted`, `unsupported` and `insufficient`; these are review outcomes, not truth labels. If extraction and verification use the same configured model profile, the second call is a separate assessment but **not independent model verification**. The execution record and method label must preserve that caveat. A separate approved model profile or human adjudicator is needed before describing a verifier as independent. When no verifier is configured, assessment stays `unassessed`.

Each assertion records extraction/pipeline/schema and prompt versions/digests, configured model identity/version where available, correlation ID, optional usage and a separate support assessment. Raw source text, prompts and model output are not persisted as logs. Evidence excerpts are restricted derived data, subject to the same owner boundary and future Stage 28 lifecycle decisions.

Each relationship candidate has its own rationale, open relationship description, optional open kind, direction, uncalibrated model self-assessment, verification state and derivation/run provenance. Endpoint evidence does not establish the relation between endpoints. Contradictions and qualifications are retained rather than collapsed. Candidate entity mentions are source-anchored; possible matches have independent evidence signals and uncalibrated scores; there is no entity-identity decision or automatic merge.

## Durable operation and publication

The synchronous compatibility method is now strictly bounded (default 10 comparison pages, configurable only up to a hard cap) and refuses to claim completion when it runs out of budget. It never buffers an unbounded history. Long investigations use `DurableDiscoveryWorker`:

1. Source owner commits a revision and may insert a trusted source-available event into the outbox in the same PostgreSQL transaction.
2. An outbox dispatcher leases a bounded batch using `FOR UPDATE SKIP LOCKED` and submits a versioned Stage 19 message containing an opaque source reference/digest and scope—not student text. An expired lease allows safe redelivery.
3. A registered worker resolves the source through its owner and verifies revision, digest and scope.
4. An idempotent run stages extraction, evidence anchors, execution provenance and verification results once. Candidate IDs are persisted before comparison so retries reuse them.
5. Each bounded comparison batch stores exact input IDs, source-owned continuation cursor, output candidates and next checkpoint atomically. No unchecked model-supplied ID is accepted.
6. A per-invocation budget can return `partial` with durable cursor and counters. The next invocation resumes there. Transient failure retains the last committed checkpoint. Cancellation of a worker task/process is an execution interruption, not a terminal domain cancellation: it leaves the last committed checkpoint intact and releases only that worker's fencing lease for a later idempotent retry. A deliberate domain cancellation remains a distinct terminal state and is never reported as completion.
7. Assertions and links are exposed to existing consumers only after the complete run is atomically published. The persistence adapter verifies batch sequence, staged-target coverage, and that only the final target batch is marked complete; a processor's `complete` flag alone cannot publish a partial scan. Partial staged output is not visible as a completed graph.

Run creation is idempotent by owner-scoped idempotency key; reusing a key for a different revision or pipeline is rejected. Completed comparison batches have stable `(run_id, batch_index)` identity. Expired outbox leases are reclaimable without a manual status reset, and empty extraction is a valid ready-to-publish run with no assertion or comparison rows. Durable run leases renew during long model calls; every claim has a fresh UUID fencing token, and stage persistence/publication checks that token against the unexpired lease under a locked transaction, rejecting stale workers after a competing claimant takes over. No authenticated production source producer, real source resolver registry, live model profile, broker deployment, or worker composition is configured in this repository.

## Candidate generation and graph reads

Stage 37 lexical candidate hits are adapted into `CandidateReference` values. A provider-neutral multi-stage generator can union Stage 37 lexical and explicitly injected candidate providers (and future entity signals), deduplicate by assertion ID while retaining every provider/rank/strategy, order only by ordinal reciprocal ranks (fixed constant 60 and deterministic UUID ties), and resolve every candidate through the owner repository before comparison. Stage 38's current Notebook vector index is not an assertion index and is not registered as a Stage 33B candidate provider. Raw provider scores are preserved as metadata and never directly compared. Provider failures or incomplete owner resolution mark the candidate set partial; a failed candidate provider does not become a successful empty result. Entity mention/match types and storage are groundwork only: this PR does not extract mentions, generate match candidates or persist an automated entity-matching result.

Graph access uses a dedicated PostgreSQL adjacency repository and breadth-first path service. Each hop reauthorizes tenant/owner scope, honors relationship/source filters, enforces maximum depth, fanout, work and result count, and returns cycle/path provenance plus explicit partial reasons. A returned path contains all existing candidate edges; the implementation does not synthesize a transitive edge or assert that endpoints are the same entity. It deliberately uses bounded owner-authorized adjacency calls rather than an unbounded recursive query. PostgreSQL's recursive `WITH`, `SEARCH` and `CYCLE` clauses were reviewed as an alternative; a database-side traversal can be revisited if measured workloads justify it, with equivalent work and RLS controls.

## Persistence and security

PostgreSQL is the sole authoritative store. Additive revision `33d000000000` follows the merged Stage 37 migration. It adds source revision/execution metadata and evidence/verification/temporal columns, relationship rationale/direction/provenance, durable run/checkpoint/batch tables, a source-event outbox, and owner-scoped entity mention/match candidate tables. New tables use forced RLS; composite scope foreign keys constrain references to the same tenant and owner. Run publication, assertion insertion and edge insertion share an authorized transaction. No update/delete policy or permission for destructive lifecycle work is added.

All reads must pass `PostgresDatabase.authorized_transaction`; source-owner resolution remains separate. Cursors are continuation state, never credentials; every page reauthorizes. Unknown source IDs and out-of-scope rows are not distinguished through consumer-visible lookup errors. PostgreSQL owners and privileged `BYPASSRLS` roles remain privileged; production role provisioning and authentication are outside this stage and restricted-role PostgreSQL tests are required.

## Evaluation and observability

Code tests verify contracts, exact revision digests/spans (including repeated-quote disambiguation), source-owner scope, strict link IDs, bounded/resumable checkpoints, idempotent batch progression, empty-extraction publication, expired outbox lease recovery, atomic publish invariants, same-source candidate exclusion, renewed run leases and stale-token fencing, candidate-rank union, graph cycles/limits, privacy boundaries, and Stage 34/36/37 compatibility. Human-adjudicated WaxPrep labels are required before quality claims. Utilities support precision/recall and ranking metrics plus Brier score, expected calibration error, selective precision/recall and abstention thresholds. No labels, scores or calibrated thresholds are fabricated.

Existing OpenTelemetry infrastructure should record privacy-safe stage durations/counts/outcomes and correlation IDs, never raw student content, prompts, quotes, tenant IDs or principal IDs. Arize Phoenix is a development/evaluation option only after privacy review, initially with synthetic or approved redacted data; it is not a production dependency or a student-data store. Graphify and Context7 are engineering research tools, not runtime dependencies. Graphiti may be studied in isolated synthetic sandboxes, not connected to live student data or wrapped into WaxPrep runtime.

## Technology decisions and research

- PostgreSQL remains authoritative. No Neo4j, FalkorDB, Temporal, RDF store, OpenSearch, duplicate text index or vector database is required by this implementation.
- Stage 19's Taskiq boundary is the first worker integration seam. Temporal's durable execution and history model is a reference for recovery, but adoption requires measured workflow needs and deployment review; it is not added as a dependency.
- W3C PROV-O's Entity/Activity/Agent and used/generated/informed-by concepts guide the relational provenance fields; no RDF ontology runtime is introduced.
- pgvector's exact/approximate modes and filtered-search recall behavior are Stage 38 research, not duplicated here.
- PostgreSQL's RLS documentation highlights table-owner and `BYPASSRLS` behavior; forced RLS and restricted-role integration tests remain mandatory.

Primary references: [W3C PROV-O](https://www.w3.org/TR/prov-o/), [PostgreSQL recursive queries](https://www.postgresql.org/docs/current/queries-with.html), [PostgreSQL row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html), [Temporal durable execution](https://docs.temporal.io/durable-execution), [pgvector](https://github.com/pgvector/pgvector), [Arize Phoenix](https://arize.com/docs/phoenix), [Graphiti](https://github.com/getzep/graphiti), [Context7](https://context7.com/docs/overview), [LongMemEval](https://arxiv.org/abs/2410.10813), and [LoCoMo](https://aclanthology.org/2024.acl-long.747/).

## Acceptance and explicit gates

The core implementation must pass the repository's blocking static analysis, full unit/architecture/contract/regression suites, offline Alembic SQL, schema metadata check, and PostgreSQL 18/19 migration plus restricted-role owner/tenant integration at the exact PR head. No merge occurs without a separate explicit merge instruction.

The PR does **not** claim the following external gates are complete:

- team-adjudicated extraction, relationship, entity, temporal and abstention qrels; calibration or representative workload SLOs;
- live authenticated Stage 25/26 producer, approved source resolver implementations, production broker/model configuration or real student records;
- Stage 28 retention, correction, source deletion, legal erasure, backup restoration or downstream cascade policy;
- route-aware Stage 32 token budgeting;
- A Stage 33B-specific Stage 38 semantic assertion adapter and filtered approximate-index recall tests; the existing Stage 38 Notebook integration does not cover assertion vectors.
- actual Stage 39 Teacher consumption, and Phoenix telemetry/privacy deployment approval.

These are not reasons to leave the technical core vague. They are independent real-world decision, data or deployment gates and are documented as such.

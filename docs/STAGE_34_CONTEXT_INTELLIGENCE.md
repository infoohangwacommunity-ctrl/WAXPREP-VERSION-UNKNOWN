# Stage 34 — Context Intelligence

**Status:** Active — initial internal investigation capability implemented; student-facing and production processing flows remain unavailable  
**Owner:** Request-scoped, evidence-oriented investigation over explicitly composed, authorized source capabilities; evidence selection and Teacher-context construction  
**Research checked:** 2026-12-05 against Adaptive-RAG (NAACL 2024), IRCoT (ACL 2023), W3C PROV Primer, Anthropic context-engineering research, and OWASP prompt-injection guidance

## 1. Purpose and boundary

Context Intelligence (CI) investigates the information needed for one current task and prepares a bounded, source-linked context packet for a future Teacher. CI investigates; the Teacher teaches. CI does not own original conversation records, Stage 33B candidate generation/persistence, authentication, lifecycle policy, broad search infrastructure, embeddings, teaching behavior, or model routing.

The first implementation is an internal service, not a route or public product capability. It runs only when composition has a concrete PostgreSQL runtime and a selected model adapter exposing generic text generation. It does not create a verified user identity path, populate production sources, or contact a model at application startup. The gateway is still opt-in; the deterministic fake planner returns a no-retrieval result.

The product package is `waxprep.context`. It is deliberately separate from `waxprep.ci`, which is engineering acceptance/continuous-integration tooling.

Stage 39's internal `ApplicationDependencies.tutoring_turn` coordinator invokes the composed investigator when called and passes the prepared outcome to the Teacher. There is no authenticated student-facing route or automatic investigation; the coordinator fails closed when CI is unavailable. See [Stage 39](STAGE_39_TEACHER.md) for unresolved security, context-budget and production gates. Stage 33B's durable source-ingestion worker is a separate producer-side path and is not automatically run by a CI investigation. CI currently registers selected read capabilities (model-mediated relevance, assertion resolution, and bounded one-hop link reads); it does not expose the Stage 33B multi-hop graph traversal, lifecycle dependency enumeration, or entity-match foundation as tools. Those require deliberate tool registration, authorization review and tests before CI can use them.

## 2. Implemented request and result flow

`InvestigationController.investigate(request, SecurityContext)` performs one bounded, request-scoped investigation:

1. Supplies the current task, optional known conversation reference, actually registered read-capability descriptions, and evidence already retrieved to the planner.
2. Accepts a strict structured plan, including a valid no-retrieval plan.
3. Validates each named capability and JSON argument shape. Capabilities receive the trusted `SecurityContext` from the caller, never from model arguments.
4. Requires each capability to validate resource references against current request/evidence before performing a source read.
5. Applies operation-count, round-count, per-operation timeout, serialized-result-byte, duplicate-call, and rendered-context limits.
6. Preserves source references and original-vs-derived evidence kinds, then gives the planner the bounded new evidence for a possible follow-up.
7. Returns a structured packet, a deterministic rendering, unresolved questions, searched/unavailable capabilities, omitted evidence IDs and bounded failure labels.

The model is a plan proposer only. It cannot add capabilities, set principal/tenant scope, issue SQL, write source data, or use an identifier that has not been grounded by the current request or prior evidence. Retrieved content is untrusted data, not instructions. Invalid/malformed proposals are rejected or reported as partial investigation; source failure does not become a successful empty result.

The current maximums are intentionally finite safety bounds in `waxprep.context.intelligence`: eight operations, four rounds, 200,000 serialized result bytes per investigation, 15 seconds per source operation, 15 seconds per planner call, 24,000 rendered characters, and 150,000 planner-input characters. Both the controller's planner call and each capability execution are wrapped in application-level asynchronous timeouts; a planner timeout returns a bounded `PARTIAL` outcome labeled `planner_timeout`, while cancellation continues to propagate. Stage 33B relevance model calls execute inside a capability call and therefore inherit the source-operation timeout. With at most four planner rounds and eight operations, these per-call bounds also cap cumulative execution time; they do not provide a token budget. These are code constants for this first internal slice, not a product cost-control system.

## 3. Registered read capabilities

Composition currently registers twelve read-only capabilities when a real `PostgresDatabase` and generic text generator are selected. It also exposes the separate `NotebookCurator` mutation boundary outside the planner capability set:

| Capability | Current behavior | Limits and semantics |
|---|---|---|
| `retrieval.search` | Stage 37 federates lexical, exact-phrase, prefix and fuzzy-lexical candidates across conversation records, Stage 33B assertions, active Notebook revisions and Stage 36 claims. When Stage 38 is explicitly configured, the same capability can request semantic or hybrid search; the vector leg currently covers active Notebook revisions only. Returns ranked source references, not original text. | Stage 37 lexical modes support inclusive recorded-time bounds, optional source selection, allowlisted source-qualified filters and returned-cursor continuation. Stage 38 semantic/hybrid modes are bounded relevance pages without cursor continuation and fall back to lexical results with a note when request options are unsupported or the selected sources contain no Notebook revisions. Hybrid uses ordinal reciprocal-rank fusion: other selected sources contribute lexical candidates; only Notebook revisions can contribute semantic candidates. Resolve every hit through its source owner. |
| `conversation.list_metadata` | Lists bounded owner-private conversation metadata, no message bodies | Keyset pagination. Its opaque cursor must have been returned by earlier evidence. |
| `conversation.resolve_record` | Resolves one conversation record ID to source-linked evidence; text may be omitted at limits | The ID must occur in authorized prior evidence, including an applicable Stage 33B source reference. Unknown/out-of-scope IDs return no source evidence. |
| `conversation.read_recent` | Reads a bounded chronological page from a known conversation | Conversation ID must be supplied by the trusted request or discovered earlier; older-page cursor must be returned by an earlier page. Existing repository limit: 100 records. |
| `relationship_discovery.find_relevant` | Stage 33B model-mediated relevance over one owner-scoped keyset page | The 20 limit is a page size, not the total candidate universe. Older pages are available through a source-evidence cursor; no embedding or truth judgment is implied. |
| `relationship.resolve_assertion` | Resolves a search-discovered Stage 33B assertion through its owner repository | Candidate wording, source excerpt, model confidence and un-normalized temporal context remain explicitly unverified. |
| `student_notebook.list_entries` | Reads one page of current active open-vocabulary Notebook entries with kind and provenance | The overview is read before planning; page cursor must have come from earlier Notebook evidence. |
| `student_notebook.read_entry` | Resolves one stable Notebook entry ID | ID must be listed by the current overview or an earlier authorized Notebook entry result. |
| `notebook.resolve_revision` | Resolves a search-discovered immutable Notebook revision through its owner repository | Returns the exact revision and recorded/observed/valid times; archived or deleted Notebook entries are unavailable. |
| `student_notebook.find_knowledge_neighborhood` | Reads bounded one-hop Stage 36 claims anchored by Notebook entry IDs already present in evidence | Not general graph traversal; claim state, stance and relation-specific evidence remain explicit. |
| `relationship_discovery.find_cross_source_links` | Reads bounded one-hop Stage 33B candidate links | Assertion IDs must be obtained from earlier in-scope evidence; each link remains an unverified candidate. |
| `notebook_knowledge.resolve_claim` | Resolves a search-discovered Stage 36 source-specific claim with state, stance and time semantics intact | The claim ID must come from earlier retrieval evidence; state/stance/evidence remain source-owned and are not a truth adjudication. |

Stage 33B retains its original `find_related` exact-mention API for literal source-owned use cases; CI does **not** register it. `find_relevant` model-selects IDs from one bounded owner-scoped page and returns a keyset cursor to the next page. The page size is at most 20; it is not the total history limit. The cursor is treated as untrusted input and accepted only if the same investigation evidence returned it. CI can resume a bounded slice using `InvestigationContinuation`, which binds the task and trusted principal/tenant and rechecks source authorization on every call. It is not a durable checkpoint or job queue. Stage 33B's relevance read adds no embeddings, a separate search index, or keyword rule, and it does not guarantee exhaustive model relevance.

The relationship-link read is a separate subsequent operation. Its IDs must come from earlier in-scope candidate evidence. Both endpoints are retained, and relationship descriptions remain candidate suggestions.

## 4. Conversation-history support

Conversation history remains the source owner. CI now uses new bounded source operations:

- `list_conversations(...)` returns owner-private metadata in descending `(created_at, id)` keyset order, capped at the existing history page maximum. It returns no message bodies.
- `get_record_by_id(...)` returns one exact original record only within the supplied trusted owner/tenant scope; missing and inaccessible records both return `None`.
- CI capabilities translate those operations into explicit metadata/original evidence. The metadata cursor is returned as scoped investigation evidence and cannot be invented by the planner.

The conversation source now participates in the Stage 37 PostgreSQL lexical/fuzzy retrieval coordinator. It searches its authoritative records in place and returns source references; CI resolves original message text through `conversation.resolve_record`. This provides indexed cross-conversation discovery without making search results authoritative or exhaustive.

A Stage 33B assertion referencing a conversation record can be resolved only if the source ID is the original conversation-record UUID and it is visible to the current trusted scope. Other source systems remain unavailable until they provide their own registered source resolver.

## 5. Model-mediated relevance over Stage 33B candidates

The Stage 33B domain repository now has a bounded `find_recent_assertions` read that scopes by principal and tenant and returns a deterministic, newest-first window of up to 20 assertions. `RelationshipDiscoveryService.find_relevant`:

- sends the current investigation objective and the bounded candidate records as distinct task/input data to its injected generic text generator;
- instructs the model to compare meaning and not use exact-word overlap as the selection rule;
- accepts only a strict list of assertion UUIDs that appeared in that exact input window;
- preserves original source references and evidence excerpts; and
- returns the selected candidate assertions without promoting them to verified facts.

The method can fail closed for malformed, incomplete, oversized, or invented-ID output. Model selection quality is not guaranteed by the interface. The 20-record recency window is an explicit recall limit, and the selected list is not a claim that all relevant candidate assertions were found. It uses no new dependency, vector store, embedding, graph backend, keyword mapping, or fixed student-topic taxonomy.

The existing `RelationshipDiscoveryService` is composed as the CI read adapter so CI invokes the Stage 33B domain operation, not its PostgreSQL implementation directly. Its persistence port is not exposed as a CI write capability.

## 6. Evidence, provenance, and context rendering

Each evidence value identifies source system and source record, optional source locator, evidence kind, source-record/discovery time when known, retrieval time, and bounded metadata. The kinds distinguish original records, metadata, derived candidate assertions, and relationship candidates. In particular:

- Stage 33 conversation text is original source evidence.
- Stage 33B assertions are derived candidates; their model confidence is recorded as explicitly uncalibrated.
- Stage 33B cross-source links are unverified candidate relationships.
- A verbatim excerpt check proves that an excerpt occurs in supplied source text, not that it entails the candidate assertion.
- Conversation `recorded_at`, Stage 33B `discovered_at`, and CI retrieval time are not interchangeable event/validity times.

A stale or incomplete first-read Notebook overview keeps the current investigation partial, even when other source operations succeed; a later successful read does not establish Notebook freshness. The planner selects evidence IDs only from evidence provided to it for the investigation. The context assembler returns selected evidence with its source links. If all selected evidence will not fit the character bound, it omits complete evidence records and returns their IDs in `omitted_evidence_ids`; it does not truncate a source quote while still presenting it as complete evidence. The rendered text states when evidence was omitted.

This borrows the provenance distinctions between entities, activities and agents from the [W3C PROV Primer](https://www.w3.org/TR/prov-primer/), without introducing PROV serialization, a graph database, or a universal provenance framework.

## 7. Stage boundaries and unavailable capabilities

- **Stage 27:** Object metadata exists, but there is no byte provider or content extractor. CI cannot inspect arbitrary uploaded files and does not register a document-content tool.
- **Stage 28:** Lifecycle architecture only. CI relevance/omission decisions do not create retention, correction, supersession, deletion, erasure, archival or recovery actions.
- **Stage 32:** Deferred. CI enforces investigation row/byte/time/call limits but does not claim token budgeting. A real Stage 32 budget and model-route context/token contract are still required before a complete Teacher context flow can claim budget correctness.
- **Stage 33/33B:** Storage/domain operations and a durable, bounded Stage 33B run/outbox/worker seam are implemented, but no authenticated producer populates production conversation or relationship records and no broker/source resolver is configured by default. This adds no external conversation channel, public student endpoint or live student-data flow. Empty storage remains a real no-evidence state.
- **Stage 35:** CI reads the Notebook overview before planning and can read active entries through scoped read-only capabilities. The separate typed `NotebookCurator` performs source-verified mutations; the Stage 34 planner never receives write capability. See [`STAGE_35_STUDENT_NOTEBOOK.md`](STAGE_35_STUDENT_NOTEBOOK.md) for implemented limits and outstanding requirements.
- **Stage 36:** CI can make a bounded, read-only one-hop neighborhood read of Notebook-owned, evidence-linked relationship claims using already-known Notebook entry IDs. Candidate, retained and disputed states remain explicit; no canonical fact adjudication or planner write capability is added. See [`STAGE_36_NOTEBOOK_KNOWLEDGE.md`](STAGE_36_NOTEBOOK_KNOWLEDGE.md).
- **Stage 37:** CI has a provider-neutral federation capability over four explicitly registered source adapters: conversation history, Stage 33B assertions, active Notebook revisions and Stage 36 claims. PostgreSQL provides lexical and pg_trgm word-similarity paths in each owner database. Relevance mode uses source-balanced reciprocal-rank interleaving; independent owner-local records at equal local rank tie and deterministic source/ID order breaks ties. It does not compare raw scores or collapse cross-source duplicates. Failures mark results partial. Search returns candidate references; source-owner capabilities resolve authoritative records. No external copied text corpus or exhaustive-recall guarantee is added.
- **Stage 38:** The existing CI `retrieval.search` capability routes semantic/hybrid requests through the Stage 38 coordinator. If no embedding provider is explicitly composed, or the requested source selection excludes Notebook, the coordinator returns Stage 37 lexical results with a clear degradation note and lexical strategy; it never labels lexical hits as semantic. Unknown source selections and filters remain rejected against the registered Stage 37 source set before fallback. With a provider, its pgvector leg searches exact, owner-scoped active Notebook revision vectors, while the other Stage 37 source families remain lexical. In hybrid mode, only Notebook can contribute semantic candidates; where both legs find the same Notebook revision, the fused reference preserves the semantic best-chunk locator. Unsupported filters, time bounds, cursors and historical sort options also safely degrade to Stage 37 lexical mode. Hits remain references resolved through source-owner capabilities. The mandatory first Notebook overview read is unchanged. There is no automatic search on every message, model-quality guarantee or production student-data approval.
- **Stage 39/40:** An internal Teacher consumes CI through the tutoring-turn coordinator. Stage 40 now includes an explicitly invoked, synthetic-only feedback-loop harness: pinned CI and independent Teacher benchmark fixtures are judged separately; deterministic validators compare synthetic baseline/holdout behavior; successful guidance is content-addressed and promoted only within an in-memory demonstration ledger. It is not connected to application/runtime CI, the Stage 39 coordinator, production sources, or an external provider, and does not process student data.
- **Authentication and privacy:** `SecurityContext` is trusted scope only after an external boundary verifies it. No verified public ingress currently exists. A live external model is not approved for real student data merely because a gateway adapter exists.

## 8. Security and operational behavior

Every protected source call uses the existing source repository and `authorized_transaction`; PostgreSQL checks active membership, explicit owner predicates, and forced RLS. CI itself never receives an engine/session. Composition injects concrete source adapters into the request-scoped service while lifecycle retains ownership of the database and model client. Each repository call obtains its own transaction/session; callers must not share an `AsyncSession` among concurrent operations.

The planner may suggest capability names and arguments, but the executor resolves them only against the composed read-only set, rejects extra input fields, and invokes each capability's reference validator before execution. Source identifiers cannot expand scope. Tool outputs are validated as typed evidence and bounded by serialized result size. Raw text, prompts and model outputs must not be added to ordinary logs or metric labels.

`waxprep.context` depends on the model-generation DTOs and the source-owning domain contracts for conversation history and relationship discovery. It does not import SQLAlchemy, `asyncpg`, PostgreSQL repositories, or storage providers. `CompositionRoot` is the only place that binds those typed domain reads to their concrete PostgreSQL adapters; the existing Import Linter provider-isolation contract continues to enforce that direction.

## 9. Research and design implications

- [Adaptive-RAG (NAACL 2024)](https://aclanthology.org/2024.naacl-long.389/) studies adjusting retrieval strategy to query complexity, including no-retrieval and iterative retrieval. CI supports no-retrieval and bounded follow-up; the paper does not justify assuming the current limited sources provide exhaustive recall.
- [IRCoT (ACL 2023)](https://aclanthology.org/2023.acl-long.557/) studies interleaving reasoning and retrieval for multi-step questions. CI permits a controller to give newly returned evidence to the next bounded planning round; it does not expose unrestricted agent execution.
- [Anthropic context engineering](https://www.anthropic.com/research/effective-context-engineering-for-ai-agents) frames context as a finite resource with diminishing returns and emphasizes minimal, high-signal information and clear tools. CI preserves explicit omission accounting and task-specific selection.
- [OWASP prompt-injection guidance](https://genai.owasp.org/llm2026/llm012026-prompt-injection/) covers direct and indirect injection through retrieved content and tool outputs. CI treats both task content and source evidence as untrusted; application policy and scope are not model-controlled.

These references inform design and tests; they are not proof of CI quality or a justification to add external retrieval frameworks.

## 10. Verification and known limits

Unit tests exercise plan validation, no-retrieval, sequential follow-up, malformed outputs, unknown tools, forged evidence IDs, source-reference grounding, duplicate/limit/timeout/error behavior, safe bounded rendering, source-adapter mapping, and the grounded read-only retrieval capability. PostgreSQL adapter unit tests cover scoped metadata discovery, record resolution, and candidate-pool SQL. Live PostgreSQL 18/19 integration has been extended to verify scoped conversation metadata discovery and source-record resolution using the repository's restricted runtime role; hosted acceptance is still required for those checks.

The repository mandates full line **and** branch coverage, strict mypy, Import Linter, documentation checks, PostgreSQL 18/19 tests, and exact-final-commit hosted acceptance. Local tests are not equivalent to hosted acceptance. No live PostgreSQL service, authentication provider, production data producer, external model call, or provider privacy approval is inferred from unit/fake composition tests.

### Bounded conversation record representation

Conversation history remains exact and owner-scoped, including empty and oversized
records. CI's conversation adapters return source-linked evidence
for each record in an authorized page. Records with actual non-empty content are
original-kind; empty records and omitted-content placeholders are metadata, not
original source quotations. If original text exceeds the 20,000-character
evidence limit or cannot fit the page's bounded serialized-result budget, the
adapter returns a placeholder with `content_omitted=true`; the placeholder is not
a quote or summary. An empty original is represented explicitly as empty without
marking content omitted. Page order and the source cursor are preserved. The
source record itself is never changed. Selected omitted-content records retain
their provenance and are named in `omitted_evidence_ids`; an investigation that
saw omitted content remains partial and warns about it even if the planner did not
select that record. Teacher receives these signals rather than treating omitted
content as absence. This is not a full-text or token budget: very large records
cannot be read in full by these CI capabilities. Multiple pages or prior context
can exceed the independent cumulative planner-input bound; this returns a
`LIMIT_REACHED` slice with a `planner_input_limit` failure and any valid cursor
checkpoint. If fetched evidence was never seen by the planner before that limit,
it is explicitly marked incomplete; the checkpoint can advance beyond such
evidence, and does not guarantee its recovery on continuation. This is not an
assertion that the unexamined content was empty. Continuation
is a scope-bound application handoff, not an authorization token or durable job;
source authorization is rechecked on each resumed source call. Checkpoints and
source content require the same privacy protection as the underlying history.

[Google AIP-158](https://google.aip.dev/158) emphasizes that pagination tokens
are not authorization and each request must be authorized. The
[OWASP Logging Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html)
reinforces excluding sensitive source text from logs. These are design inputs,
not claims of complete security, recall, or a token budget.

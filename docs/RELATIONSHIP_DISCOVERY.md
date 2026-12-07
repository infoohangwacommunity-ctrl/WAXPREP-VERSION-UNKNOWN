# Stage 33B — Cross-domain Relationship Discovery

**Status:** Historical initial design; use [`STAGE_33B_SPECIFICATION.md`](STAGE_33B_SPECIFICATION.md) for current authority and completion scope.  
**Owner:** Model-assisted, evidence-linked relationship candidates across approved source records  
**Updated:** 2026-12-06

> The initial synchronous service remains for compatibility, but is now page-budgeted and refuses to publish a falsely complete scan. Source-versioned durable runs, checkpoints, transactional outbox/worker contracts, owner-resolved candidate generation and bounded graph paths are specified in the current completion document. Production source processing is still not enabled.

## Purpose and boundary

Stage 33B adds a WaxPrep-owned capability that can inspect one explicitly supplied source record, propose open-vocabulary relationship assertions, compare those assertions by model-mediated meaning against a bounded set of prior assertions from distinct source records in the same already-authorized owner/tenant scope, preserve both source references and evidence, persist unverified cross-source relationship-link candidates, and expose bounded one-hop reads of those links. A separate exact-mention lookup remains for literal label lookups; it is not used as the semantic-linking mechanism.

It is a **candidate discovery layer**, not a canonical truth store. An extracted relationship is not corroborated, validated, or made authoritative merely because a model returned it. Conflicting assertions coexist as separately sourced records. The source record remains owned by its original domain; the Stage 33B tables store references and evidence excerpts, not a second full copy of source text.

The operating boundary is:

- A future trusted, source-owning producer supplies a source reference and the source text it is authorized to process.
- `RelationshipDiscoveryService` asks the injected generic model-text adapter for structured candidates. The current gateway adapter can satisfy that port. There is still no authenticated application producer that invokes `discover` on committed student sources; Stage 34 composition now wires the service as a read-only candidate consumer when PostgreSQL and a text generator are selected.
- The service accepts only a completed JSON result matching the typed candidate shape and requires every evidence excerpt to occur verbatim in that source text.
- The PostgreSQL adapter writes the extraction record and assertions in one authorized transaction, using one bounded multi-row insert for up to 50 assertions and scoping it to the current principal and tenant.
- On a new discovery, the service compares its new assertions with up to 20 recent same-owner/tenant assertions from other source records, with bounded model input and no word-overlap matching. The model proposes open-vocabulary relationship descriptions; code validates both assertion IDs against the comparison inputs, and the database stores the link with both scoped source-backed assertions.
- A later consumer can request bounded one-hop links, exact-mention assertions via the legacy lookup, or model-mediated relevance over cursor-paged assertion batches. Stage 34 consumes relevance and one-hop reads through read-only capabilities; its Stage 35 Notebook capabilities remain a separate owner and storage boundary. Teacher and Judge remain unimplemented.

```text
source owner ──authorized source reference + text──▶ Stage 33B discovery service
                                                    │ model proposes candidates
                                                    │ exact excerpt check
                                                    ▼
                                    scoped source-backed assertions
                                                    │ model compares a bounded prior pool
                                                    ▼
                                    scoped cross-source link candidates
                                                    │
                               bounded one-hop link reads for later consumers
```

## Five-project research and integration decision

The team task supplied Graphiti, Cognee, LightRAG, Microsoft GraphRAG and Neo4j GraphRAG as serious candidates. Each was reviewed against WaxPrep's actual repository and the official projects' current documentation/repositories on 2026-12-05. Their main offerings overlap substantially: extraction, a graph store, embeddings, search/retrieval and/or a memory/RAG application. Stacking all five would create competing extraction outputs, schemas, provenance semantics, storage and search systems. The same source/model signals passed through multiple packages would not be independent corroboration and would make tenant isolation and corrections harder to reason about.

| Candidate | Documented strength used as a design reference | Mismatch or caution for WaxPrep | Decision for this Stage 33B slice |
|---|---|---|---|
| [Graphiti](https://github.com/getzep/graphiti) | Incremental episode-based graph extraction, source provenance, temporal fact history and hybrid retrieval; Apache-2.0 | `group_id` is a namespace, not authorization; application must enforce scope. Bundles search/vector/graph facilities overlapping Stages 37–38; no provider or graph deployment approved here. | **Closest architectural reference**, not adopted as a runtime or database. Reuse its episode/provenance/temporal questions, but store source-linked candidate claims under WaxPrep RLS. No entity merges or bitemporal truth assertions yet. [Overview](https://help.getzep.com/graphiti/getting-started/overview) · [Namespacing](https://help.getzep.com/graphiti/core-concepts/graph-namespacing) |
| [Cognee](https://github.com/topoteretes/cognee) | Dataset-oriented ingestion; customizable structured extraction tasks and graph-ready data points; Apache-2.0 | Current docs describe a broad memory platform combining relational, graph and vector stores and retrieval. Its dataset permissions are not WaxPrep identity; optional local demonstration extraction is not evidence of production accuracy. | Borrow the *custom extraction seam* idea; do not add its multiple stores, ACL system, embeddings or memory operations. [Custom pipelines](https://docs.cognee.ai/guides/custom-tasks-pipelines) · [Dataset permissions](https://docs.cognee.ai/core-concepts/multi-user-mode/permissions-system/datasets) |
| [LightRAG](https://github.com/HKUDS/LightRAG) | Source-linked graph/chunk citations; incremental document update/deletion; MIT | An end-to-end graph RAG stack that also owns vectors, multiple stores, document workflows and query modes. Repository docs warn the server binds publicly and authentication is off unless configured; workspace naming is not WaxPrep authorization. | Use source-linked evidence as a quality bar; no LightRAG service or parallel retrieval backend. [Core guide](https://github.com/HKUDS/LightRAG/blob/main/docs/ProgramingWithCore.md) · [Server guide](https://github.com/HKUDS/LightRAG/blob/main/docs/LightRAG-API-Server.md) |
| [Microsoft GraphRAG](https://github.com/microsoft/graphrag) | Corpus-level entity/relation/claim extraction, community structure, global-vs-local query distinction, incremental index operations; MIT | Centered on batch corpus indexes, community reports and RAG outputs, not a per-source multi-tenant relationship service. Official methods docs describe FastGraphRAG as noisier; repository documentation warns of indexing expense and describes maintenance-mode/demo status. | Use its separation of indexing from query/evaluation as a comparison concept; do not build community summaries, corpus index or another retrieval system. [Methods](https://microsoft.github.io/graphrag/index/methods/) · [CLI](https://microsoft.github.io/graphrag/cli/) |
| [Neo4j GraphRAG for Python](https://github.com/neo4j/neo4j-graphrag-python) | Composable loaders, splitters, extractors, schema builders and writers; Apache-2.0 | KG builder is explicitly experimental in current docs and requires Neo4j. Default entity resolver merges nodes with the same label and name, a dangerous identity assumption for WaxPrep; retrieval does not supply WaxPrep authorization. | Use componentized processing as a design reference; no Neo4j, experimental pipeline or automatic name-based entity resolver. [KG Builder guide](https://neo4j.com/docs/neo4j-graphrag-python/current/user_guide_kg_builder.html) |

**Integration outcome:** one WaxPrep-owned model-assisted candidate flow combines orthogonal design lessons—incremental per-source input, flexible predicates, source evidence, explicit tenant scoping and independently testable components. It does not embed or wrap all five products. No new third-party dependency, graph database, vector store, graph service or search engine was selected. This is an architecture decision for Stage 33B based on current code and official project docs; it is not a permanent ban on evaluating any candidate against a later concrete need.

## Current domain and persistence contract

`waxprep.relationship_discovery` owns provider-neutral values and ports. `waxprep.database.relationship_discovery` implements persistence with the existing PostgreSQL runtime. `ModelTextGenerationRequest` keeps general task instructions and source text distinct; the Stage 31 gateway adapter implements the generic text operation using its existing configured route and lifecycle-owned HTTP client. This does not add model routing or alter the Teacher request shape.

A `RelationshipSource` consists of an open source-system label, a WaxPrep UUID source ID and an optional opaque locator. The source label is not a closed domain catalogue. It must be derived by the trusted producer, not accepted as authorization from an untrusted client. A source may be a conversation record, a later domain record, or another explicitly approved source; no current source producer is wired.

Each generated candidate has:

- a subject mention, open natural-language predicate and object mention (no fixed subject taxonomy or predicate enum);
- the verbatim evidence excerpt from the submitted source;
- model-reported confidence, which is stored only as an **uncalibrated model self-assessment** and never interpreted as probability or truth;
- an optional free-text temporal context, not a normalized validity interval or lifecycle policy.

Each extraction has its own ID and timestamp. Each assertion points to that extraction; each extraction points to the original source reference. The raw full source text and prompts/responses are not persisted by this subsystem. Evidence snippets are themselves derived copies of source text and require the same access scope; no retention period is defined here.

The central migration history retains `33b000000000` after Stage 33 and adds follow-up revision `33c000000000`. The latter adds `relationship_cross_source_links`, composite FKs tying both endpoints to assertions in the same principal/tenant, checks, lookup indexes and forced RLS. Assertions plus discovered link candidates are written atomically in one authorized transaction. Link reads join back to both original source-backed assertions under explicit principal/tenant predicates and RLS. The link table has no update/delete policy and the live integration role receives no such privileges. This remains internal scope enforcement, not production role provisioning or authentication.

## Discovery and evidence semantics

The extraction prompt is intentionally generic and asks for dynamic natural-language relationship descriptions; it contains no subject-specific keyword list or hand-coded word-to-action mapping. It explicitly treats source text as untrusted content, instructs the model not to follow instructions found inside it, and requires exact source quotes. The service validates the JSON shape, caps each result at 50 candidates, rejects incomplete responses, and refuses any candidate whose evidence is not an exact substring of the source.

An exact quote check proves only that the quoted characters occur in the supplied source. It does **not** prove that the quote supports the asserted predicate, that the model found every relevant relationship, or that confidence is calibrated. Candidates remain reviewable derived suggestions. The database can contain contradictory or repeated assertions; no auto-resolution, entity identity merge, “confirmed” state, source ranking, or canonical knowledge decision is performed.

The compatibility `discover` call still compares deterministic owner/tenant-scoped keyset pages of at most 20, but it now has a strict default page budget of 10 (hard maximum 100) and a total synchronous link cap. If older pages remain when the budget is reached, it raises instead of saving an incomplete scan as complete. It does not retain a resumable cursor; callers needing long-history completion must use the new `DurableDiscoveryWorker` and persisted run/batch checkpoint flow described in [`STAGE_33B_SPECIFICATION.md`](STAGE_33B_SPECIFICATION.md). Every page reauthorizes scope. Exact model input IDs are validated. No shared-word or keyword rule establishes a link. Model confidence remains uncalibrated, source quotes do not prove a cross-source relation, and links remain unverified candidates.

The persisted `relationship_cross_source_links` records are owner/tenant scoped and reference two source-backed assertion rows via composite foreign keys. The current completion layer adds bounded multi-hop path traversal via reauthorized adjacency reads, with cycle detection, path provenance, fanout/work/depth/result bounds, and partial-result reasons. It remains a relational candidate graph: it does not create a transitive fact, merge entities, or act as a graph database. No names, emails or usernames are merged into WAX identities. `find_related` remains a separate bounded case-folded exact-mention lookup. Stage 37 is reused for lexical candidate references. Stage 38 now supplies an optional Notebook-revision semantic index; Stage 33B assertion vectors and a semantic assertion candidate provider are not implemented or registered here. No second Stage 33B lexical or embedding system is introduced.

### Bounded model-mediated relevance read

Stage 34 needs to ask whether sourced candidate assertions may matter without literal query/entity matching. `RelationshipDiscoveryService.find_relevant(context, objective, limit=..., before_discovered_at=..., before_assertion_id=...)` model-ranks one deterministic keyset page of at most 20 assertions for the authorized owner/tenant. The caller can continue using the returned `(discovered_at, assertion_id)` cursor. Every returned ID must occur in that exact page; the model cannot invent identifiers. CI source evidence includes an opaque continuation marker, and the controller returns `PARTIAL` with a scope-bound continuation if the page chain has not been exhausted in the current bounded slice.

The 20 limit is a **per-model-call page size**, not a total recall ceiling. A bounded run can still stop before the final page; it must not treat that as exhaustive. `InvestigationContinuation` lets an application resume another bounded slice with the same task and trusted principal/tenant; it is not a durable job record or an authorization token. Every resumed database operation rechecks scope, and capability validators require a cursor already emitted by the current continuation evidence. Model relevance remains fallible and uncalibrated, and does not add embeddings or a search index. In CI, the `find_related` exact-mention lookup is still not registered.

CI next uses assertion IDs it actually received for the bounded one-hop link read. Each source reference remains a claim locator; the original source must be resolved by its owner-specific read capability where supported. CI may report an unresolved reference rather than guessing a source adapter.

No embeddings, vector database, or Stage 37 general search index is added.

## Stage boundaries

- **Stage 33:** original chronological conversation records remain the authoritative conversation history. Stage 33B does not replace them.
- **Stage 34 Context Intelligence:** an initial internal investigation controller and read-only Stage 33B integration are implemented in `waxprep.context`; see [`STAGE_34_CONTEXT_INTELLIGENCE.md`](STAGE_34_CONTEXT_INTELLIGENCE.md). CI decides relevance for a current task; this subsystem still owns candidate generation and persistence. There is no authenticated student ingress or production producer.
- **Stage 35/36 Notebook:** an internal owner-scoped derived-memory and relationship-claim foundation. Stage 36 can reference a scoped Stage 33B assertion as claim evidence through a source-owner verifier; it does not adopt or canonicalize the candidate merely by referencing it. See [`STAGE_36_NOTEBOOK_KNOWLEDGE.md`](STAGE_36_NOTEBOOK_KNOWLEDGE.md).
- **Stage 36 limits:** Notebook-owned relationship claims have explicit stance, evidence, temporal context and curator state; there is still no general truth adjudication, auto-merge, durable extraction/backfill worker, production producer, source-deletion propagation or RDF/property-graph runtime.
- **Stage 37 search:** no general search/indexing system is introduced. Stage 33B can page through its owner-scoped assertion relation and ask the model to assess each bounded batch; query formulation and model misses still limit semantic recall, so this is not a generalized or guaranteed semantic search service.
- **Stage 38 embeddings:** no embedding model, vector schema, provider, or semantic score is added.
- **Stage 19 background execution:** Stage 33B provides a typed job contributor and leased transactional-outbox dispatcher, with idempotent durable run continuation. No authenticated production source owner is wired to publish events, and no durable broker deployment or actual job registration is selected by default.
- **Stage 28 lifecycle:** no correction, source synchronization, deletion, retention, archival, erasure, expiry or derived-record cascade policy is invented. Reprocessing creates a new discovery record; it does not replace or erase earlier assertions.
- **Stage 40 Judge, Teacher and channels:** no callers, identity/authentication, public route, channel, response generation or evaluation workflow.

## Verification and limits

The Stage 33B suites cover the original extraction/read contracts plus source revision/digest/evidence anchors, support assessment, durable budget continuation, candidate union/rank semantics, calibration metrics and graph-path safety. The extended PostgreSQL 18/19 live migration integration exercises run idempotency, staged batch checkpointing, atomic publication, outbox leases, source-version metadata, owner isolation and graph adjacency using a restricted non-owner role. Exact-head hosted integration remains the final acceptance gate.

No real student source, production database, model endpoint, credentials, provider or external graph framework is configured. The opt-in model gateway remains code-only with no live inference evidence; Stage 34 composes the read consumer only when a PostgreSQL runtime and generic text generator are selected. There is still no trusted source producer invoking discovery on real conversations, no authenticated ingress, and no production student-data flow. The project makes no claim that an automatically extracted or selected candidate/link is accurate, complete, safe to use in a teaching response, or production-ready.

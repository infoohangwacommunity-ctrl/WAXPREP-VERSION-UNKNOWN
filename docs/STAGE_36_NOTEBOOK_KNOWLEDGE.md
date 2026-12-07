# Stage 36 — Notebook Knowledge Relationships

**Status:** Initial internal relationship-claim foundation implemented; not a complete knowledge-governance or production student-data flow  
**Owner:** Student Notebook  
**Database revision:** `36a000000000` (parent `35a000000000`)  
**Research checked:** 2026-12-06

## Purpose and ownership

Stage 36 gives the Stage 35 Notebook a separate, typed relationship-claim capability. Notebook remains the owner of persistent student-specific derived understanding; Stage 33B remains the owner of source-linked extraction candidates and cross-source link candidates; Context Intelligence (CI) retrieves relevant evidence for a current task but owns neither store. This adds no second knowledge product, graph service, vector store, or taxonomy.

A relationship is represented as an independently identified, source-specific **claim**, not an unqualified edge or canonical truth. Concept labels and predicates are open text. Stable endpoint IDs preserve distinct references; labels are never automatically merged. A claim has its own stance, curation state, source evidence, recorded/observed/valid times and revision number. `retained` means a curator chose to keep the claim in the Notebook; it does not mean the proposition has been independently proven.

Missing data means **unknown/not recorded**, not false. Explicit denial is a distinct claim stance. Contradictory claims may coexist. Endpoint evidence does not automatically prove the relationship between endpoints; each relationship claim must carry its own evidence. Exact source identity/excerpt verification establishes that the excerpt is present in an owner-authorized source, not that a model interpretation is entailed.

## Current implementation

- `waxprep.notebook_knowledge` provides provider-neutral open-vocabulary knowledge-item references, relationship claims, claim evidence, curation decisions, lifecycle states, optimistic revisions and bounded-page contracts.
- `PostgresNotebookKnowledgeRepository` uses the existing authorized PostgreSQL transaction boundary. New tables link knowledge items to active Notebook entries and constrain both claim endpoints, evidence and decisions to the same Notebook/tenant/owner through composite foreign keys.
- Migration `36a000000000` adds knowledge-item, claim, evidence and decision tables with checks, query indexes, forced row-level security and owner-scope policies. CI verifies live PostgreSQL migrations on 18 and 19. There is no graph database dependency.
- `NotebookKnowledgeCurator` is a separate application write dependency, not a CI planner tool. It verifies each evidence reference through its source-owning verifier before proposing a candidate. Decisions record actor, rationale, previous/new state and operation ID. Candidate → retained/disputed/rejected/retracted and later explicitly allowed transitions are version checked.
- A dedicated Stage 33B reader resolves one assertion by ID under the same trusted principal/tenant. The Notebook verifier checks the Stage 33B assertion ID, optional assertion locator/time, and exact excerpt; it does not elevate the candidate into truth. Conversation-history relationship evidence is also verified through the conversation owner. Unsupported sources fail closed.
- Stage 34 registers `student_notebook.find_knowledge_neighborhood` as a **read-only, one-hop, page-bounded** capability. Its anchor entry IDs must already occur in Notebook overview/entry evidence. It returns claim status, stance, independent evidence and temporal qualifiers, plus a cursor when older claims remain. CI must not describe this page as an exhaustive graph traversal.
- Knowledge-layer writes advance the Notebook aggregate version and mark its overview stale. Notebook-specific deletion removes dependent knowledge claims, evidence, decisions and endpoint item references before removing the Notebook entry. If a surviving claim on another active entry points to a deleted claim via `supersedes_claim_id`, that historical pointer is cleared in the same transaction so the self-referential `RESTRICT` FK cannot block deletion; the surviving claim itself remains intact. This is still not global erasure: Stage 33 history, Stage 33B candidate data, backups and other systems are not deleted.

No automatic extractor currently writes Stage 36 claims, no authenticated student or curator UI exists, no production producer is configured, and no model-generated Stage 33B candidate is automatically accepted. The separate curator is an internal typed boundary; no route or autonomous background workflow calls it.

## Stage 33B boundary and selected upgrade

Stage 33B already performs model-assisted, source-linked candidate extraction, bounded model-mediated cross-source link generation, and owner-scoped, cursor-paged relevance reads. This work did **not** duplicate its extraction pipeline, add keyword matching, introduce an entity merge, or add another search/indexing stack. The targeted integration added only an owner-authorized assertion lookup for provenance verification and a Notebook-specific evidence adapter. Stage 33B candidates remain candidates; source excerpts are not proof of semantic correctness, and model self-confidence remains uncalibrated.

The current Stage 33B job is still explicit service invocation, not a durable background ingestion pipeline. Historical comparison may repeat after a crash before its final transaction. There is no authenticated source producer, reliable queue/outbox, scheduled backfill, progress checkpoint, retry-safe long-running discovery job, general graph traversal, or automatic correction/deletion propagation. Those operational gaps must not be hidden by its pagination support.

The architecture reviewed earlier in `RELATIONSHIP_DISCOVERY.md` remains selective rather than plugin-stacking: Graphiti, Cognee, LightRAG, Microsoft GraphRAG and Neo4j GraphRAG were evaluated as design references, not imported as runtime dependencies. They combine overlapping ingestion, graph, embedding, search, or memory responsibilities; an external namespace or same-name resolver is not WaxPrep authorization or identity evidence. No benchmark from those projects establishes WaxPrep-specific latency, truth accuracy or owner isolation.

## Context7 and token budgeting decision

Context7 is a developer-documentation service exposed through CLI/MCP integrations: it retrieves current, version-specific library documentation and examples for coding agents. It is not a runtime memory, graph, search, tokenizer, or model-budget service. Its own overview describes the docs as source-derived and its GitHub project notes that library pages are community-contributed and are not guaranteed complete or secure. WaxPrep does not need a Context7 production dependency or MCP server for student CI. It can be useful to the engineering team during implementation, alongside direct official docs; any fetched content remains untrusted reference material and should be verified at its source. [Context7 overview](https://context7.com/docs/overview) · [Context7 server project](https://github.com/upstash/context7).

Stage 32 token/context budgeting remains deferred. The repository currently bounds CI by operation count, rounds, bytes, characters and time, but the generic text-generation request has no model ID, route-specific context capacity, tokenizer identity, input/output token reservation or usage report. The Gateway adapter is an optional OpenAI-compatible route and no real production model/Teacher caller is selected. A tokenizer for one vendor/model cannot safely stand in for an arbitrary gateway route. Implementing a numerical token limit now would either make an unverified estimate look authoritative or guess at a context window and output reserve. Before a real Teacher/CI call is enabled, Stage 32 should define a route-owned token-count/context-limit capability, an explicit output reserve and overflow/abstention policy, and report estimated versus provider-reported usage separately. Character/byte caps remain necessary resource safeguards but are not token budgets. This deferral is a known prerequisite for a later student-facing Teacher flow, not a claim that token limits are already enforced.

## Storage and traversal boundary

PostgreSQL is the current persistence adapter because WaxPrep already owns migrations, transactions, composite scope constraints and forced RLS. The interface queries a one-hop neighborhood from known Notebook entry anchors in a stable `(recorded_at, claim_id)` key order, with a capped page and continuation cursor. It does not accept arbitrary SQL, user-supplied graph paths, arbitrary predicates for expansion, or unbounded recursive walks. This is an initial workload fit, not evidence that PostgreSQL wins every graph workload.

Before considering a property-graph or RDF runtime, benchmark representative tenant sizes, degree distributions, high-degree nodes, cycles, both traversal directions, selected result counts, owner filters, concurrent changes, warm/cold cache, and p50/p95/p99 latency. A recursive SQL implementation would need traversal-time scope/type filters, explicit depth/fanout/work bounds and cycle tracking; an outer `LIMIT` alone is not a safe work cap. Cross-request pagination is not a stable snapshot guarantee. CI continuation reports remaining pages but does not pin a long transaction or assert exhaustive search.

## Lifecycle and privacy boundaries

Notebook entry deletion cascades to this Notebook-owned relationship layer only. Stage 36 does not implement Stage 28 lifecycle policy, retention schedules, source-record deletion, source-version synchronization, legal erasure, backup destruction, or cross-store delete orchestration. Rejected/retracted content handling and any retention of their evidence are not general erasure semantics. A production lifecycle authority must define how source corrections and deletions propagate before that flow is live.

`SecurityContext` expresses a trusted internal scope and is not authentication. Forced RLS plus explicit owner/tenant query predicates and composite FKs are defense in depth, not production role provisioning or proof that any source is authorized for live model processing.

## Evaluation plan and known limits

The unit and live-PostgreSQL tests exercise open vocabulary, explicit unknown/denial distinction, relationship-specific excerpt verification, candidate/curator separation, CI anchor grounding, bounded one-hop output, owner/tenant isolation, decision replay/version conflicts, migration integrity and Notebook-entry deletion cleanup. Hosted exact-head coverage, quality, migration, supply-chain and independent acceptance checks remain required for any PR carrying this stage.

A larger versioned, human-adjudicated WaxPrep dataset is still needed. Keep separate metrics for source attribution/excerpt entailment, relation precision and recall, unsupported-answer/abstention rate, temporal-update correctness, contradiction preservation, entity-ambiguity abstention and owner isolation (zero cross-owner reads/writes). LongMemEval and LoCoMo are useful behavioral benchmark templates, but neither proves graph-claim provenance, relationship correctness, entity-resolution safety or tenant isolation. A general memory-answer score must not hide a high-impact false relationship or any privacy breach.

## Research and design references

- [W3C PROV-DM](https://www.w3.org/TR/prov-dm/) and [PROV-O qualified terms](https://www.w3.org/TR/prov-o/#description-qualified-terms): provenance tracks entities, activities and agents; it does not itself certify truth or domain-valid time.
- [RDF 1.2 Concepts](https://www.w3.org/TR/rdf12-concepts/): reification/triple terms are useful concepts for statements about propositions, but the cited edition is draft work, not a production dependency or normative WaxPrep requirement. Keep claim semantics explicit in the relational model.
- [OWL 2 Primer](https://www.w3.org/TR/owl2-primer/): open-world reasoning distinguishes missing information from falsehood. [SHACL](https://www.w3.org/TR/shacl/) validates data shape, not factual truth.
- [PostgreSQL recursive queries and `CYCLE`](https://www.postgresql.org/docs/current/queries-with.html), [row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html), [transaction isolation](https://www.postgresql.org/docs/current/transaction-iso.html), [range types](https://www.postgresql.org/docs/current/rangetypes.html), and [constraints](https://www.postgresql.org/docs/current/ddl-constraints.html): provide mechanisms to evaluate, not a workload-independent performance guarantee.
- Giachelle et al., [nanopublication assertion/provenance/publication information pattern](https://pmc.ncbi.nlm.nih.gov/articles/PMC7959622/); it is a useful evidence-packaging precedent, not a dependency.
- [LongMemEval](https://arxiv.org/abs/2410.10813) and [LoCoMo](https://aclanthology.org/2024.acl-long.747/): useful long-term conversational-memory evaluation dimensions; supplement with WaxPrep-specific graph-quality and security tests.

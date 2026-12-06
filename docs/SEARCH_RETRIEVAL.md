# Search and Retrieval Infrastructure

**Status:** Active — Stage 37 implementation with bounded, owner-authorized federation across four existing PostgreSQL sources
**Owner:** Provider-neutral retrieval contracts, source registration/federation, and source-owned adapters
**Research checked:** 2026-12-06 against PostgreSQL 18 and candidate-engine primary documentation

## Purpose and boundary

Retrieval locates candidates; it does not decide task relevance, establish truth, own source records, or replace source repositories. Context Intelligence may request a bounded search through an explicitly composed read capability, inspect provenance and partial-result notes, then resolve discovered IDs through the original owner. Retrieval can also be reused outside CI without making CI the search engine.

Stage 37 now composes four independent source adapters over the authoritative PostgreSQL records:

- `conversation_history`: Stage 33 original conversation records.
- `relationship_discovery`: Stage 33B sourced relationship assertions, retained as unverified candidates.
- `student_notebook_revision`: immutable Stage 35 revisions for currently active Notebook entries, including prior revisions.
- `student_notebook_knowledge`: Stage 36 source-specific relationship claims, retaining their state/stance rather than turning them into truth.

No content is copied into a second search service. Each adapter repeats trusted tenant/principal predicates, uses an authorized transaction, and resolves original data through the source-owning repository. `SecurityContext` remains scope, not authentication.

```text
request + trusted scope
        │
        ▼
provider-neutral RetrievalRequest
        │
        ▼
RetrievalFederator ─── explicit composed source adapters
        │                 ├── conversations ── source owner
        │                 ├── 33B assertions ── source owner
        │                 ├── Notebook revisions ── source owner
        │                 └── Stage 36 claims ── source owner
        ▼
bounded candidates + provenance + partial notes + source-bound continuation
        │
        ▼
CI relevance judgment / any other internal caller
        │
        ▼
source-owner resolution of discovered IDs
```

## Provider-neutral contract and source registration

`waxprep.retrieval` contains bounded request, hit, page and source contracts. A request accepts an open-vocabulary query, a page size, inclusive recorded-time bounds, an optional list of source IDs, an explicit matching mode and an opaque continuation cursor. Unknown sources are rejected rather than silently ignored. The registered source count and cursor are bounded. The composition root explicitly wires source-owner adapters; adding another source implements the protocol and registers its adapter without changing source ownership or the federation algorithm.

The supported `RetrievalMode` values are:

- `lexical`: PostgreSQL `websearch_to_tsquery`, `ts_rank_cd`, and GIN full-text projection.
- `fuzzy_lexical`: PostgreSQL `pg_trgm` word similarity and GIN trigram projection, with a transaction-local fixed 0.3 word-similarity threshold.

The strategy is explicit; fuzzy lexical similarity is character/word-shape similarity, not semantic similarity. No synonyms, language model, developer-maintained vocabulary, or embeddings are applied. `RetrievalMatchStrategy.SEMANTIC` remains a vocabulary value for future interoperation, not a callable mode in Stage 37. Stage 38 owns embedding generation/vector retrieval and is not implemented here.

Every `RetrievalHit` carries source system, source ID, optional source locator, recorded time, match strategy, source-local score and, after federation, source rank and fusion score. It never contains original text. A score is not a probability and is not comparable across sources or modes. Every source page is bounded and avoids a fabricated global total.

## Federation, ranking and continuation

`RetrievalFederator` asks selected sources concurrently for bounded pages and merges by **Reciprocal Rank Fusion (RRF)** using the fixed constant 60. RRF uses each source's ordinal result position; it never compares PostgreSQL lexical ranks to trigram similarities or assumes scores share a scale. Ties resolve deterministically by source ID, source record ID and locator. Returned hits preserve their raw per-source score and source-local ordinal rank alongside the fusion score.

A federated cursor contains strict typed per-source continuation state, already-fetched but not yet returned hits, source ranks, and the fingerprint of the query/mode/time bounds/source selection. It is bound to a digest of trusted principal and tenant scope. The cursor is continuation state, never an authorization token; each source rechecks authorization for every request. CI accepts only an exact cursor returned in earlier evidence in the same investigation. Cursor size and registered source count are bounded.

If a source fails, returns an invalid page, returns a hit labelled as another source, or exceeds the requested bound, the coordinator does not present its result as empty-success. It returns an explicit partial-result note and continues healthy sources. Failure state is preserved through later cursor pages. Cancellation is propagated. The coordinator does not retry a source, claim exhaustive semantic recall, or provide a cross-source MVCC snapshot. Concurrent writes can alter later pages; a returned source cursor is only as stable as that source's continuation contract.

## PostgreSQL owner adapters and source resolution

Alembic revision `37a000000000` adds stored generated search projections to the four source datasets (five tables, because Stage 36 endpoint labels are stored in `knowledge_items`): a `simple`-configuration `tsvector` and searchable-text projection, with a GIN full-text index and a `pg_trgm` GIN index. Generated projections update from the owner's row in the same database transaction and do not require an outbox or duplicate corpus. The migration enables `pg_trgm` with `CREATE EXTENSION IF NOT EXISTS`; downgrade removes Stage 37 indexes/columns but deliberately leaves the potentially shared extension installed.

- **Conversation history:** lexical query matches original record bodies; fuzzy query compares the open query against indexed source text with `word_similarity`. Recorded time means Stage 33 database acceptance time, not external message event time.
- **Stage 33B:** searchable text includes subject, predicate, object, evidence excerpt and optional free-text temporal context. A result stays a model-generated candidate. `relationship.resolve_assertion` returns the owner’s candidate, source reference, uncalibrated confidence and temporal-context caveat.
- **Notebook:** the source searches all immutable revisions whose entry is currently active. It returns the revision UUID and `entry:<id>:revision:<n>` locator; `notebook.resolve_revision` resolves exactly that revision under Notebook owner scope and returns its recorded/observed/valid times. Archived/deleted entries are unavailable, consistent with the existing Notebook owner API.
- **Stage 36:** searchable text includes the open-vocabulary relation predicate and each independently owned endpoint's label/item kind (without merging endpoint identities). `notebook_knowledge.resolve_claim` returns the claim’s state, stance, relation-specific evidence and recorded/observed/valid times, without adjudicating truth.

All results are discoverable addresses, not permission. Resolution uses independently composed source-owner ports; an absent, archived or out-of-scope result returns no source evidence. Stage 33B extraction/linking and Stage 36 curation remain separate from retrieval; retrieval does not run discovery, follow a graph, mutate a claim, or canonicalize identities.

## Temporal and structured filtering semantics

The common request currently supports inclusive recorded-time lower and upper bounds. Each source maps that contract only to the timestamp it owns: conversation `recorded_at`, assertion `discovered_at`, Notebook revision `created_at`, and claim `recorded_at`. CI displays the source’s timestamp and source locator; it does not relabel it as event time or observation time. Notebook and Stage 36 owner records retain their additional observation/valid-time values for post-resolution interpretation, but the federation does not filter them yet. Stage 33B `temporal_context` remains unnormalized free text. Missing temporal values are never invented.

Explicit source selection is supported. General arbitrary source-specific metadata filters, event-time filters, valid-time queries, status predicates exposed to callers, custom sorts, aggregations, and facets are not yet part of the provider-neutral request. The Notebook adapter itself excludes currently inactive entries.

Exact retrieval remains the source-owner ID-based resolution operation, not a fuzzy keyword mode: Stage 33 conversation records, assertion IDs, Notebook revision IDs, and Stage 36 claim IDs are resolved by their owners only after a grounded reference is established. An identifier is an address, not an authorization credential.

## Current boundaries and remaining work

- Four adapters are registered now; future audio/document/image/text-extraction sources can implement the same protocol when a source owner, authorized resolver, timestamp semantics and persistence lifecycle are defined.
- No external search engine/index, text-copying worker, synchronization queue, reconciliation process, delete-propagation system or cross-system backup is introduced. This respects Stage 28’s still-incomplete retention/erasure policy and the roadmap’s lifecycle/synchronization gates.
- No benchmark corpus or human-judged relevance evaluation has been fabricated. Production-scale latency, recall/precision, ranking quality, index write overhead and language/code-switch behavior require representative reviewed data and measurement.
- Fuzzy lexical matching is enabled as a separate, opt-in mode; the 0.3 threshold is a fixed engineering default, not a WaxPrep relevance judgment. Short queries, transliteration, code-switching and Pidgin variants need empirical evaluation.
- Full-text uses PostgreSQL’s `simple` tokenization to avoid assuming one natural language; it does not stem words. Query parsing, fuzzy threshold and results should be measured for Nigerian English, Pidgin, abbreviations and spelling variation before production claims.
- PostgreSQL 18/19 hosted upgrade, `alembic check`, downgrade and live source tests are required for repository acceptance. They do not prove production migration duration/locking at real data volume; review rollout and index-build cost before production.
- Retrieval is read-only and internal. No authenticated ingress, public API, Teacher/Judge consumer, production student population, or live student-data model flow is wired.

## Research decisions

Primary documentation and repositories were compared on 2026-12-06. PostgreSQL native full-text plus `pg_trgm` is used because it can index authoritative source records under the existing database/RLS boundary without an additional copied data store. It is a reasoned initial engine choice, not a measured claim that it outperforms specialist products for every workload.

| Candidate | Capability researched | Decision |
|---|---|---|
| PostgreSQL native text search | `tsvector`/`tsquery`, `websearch_to_tsquery`, GIN, ranking and generated projections | Selected for lexical retrieval in source tables. |
| PostgreSQL `pg_trgm` | GIN trigram matching, similarity and word-similarity | Selected for opt-in fuzzy lexical retrieval; does not imply semantic equivalence. |
| ParadeDB / `pg_search` | PostgreSQL BM25-style search | Evaluated, not selected; extension/version compatibility and AGPL-3.0 community license need review. |
| OpenSearch | BM25, filters, hybrid search/RRF, aliases and point-in-time search | Evaluated, not adopted; would require durable sync, deletion/lifecycle, auth translation and operations. |
| Meilisearch | Full text, typo tolerance and service indexing | Evaluated, not adopted; extra service, copied corpus/lifecycle and component-license scope need review. |
| Typesense | Multi-field query, filters, typo tolerance, sorting and paging | Evaluated, not adopted pending a measured second-service workload. |
| Tantivy | Rust full-text library, BM25, phrase search, tokenizers and incremental indexing | Evaluated, not selected; a library, not a complete managed WaxPrep search service. |

An MCP server is an interface, not source ownership, indexing lifecycle or authorization. It is not introduced. Stage 38 may add an independent semantic/vector source later, but it is explicitly excluded here.

## Verification

Unit and composition tests cover contract validation, cursor/query/mode binding, source federation, rank fusion, tie behavior, source selection, partial source failure, cursor scoping, owner-resolution grounding and evidence semantics. Hosted PostgreSQL tests exercise migration and live owner/tenant-scoped database operations on PostgreSQL 18 and 19. These tests establish implementation correctness under tested conditions, not relevance quality or production-scale capacity.

## Primary references

- PostgreSQL 18 [Full Text Search](https://www.postgresql.org/docs/18/textsearch.html), [functions/operators](https://www.postgresql.org/docs/18/functions-textsearch.html), [tables/indexes](https://www.postgresql.org/docs/18/textsearch-tables.html), and [preferred text-search indexes](https://www.postgresql.org/docs/18/textsearch-indexes.html).
- PostgreSQL 18 [`pg_trgm`](https://www.postgresql.org/docs/18/pgtrgm.html) for `word_similarity`, the word-similarity operators and GIN support.
- PostgreSQL 18 [Row Security Policies](https://www.postgresql.org/docs/18/ddl-rowsecurity.html).
- [OpenSearch hybrid-search docs](https://docs.opensearch.org/latest/vector-search/ai-search/hybrid-search/index/) and [license](https://github.com/opensearch-project/OpenSearch/blob/main/LICENSE.txt).
- [ParadeDB](https://github.com/paradedb/paradedb), [Meilisearch overview](https://www.meilisearch.com/docs/getting_started/overview) and [license tree](https://github.com/meilisearch/meilisearch/blob/main/LICENSE), [Typesense 30.0 search API](https://typesense.org/docs/30.0/api/search.html), and [Tantivy](https://github.com/quickwit-oss/tantivy).

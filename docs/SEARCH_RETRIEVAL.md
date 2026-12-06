# Search and Retrieval Infrastructure

**Status:** Active — initial lexical retrieval capability implemented; additional source types and strategies remain deferred  
**Owner:** Provider-neutral search contracts, bounded query semantics and source-adapter integration  
**Research checked:** 2026-12-06 against PostgreSQL 18 and candidate-engine primary documentation

## Purpose and boundary

Retrieval locates **candidates** in source-owned information. It does not decide whether a result is relevant to a task, prove that a claim is true, own original records, or replace a source repository. Context Intelligence (CI) may request a bounded search through an explicitly composed read capability, then resolve a discovered source ID through the source owner's existing authorization and resolution port.

The first implementation adds a provider-neutral request/result contract in `waxprep.retrieval` and one PostgreSQL source adapter in `waxprep.database.retrieval`. The adapter searches Stage 33 conversation text **in place**. It does not copy student text into an external service, create a second source of truth, or make CI depend on SQLAlchemy. Composition explicitly selects the adapter and exposes it to CI as a read-only capability. There is still no authenticated student ingress, production source producer, public search endpoint, Teacher caller, or production student-data flow.

```text
trusted request scope ──▶ CI read capability ──▶ retrieval source contract
                                                    │
                                                    ▼
                         PostgreSQL adapter ── owner-scoped source table/index
                                                    │
                                                    ▼
                        ranked source references ──▶ source-owner resolution
```

## Implemented initial slice

### Request and result contract

`RetrievalRequest` carries non-empty free-text query input, a bounded page size, optional inclusive `recorded_after`/`recorded_before` filters, and a source-owned opaque continuation cursor. Query length is capped at 2,000 characters; pages are capped at 100. Naive datetimes, reversed time ranges, empty query strings, and invalid page bounds are rejected. The request fingerprint binds a continuation to the exact query and recorded-time filters; page size may change between pages.

`RetrievalHit` preserves source system, source ID, optional locator, recorded timestamp, match strategy and a finite non-negative source-local rank score. It deliberately does not contain original text. Scores are not probabilities, truth values, or comparable across different sources/backends. `RetrievalPage` reports only a bounded page and an optional continuation, never an unverified total count.

The cursor is a continuation position, **not an authorization credential**. It contains source-local rank/time/record-ID position and a query fingerprint. Every page opens a fresh `authorized_transaction` and reapplies trusted principal/tenant predicates; existing forced RLS remains in force. CI additionally requires the exact cursor to have appeared in earlier evidence in the same investigation. Direct source callers still must supply trusted scope; possession of a cursor never grants access.

### PostgreSQL conversation source

Migration `37a000000000` adds a stored generated `tsvector` projection of the original `conversation_records.content` using PostgreSQL's `simple` text-search configuration and a GIN index over that projection. The source row remains authoritative; the projection is maintained by PostgreSQL from its source column and is not a separately synchronized document store. The migration adds no extension, runtime dependency, external service, or new copied text table.

The adapter uses `websearch_to_tsquery` for ordinary search-style query syntax, GIN-backed lexical matching, `ts_rank_cd` with normalization 32, and deterministic keyset order `(source-local rank DESC, recorded_at DESC, record_id DESC)`. The cursor carries that ordering tuple and rejects malformed or query-mismatched values. Recorded-time filters are inclusive and refer only to the database `recorded_at` field; this source has no provider event time or normalized validity time. The adapter searches across the caller's authorized conversations, not across another owner's rows.

The `simple` configuration is open-vocabulary in the sense that no WaxPrep-maintained list of student words, subjects, phrases, or actions is required. It is lexical, not semantic: it does not infer synonyms, stemming, Pidgin equivalence, code-switching, spelling correction, or meaning. PostgreSQL's returned rank is a retrieval heuristic, not evidence truth. Original record text is obtained only through the existing source-owned `get_record_by_id`/`conversation.resolve_record` path.

### CI integration

Composition exposes `retrieval.search` as a read-only capability when the same PostgreSQL and planner dependencies required by the existing CI service are composed. Its argument schema permits only query, page size, recorded-time bounds and an earlier-evidence cursor; the planner cannot submit SQL, change identity scope, select a database, or ask for arbitrary columns. Search evidence preserves the source ID, locator, recorded time, strategy and score while explicitly labeling the item as a search candidate. The source resolver remains the way to obtain original text.

This capability is internally composed only; no student-facing route or production runtime caller exists. Search result pages are bounded and are not a stable multi-request MVCC snapshot. A page with a cursor is explicitly incomplete. Exhausting a source cursor means that adapter found no more rows for that query at the time of its final page; it is not a relevance/semantic recall guarantee.

## Why this first backend

Research was checked against the current repository and official primary sources on 2026-12-06. The database is already the selected PostgreSQL 18/19 persistence foundation, and source records already have forced RLS, owner/tenant columns, composite scope constraints, a central Alembic stream, and a source-owned resolution contract. PostgreSQL native text search therefore meets the first concrete use case without the synchronization, duplicate-data lifecycle, authorization translation, availability, reindexing, and operations burden of a second search service.

| Candidate | Relevant capability from its primary documentation | Current WaxPrep decision |
|---|---|---|
| PostgreSQL native text search | `tsvector`/`tsquery`, `websearch_to_tsquery`, GIN indexes, ranking, and generated search-vector columns; `pg_trgm` can support typo-oriented similarity | **Selected for the initial conversation slice.** It uses the existing DB and RLS boundary. This slice uses lexical full text only; it does not enable `pg_trgm`. |
| ParadeDB / `pg_search` | PostgreSQL extension with BM25-oriented full text and filters in the existing database | Evaluated, not selected. Current community repository licensing is AGPL-3.0; extension/version support and PostgreSQL 18/19 compatibility have not been proven against WaxPrep's hosted matrix. |
| OpenSearch | Standalone search engine with lexical/vector hybrid retrieval and score- or RRF-based fusion | Evaluated, not selected. Would introduce copied/indexed source content and synchronization, deletion, authorization, backup, rebuild, and additional operations requirements not currently established. |
| Meilisearch | Self-hostable full-text/typo-tolerant and semantic search service; current project docs describe indexing and storing documents and embeddings | Evaluated, not selected. Requires an external index lifecycle and source authorization bridge; current license tree distinguishes MIT, OpenLDAP and BUSL-1.1 components, so exact feature/license scope needs review before adoption. |
| Typesense | Search API offers multi-field queries, filters, sorting, typo tolerance, ranking and paged responses | Evaluated, not selected. Useful engine candidate if a concrete external-index workload and lifecycle contract justify a second service. |
| Tantivy | Rust full-text search library with BM25, phrase queries, configurable tokenizers and incremental indexing | Evaluated, not selected. It is a library rather than a complete service; WaxPrep would own the persistence, process, update, access-control and operations layers around it. |

An MCP server is a tool interface, not a source-of-truth store, search index lifecycle, or authorization mechanism. No production MCP dependency is introduced. Stage 38 may later contribute an independent semantic retrieval source; it is not part of this implementation.

## Explicitly deferred

- Retrieval adapters for Stage 33B assertions, Notebook entries/revisions, Stage 36 claims, object metadata, documents, audio, images, and future source owners. The existing owner-specific read operations and semantics remain unchanged.
- Federated multi-source execution, cross-source rank fusion/RRF, and global score comparability. The contract preserves source-local scores; a real multi-source workload and pagination/ranking semantics must precede a coordinator.
- Fuzzy lexical retrieval, `pg_trgm`, word dictionaries generated from corpus contents, semantic/vector retrieval, embeddings, and external search engines.
- General arbitrary metadata filters, source-provided event time, observation/valid time search, historical revisions beyond data actually stored, facets, aggregations, and exhaustive-recall claims.
- Durable external indexing workers, outbox/change capture, checkpoints, reconciliation, reindex jobs, retention/deletion propagation, and lifecycle policy. No external index is written by this slice.
- Production authentication, student ingress, real student source population, public search API, a Teacher/Judge consumer, search telemetry dashboards, and a production performance/recall benchmark.

The generated-column/index migration has not been exercised on a production-sized database. Before deployment to a populated production table, assess its table rewrite/index-build duration and locking/rollout strategy against measured data volume. Hosted PostgreSQL 18/19 migration tests remain the acceptance authority for repository compatibility, not a production migration performance proof.

## Verification design

Unit tests cover strict request/result validation, query fingerprinting, cursor encoding/decoding and mismatch rejection, generated search SQL shape, rank/time/ID continuation, bounded result mapping, CI evidence conversion, earlier-evidence cursor grounding, and rejection of malformed planner arguments. Hosted PostgreSQL integration adds positive full-text lookup, multiple pages, inclusive recorded-time bounds, cross-owner/cross-tenant isolation with identical query text, and source-owner resolution under the restricted runtime role. Migration checks exercise upgrade, `alembic check`, and downgrade on PostgreSQL 18 and 19.

Retrieval-quality acceptance is not equivalent to a query returning rows. Before expanding beyond this source/strategy, build human-reviewed query/relevance judgments and measure recall, precision, ranking quality, language/code-switching behavior, latency, index size/write overhead and owner isolation at representative historical scale. Do not claim that the first slice is exhaustive or production-ready.

## Primary research references

- PostgreSQL 18 [Full Text Search](https://www.postgresql.org/docs/18/textsearch.html), [text-search functions and operators](https://www.postgresql.org/docs/18/functions-textsearch.html), [tables and indexes](https://www.postgresql.org/docs/18/textsearch-tables.html), and [preferred text-search index types](https://www.postgresql.org/docs/18/textsearch-indexes.html): source for `websearch_to_tsquery`, generated vectors, GIN, and the requirement to use a stable named configuration in an expression/indexed projection.
- PostgreSQL 18 [`pg_trgm`](https://www.postgresql.org/docs/18/pgtrgm.html): typo-oriented trigram functions/index support; researched but not adopted in this slice.
- PostgreSQL 18 [Row Security Policies](https://www.postgresql.org/docs/18/ddl-rowsecurity.html): RLS behavior and the distinction between table-owner/superuser bypass and runtime-policy testing; source scope is also repeated explicitly in SQL.
- [OpenSearch hybrid search documentation](https://docs.opensearch.org/latest/vector-search/ai-search/hybrid-search/index/) and [Apache-2.0 project license](https://github.com/opensearch-project/OpenSearch/blob/main/LICENSE.txt): hybrid retrieval options and licensing reference; not a WaxPrep workload benchmark.
- [ParadeDB repository and license](https://github.com/paradedb/paradedb): current `pg_search` scope and community AGPL-3.0 license.
- [Meilisearch overview](https://www.meilisearch.com/docs/getting_started/overview) and [license tree](https://github.com/meilisearch/meilisearch/blob/main/LICENSE): service/index ownership and current component-license distinctions.
- [Typesense 30.0 Search API](https://typesense.org/docs/30.0/api/search.html): query, filter, typo tolerance, ranking and pagination mechanisms; no WaxPrep workload performance claim is derived from vendor descriptions.
- [Tantivy project](https://github.com/quickwit-oss/tantivy): library scope and implementation features, not a complete WaxPrep search service.

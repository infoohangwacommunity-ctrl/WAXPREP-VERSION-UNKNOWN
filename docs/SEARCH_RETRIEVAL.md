# Search and Retrieval Infrastructure

**Status:** Active — Stage 37 lexical federation and Stage 38 Notebook-only semantic extension over four owner-authorized PostgreSQL sources
**Owner:** Provider-neutral retrieval contracts, source registration/federation, and source-owned adapters
**Research checked:** 2026-12-07 against PostgreSQL 18/19, pgvector, and candidate-engine primary documentation

## Purpose and boundary

Retrieval locates candidates; it does not decide task relevance, establish truth, own source records, or replace source repositories. Context Intelligence may request a bounded search through an explicitly composed read capability, inspect provenance and partial-result notes, then resolve discovered IDs through the original owner. Retrieval can also be reused outside CI without making CI the search engine.

Stage 37 now composes four independent source adapters over the authoritative PostgreSQL records:

- `conversation_history`: Stage 33 original conversation records.
- `relationship_discovery`: Stage 33B sourced relationship assertions, retained as unverified candidates.
- `student_notebook_revision`: immutable Stage 35 revisions for currently active Notebook entries, including prior revisions.
- `student_notebook_knowledge`: Stage 36 source-specific relationship claims, retaining their state/stance rather than turning them into truth.

No content is copied into a second search service. The PostgreSQL search adapters use trusted tenant/principal predicates and authorized transactions when fetched. Search returns references; original data must be resolved separately through its source-owning repository. Federated continuation can return buffered references without refetching or reauthorizing their sources, as described below. `SecurityContext` remains scope, not authentication.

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
- `exact`: PostgreSQL `phraseto_tsquery` phrase matching over the source full-text projection; exact source-ID lookup remains owner resolution after grounded discovery.
- `prefix`: safely tokenized, open-vocabulary PostgreSQL prefix terms (`to_tsquery` with bound lexemes and `:*` per token), combined with AND; query metacharacters never reach the tsquery parser.
- `fuzzy_lexical`: PostgreSQL `pg_trgm` word similarity and GIN trigram projection, with a transaction-local fixed 0.3 word-similarity threshold.

`RetrievalSortOrder` supports relevance (default source-balanced RRF-style rank interleaving), oldest-first and newest-first. Source adapters use keyset continuation over the selected timestamp/score plus stable source UUID; the federator applies the deterministic cross-source ordering while preserving source rank/fusion data. Sort order is part of cursor validation. Concurrent changes remain outside a shared snapshot.

PostgreSQL full-text vectors use source-field weights: Stage 33B subject/predicate/object rank above evidence, which ranks above free-text temporal context; Notebook title ranks above body content; knowledge endpoint labels rank above item kind. The standard PostgreSQL rank-weight array is used. The `simple` configuration is language-agnostic but does not stem words or provide locale-specific linguistic normalization.

`evaluate_dataset` calculates macro precision@k, recall@k, MRR and graded nDCG@k over externally judged queries, retaining sorted per-query results. It requires exact matching query-ID sets and does not invent benchmark judgments.

Requests accept at most 20 source-qualified structured filters. Fields are allowlisted per adapter, values are SQL-bound, and operators are equality, bounded `in`, timestamp lower/upper comparison and open/closed interval `valid_at`. A filter for another source is ignored by this source adapter; an unsupported field in this adapter's own namespace fails closed. All filters are query-fingerprint/cursor-bound.

| Source namespace | Allowlisted filter fields |
|---|---|
| `conversation_history` | `speaker`, `conversation_id`, `recorded_at` |
| `relationship_discovery` | `source_system`, `source_id`; common recorded time is `discovered_at` |
| `student_notebook_revision` | `kind`, `observed_at`, `valid_at`; common recorded time is `created_at` |
| `student_notebook_knowledge` | `state`, `stance`, `observed_at`, `valid_from`, `valid_until`, `valid_at` |

Temporal filter values must be timezone-aware ISO timestamps. `valid_at` uses inclusive endpoints and respects open-ended intervals. No source event time or absent timestamp is invented. Notebook status is already enforced internally by the active-entry source predicate.

Fuzzy lexical similarity is character/word-shape similarity, not semantic similarity. No synonyms, keyword rules or developer-maintained vocabulary are applied. Stage 37's `RetrievalFederator` remains the common source federation. Stage 38 adds semantic/hybrid selection around that federation only when an embedding provider is explicitly configured; the coordinator remains composed even when that provider is disabled, so unsupported semantic/hybrid requests degrade to Stage 37 lexical results with an explicit note and lexical strategy. Its PostgreSQL/pgvector adapter searches active, owner-scoped Notebook revisions exactly and returns source references. Semantic candidates are currently **Notebook-only**; the other three Stage 37 source families remain lexical, and a request selecting only non-Notebook sources safely degrades to lexical results with a note rather than implying that those sources have vector indexes. For hybrid mode, those sources contribute lexical candidates while Notebook revisions may contribute both lexical and semantic candidates. See [`STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md`](STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md) for provider profiles, lifecycle and gates. Fuzzy lexical mode is still not semantic understanding.

The coordinator can emit privacy-safe observations (mode, selected-source count, hit count, latency and partial flag) without raw query, source IDs, or user/tenant identifiers. Production composition sends these to bounded OpenTelemetry counters/histograms. Offline evaluation accepts caller-supplied qrels, computes duplicate-safe per-query measures and macro precision@k, recall@k, MRR and graded nDCG@k; no benchmark judgments or production quality scores are bundled.

Every `RetrievalHit` carries source system, source ID, optional source locator, recorded time, match strategy, source-local score and, after federation, source rank and fusion score. It never contains original text. A score is not a probability and is not comparable across sources or modes. Every source page is bounded and avoids a fabricated global total.

## Federation, ranking and continuation

`RetrievalFederator` asks selected sources concurrently for bounded pages and applies a source-balanced **RRF-style rank interleave** using the fixed constant 60. A hit at local rank r receives `1 / (60 + r)`; the global relevance order is descending fusion score, then source-system name, source record ID and locator for deterministic ties. Thus rank-1 candidates from separate sources tie regardless of their raw scores, rank-2 candidates follow them, and so on. For this adapter set, source record IDs are owner-local and are not assumed to identify the same cross-source document, so scores are not summed across sources and duplicate-looking content is neither collapsed nor treated as independent corroboration. The intended policy is predictable, equal source opportunity—not a calibrated universal relevance score or conventional multi-list RRF aggregation over shared document IDs. Returned hits preserve raw source-local score and rank alongside the fusion score. Relevance judgments should be used to evaluate whether this source-balanced order serves WaxPrep queries; a future measured policy may change it without changing source ownership or retrieval contracts.

A federated cursor contains strict typed per-source continuation state, already-fetched but not yet returned hits, source ranks, and the fingerprint of the query/mode/time bounds/source selection. It is bound to a digest of trusted principal and tenant scope. The cursor is continuation state, never an authorization token. Sources recheck authorization when fetched, but a later page can emit buffered references without querying those sources again. Cursor scope binding is unkeyed and does not authenticate its contents. Resolve candidates through their source owner, and do not treat resolution as preventing disclosure of earlier buffered metadata; a reviewed integrity and per-page authorization design is required before use across an untrusted boundary. CI accepts only an exact cursor returned in earlier evidence in the same investigation. Cursor size and registered source count are bounded.

If a source fails, returns an invalid page, returns a hit labelled as another source, or exceeds the requested bound, the coordinator does not present its result as empty-success. It returns an explicit partial-result note and continues healthy sources. Failure state is preserved through later cursor pages. Cancellation is propagated. The coordinator does not retry a source, claim exhaustive semantic recall, or provide a cross-source MVCC snapshot. Concurrent writes can alter later pages; a returned source cursor is only as stable as that source's continuation contract.

## PostgreSQL owner adapters and source resolution

Alembic revision `37a000000000` adds stored generated search projections to the four source datasets (five tables, because Stage 36 endpoint labels are stored in `knowledge_items`): a `simple`-configuration `tsvector` and searchable-text projection, with a GIN full-text index and a `pg_trgm` GIN index. Generated projections update from the owner's row in the same database transaction and do not require an outbox or duplicate corpus. The migration enables `pg_trgm` with `CREATE EXTENSION IF NOT EXISTS`; downgrade removes Stage 37 indexes/columns but deliberately leaves the potentially shared extension installed.

- **Conversation history:** lexical query matches original record bodies; fuzzy query compares the open query against indexed source text with `word_similarity`. The repository insert uses PostgreSQL’s `now()` default for recorded time: the start of its transaction, not message event, insert, or commit time.
- **Stage 33B:** searchable text includes subject, predicate, object, evidence excerpt and optional free-text temporal context. A result stays a model-generated candidate. `relationship.resolve_assertion` returns the owner’s candidate, source reference, uncalibrated confidence and temporal-context caveat.
- **Notebook:** the source searches all immutable revisions whose entry is currently active. Its weighted full-text projection gives the title more weight than body content. It returns the revision UUID and `entry:<id>:revision:<n>` locator; `notebook.resolve_revision` resolves exactly that revision under Notebook owner scope and returns its recorded/observed/valid times. When fetched, this source filters archived/deleted entries; a federated cursor may still return buffered references, which require separate owner resolution.
- **Stage 36:** searchable text includes the open-vocabulary relation predicate and each independently owned endpoint's label/item kind (without merging endpoint identities). `notebook_knowledge.resolve_claim` returns the claim’s state, stance, relation-specific evidence and recorded/observed/valid times, without adjudicating truth.

All results are discoverable addresses, not permission. Resolution uses independently composed source-owner ports; an absent, archived or out-of-scope result returns no source evidence. Stage 33B extraction/linking and Stage 36 curation remain separate from retrieval; retrieval does not run discovery, follow a graph, mutate a claim, or canonicalize identities.

## Temporal and structured filtering semantics

The common request supports inclusive recorded-time lower/upper bounds and the source-qualified timestamp/interval filters described above. Conversation `recorded_at` on the repository insert uses PostgreSQL transaction-start time, not event, insertion, acceptance, or commit order. A recorded-time filter can therefore omit a later-committing record whose transaction started before its lower bound. Assertion `discovered_at`, Notebook revision `created_at`, and claim `recorded_at` preserve each owner’s semantics. Notebook and Stage 36 observation/valid-time filters apply only where those values are actually stored. Stage 33B `temporal_context` remains unnormalized free text. Missing times are never inferred. Explicit source selection and allowlisted structured filters are supported; global custom sorts, aggregations and facets are not.

Exact phrase retrieval uses `phraseto_tsquery`; exact source-ID resolution is an owner operation after a grounded reference is established. An identifier is an address, not an authorization credential.

## Index lifecycle, consistency and operational recovery

The PostgreSQL generated columns are derived projections on the authoritative source rows, not a second corpus. Source insert/update computes the projection in the same transaction; source deletion removes it with the owning row. There is no asynchronous indexer, outbox lag or cross-system reconciliation queue. PostgreSQL maintains the GIN structures as part of its normal transactional index maintenance.

Schema and weight/tokenization changes are versioned in Alembic. A changed generated expression requires a migration that drops/recreates or replaces the generated column and its indexes; adding a stored generated column backfills existing rows. The current migration creates GIN indexes transactionally, which can block writes/hold locks on large tables; measure production data volume, lock behavior and disk headroom before rollout. Do not run index maintenance through an open application transaction.

Operational checks should include PostgreSQL catalog validity (`pg_index.indisvalid`), index/table size, query latency/error/partial-result telemetry, and an owner-scoped projection-vs-source consistency sample using each generated-column expression. An invalid index can be rebuilt with the database's supported `REINDEX INDEX CONCURRENTLY` procedure outside a transaction; record and monitor that maintenance. A projection-expression change uses a migration and full backfill/reindex, not an ad-hoc edit. Validate rebuilt indexes with `EXPLAIN (ANALYZE, BUFFERS)` on representative non-sensitive fixtures and compare results before/after. Retrieval latency does not measure relevance quality.

Freshness is transactionally current relative to the committed source row; search pages across multiple transactions do not share a global MVCC snapshot. Retention, erasure decisions and owner-record deletions remain in the data-lifecycle/source-owner policies. Because no external copy is present, Stage 37 adds no separate deletion propagation or retention schedule.

## Current boundaries and remaining work

- Four lexical source adapters are registered now. Stage 38's separate semantic adapter is currently Notebook-only; future audio/document/image/text-extraction sources can implement the appropriate retrieval/indexing contracts when a source owner, authorized resolver, timestamp semantics and persistence lifecycle are defined.
- No external search engine/index, text-copying worker, synchronization queue, external-copy reconciliation, delete-propagation system or cross-system backup is introduced. Source-local generated columns are transactionally consistent; Stage 28 lifecycle policy still governs retention and erasure decisions.
- Offline metrics (precision@k, recall@k, MRR, graded nDCG@k) and privacy-safe production telemetry are implemented. No benchmark corpus or relevance judgments are fabricated; quality measurements still require owner-reviewed representative data. Production-scale latency and index write overhead require representative load tests.
- Fuzzy lexical matching is enabled as a separate, opt-in mode; the 0.3 threshold is a fixed engineering default, not a WaxPrep relevance judgment. Short queries, transliteration, code-switching and Pidgin variants still need human-reviewed evaluation.
- Full-text uses PostgreSQL’s `simple` tokenization to avoid assuming one natural language; it does not stem words. Prefix/fuzzy parameters and results should be measured for Nigerian English, Pidgin, abbreviations, code-switching and spelling variation before production claims.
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

An MCP server is an interface, not source ownership, indexing lifecycle or authorization. It is not introduced. Stage 38 is implemented as an optional, owner-scoped Notebook semantic leg around this Stage 37 federation; it does not replace the federation, copy source text, or semantically index the other source families.

## Verification

Unit and composition tests cover contract validation, cursor/query/mode binding, source federation, rank fusion, tie behavior, source selection, partial source failure, cursor scoping, owner-resolution grounding and evidence semantics. Hosted PostgreSQL tests exercise migration and live owner/tenant-scoped database operations on PostgreSQL 18 and 19. These tests establish implementation correctness under tested conditions, not relevance quality or production-scale capacity.

## Primary references

- PostgreSQL 18 [Full Text Search](https://www.postgresql.org/docs/18/textsearch.html), [functions/operators](https://www.postgresql.org/docs/18/functions-textsearch.html), [tables/indexes](https://www.postgresql.org/docs/18/textsearch-tables.html), and [preferred text-search indexes](https://www.postgresql.org/docs/18/textsearch-indexes.html).
- PostgreSQL 18 [`pg_trgm`](https://www.postgresql.org/docs/18/pgtrgm.html) for `word_similarity`, the word-similarity operators and GIN support.
- PostgreSQL 18 [Row Security Policies](https://www.postgresql.org/docs/18/ddl-rowsecurity.html).
- [OpenSearch hybrid-search docs](https://docs.opensearch.org/latest/vector-search/ai-search/hybrid-search/index/) and [license](https://github.com/opensearch-project/OpenSearch/blob/main/LICENSE.txt).
- [ParadeDB](https://github.com/paradedb/paradedb), [Meilisearch overview](https://www.meilisearch.com/docs/getting_started/overview) and [license tree](https://github.com/meilisearch/meilisearch/blob/main/LICENSE), [Typesense 30.0 search API](https://typesense.org/docs/30.0/api/search.html), and [Tantivy](https://github.com/quickwit-oss/tantivy).

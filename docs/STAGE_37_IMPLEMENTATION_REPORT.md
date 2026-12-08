# Stage 37 Implementation Report

**Status:** Review — non-authoritative historical Stage 37 implementation and hosted acceptance record  
**Implementation scope:** PostgreSQL lexical/exact/prefix/fuzzy federation, filters/history/evaluation/observability across four source owners; no Stage 38 embeddings  
**Base main commit:** `758d6ce04da28cf3eff5c40571252ce1659f450c`  
**Pull request:** #68  
**Previously accepted implementation head:** `a4ea85e1878fad99323e66e634d5a4f67109a7fd` (conversation-only slice)  
**Accepted full-brief implementation head:** `12d753d7a269a43fcd876b86c81d770c7fc4bcc0`  
**Accepted ranking clarification head:** `2a79a1cae611e7a6227341586d606301b0407c7e`  
**Previously verified report head:** `76e92cd44129fe82e9d5ac8e0c483df173bc1f01`  
**Report date:** 2026-12-06

For the current retrieval contract, see [`SEARCH_RETRIEVAL.md`](SEARCH_RETRIEVAL.md). This report records the Stage 37 scope and evidence at its cited heads; later Stage 38 added Notebook-revision embeddings as described in [`STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md`](STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md). Historical checks are not evidence of current-head acceptance.

## Delivered scope

Stage 37 now adds a provider-neutral retrieval contract and a registered multi-source federation coordinator for original Stage 33 conversation records, Stage 33B sourced assertions, active Stage 35 Notebook revisions and Stage 36 knowledge claims. Each PostgreSQL adapter searches its source-owned table in place; the source text and derived index are not copied to another service. Exact IDs are resolved only through each source owner's grounded capability.

The request supports open-vocabulary lexical, exact-phrase, prefix and opt-in fuzzy-lexical modes; relevance, oldest-first and newest-first order; bounded source-qualified metadata filters; inclusive recorded-time bounds plus supported observed-time and valid-interval filters; optional source selection; bounded pages; and strict query/mode/filter/sort/scope-bound cursors. The coordinator concurrently requests each selected source page and applies source-balanced RRF-style interleaving (`1 / (60 + source_rank)`); for separate source-owned records, rank-1 hits tie then deterministic source/ID order breaks ties. It does not compare raw local scores, deduplicate cross-source records, or claim calibrated universal relevance. Per-source continuation state and unreturned buffered candidates are carried in a bounded federated cursor. Source errors produce partial-result notes and do not become successful empty results. Each source page repeats trusted principal/tenant predicates and uses the existing authorized transaction/RLS boundary. Search output is a candidate, not semantic confirmation or factual truth.

## Design decisions and boundaries

- PostgreSQL native full-text provides lexical, exact phrase, and safe prefix retrieval; `pg_trgm` word-similarity provides opt-in fuzzy lexical mode. Generated projections/indexes remain beside each authoritative source, avoiding a duplicate corpus lifecycle. The provider-neutral source protocol and coordinator remain application seams.
- Four existing source owners are explicitly adapted. Document/media and future sources remain future adapters; no content owner is rewritten or silently copied.
- No third-party Python runtime dependency, new database, external search service, MCP server, embedding model, vector store, graph system, or external-index worker was added. PostgreSQL's existing `pg_trgm` extension is enabled by the migration for the explicit fuzzy lexical mode.
- Search scores are source-local lexical ranking heuristics; they are not probabilities, cross-source comparable numbers, truth judgments or recall guarantees. Relevance-mode fusion is intentionally source-balanced rank interleaving: reciprocal local ranks, deterministic source/ID tie-breaks, no cross-source deduplication or raw-score comparison. This is a defined initial policy, not measured optimal ranking. Pages are not a stable multi-request snapshot.
- Added allowlisted structured filters by source-owned metadata, exact-phrase mode, inclusive valid-time point filtering, and ISO timestamp bounds for supported observation times. Filters are bound into federated cursors and unsupported fields in the selected source namespace fail closed.
- Added privacy-safe federated retrieval counters/histograms to existing OpenTelemetry Metrics and connected the production composition callback. Labels include only retrieval mode and partial/complete status; query, evidence, principal, tenant, source IDs are excluded.
- Added true source-field ranking weights to generated full-text vectors: Stage 33B subject/predicate/object before evidence before free-text time context; Notebook title before content; Stage 36 endpoint labels before item kinds.
- Added safe prefix token matching with bound PostgreSQL tsquery terms and deterministic oldest/newest ordering with timestamp-plus-ID keyset continuation.
- Added offline `precision@k`, `recall@k`, MRR and graded `nDCG@k` implementation over caller-supplied qrels; no benchmark dataset or quality claims are bundled.
- The capability is internally composed only. There remains no authenticated student ingress, production source producer, public search API, Teacher/Judge consumer, real student-data flow, or production deployment.

## Review clarifications

The PR review asked whether the coordinator implements conventional multi-list Reciprocal Rank Fusion or intentionally balances independent sources. This implementation uses a clearly bounded source-balanced reciprocal-rank interleave: each candidate receives `1 / (60 + local_rank)`; rank-1 candidates from separate owners tie, followed by rank 2, etc. Deterministic source-system/record-ID/locator tie-breaks make the order stable. It does not compare raw source scores, assume IDs refer to the same document, deduplicate apparent cross-source overlap or imply independent corroboration. The strategy is an initial explicit policy, not a claim that it is optimally relevant. A dedicated test demonstrates equal rank ties and verifies raw score cannot reorder hits. This can be evaluated and revised with independently judged qrels later.

The reviewer also noticed stale acceptance wording. The report and PR description now distinguish the implementation head and its hosted results from later report-only/documentation follow-ups, with each exact head checked before its status is marked passed.

## Research completed

On 2026-12-06, PostgreSQL 18 primary documentation for full-text functions, GIN indexes, generated search vectors, `pg_trgm` word similarity and RLS was checked. Primary documentation/repositories for OpenSearch, ParadeDB, Meilisearch, Typesense and Tantivy were compared against WaxPrep's source ownership, scope, lifecycle and CI architecture. PostgreSQL full text plus pg_trgm were selected as owner-local lexical/fuzzy mechanisms; external search products remain evaluated candidates, not adopted technologies. Decision details and links are maintained in [`SEARCH_RETRIEVAL.md`](SEARCH_RETRIEVAL.md).

## Verification record

- Ruff lint/format, strict mypy (`src/`, `migrations/`), Import Linter (12 contracts) and documentation integrity (92 indexed Markdown documents): **passed** locally.
- Focused retrieval, prefix/filter/sort/evaluation, federation, source-resolution, Notebook-owner guard, context, composition and observability suite: **236 passed** before review clarification; the additional ranking-policy/tie test also passes, with **124 focused retrieval tests** at 100% adapter/contract/federation/evaluation branch coverage.
- Retrieval contracts, PostgreSQL adapters, federator and offline evaluation: **100% line and branch coverage** (focused test suite).
- Alembic offline SQL generation through `37a000000000`: **passed**, including generated weighted `tsvector` projections and full-text/trigram indexes across four source datasets (five tables including Stage 36 endpoint labels).
- Broad local suite: **2,372 passed, 7 skipped, 2 deselected, 9 xfailed**. Git-dependent regression modules were excluded because Git is not installed; two subprocess networking tests were deselected because this sandbox cannot communicate with child processes.
- On implementation head `12d753d7a269a43fcd876b86c81d770c7fc4bcc0`, hosted PostgreSQL 18/19 migrations and source integration passed (**6 passed**), including Alembic metadata check; blocking static analysis passed; full-suite coverage passed (**2,571 passed, 1 skipped, 9 xfailed; 100% line and branch**); independent CI acceptance passed on runs `47674149585` and `47674145579`. Dependency Review also passed.
- The report-only follow-up head `76e92cd44129fe82e9d5ac8e0c483df173bc1f01` passed all 39 hosted checks. The ranking clarification head `2a79a1cae611e7a6227341586d606301b0407c7e` also passed **all 39 checks**: PostgreSQL 18/19 integration (**6 passed**), blocking static analysis, independent acceptance on both runs, Dependency Review, and full-suite coverage (**2,572 passed, 1 skipped, 9 xfailed; 100% line and branch**).
- This final report-only follow-up is documentation-only and records the accepted code/ranking heads above. Its own exact-head checks must pass before merge. PR #68 remains open until then.

The earlier conversation-only and initial federation implementations are superseded. The full-brief code and review clarification passed the required hosted gates. The user has authorized merge after final report-head checks pass.

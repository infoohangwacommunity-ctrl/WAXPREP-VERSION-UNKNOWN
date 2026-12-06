# Stage 37 Implementation Report

**Status:** Active — full Stage 37 implementation completed; awaiting hosted checks for this final expanded head  
**Implementation scope:** PostgreSQL lexical/exact/prefix/fuzzy federation, filters/history/evaluation/observability across four source owners; no Stage 38 embeddings  
**Base main commit:** `758d6ce04da28cf3eff5c40571252ce1659f450c`  
**Pull request:** #68  
**Previously accepted implementation head:** `a4ea85e1878fad99323e66e634d5a4f67109a7fd` (conversation-only slice)  
**Previously accepted federation head:** `21c0e0b38fff30ed60036e65b53308f0afad190f` (earlier scope, before final exact/prefix/filter/sort/field-weight changes)  
**Report date:** 2026-12-06

## Delivered scope

Stage 37 now adds a provider-neutral retrieval contract and a registered multi-source federation coordinator for original Stage 33 conversation records, Stage 33B sourced assertions, active Stage 35 Notebook revisions and Stage 36 knowledge claims. Each PostgreSQL adapter searches its source-owned table in place; the source text and derived index are not copied to another service. Exact IDs are resolved only through each source owner's grounded capability.

The request supports open-vocabulary lexical, exact-phrase, prefix and opt-in fuzzy-lexical modes; relevance, oldest-first and newest-first order; bounded source-qualified metadata filters; inclusive recorded-time bounds plus supported observed-time and valid-interval filters; optional source selection; bounded pages; and strict query/mode/filter/sort/scope-bound cursors. The coordinator concurrently requests each selected source page and merges by Reciprocal Rank Fusion over ordinal source ranks; raw source-local scores are never compared. Per-source continuation state and unreturned buffered candidates are carried in a bounded federated cursor. Source errors produce partial-result notes and do not become successful empty results. Each source page repeats trusted principal/tenant predicates and uses the existing authorized transaction/RLS boundary. Search output is a candidate, not semantic confirmation or factual truth.

## Design decisions and boundaries

- PostgreSQL native full-text provides lexical, exact phrase, and safe prefix retrieval; `pg_trgm` word-similarity provides opt-in fuzzy lexical mode. Generated projections/indexes remain beside each authoritative source, avoiding a duplicate corpus lifecycle. The provider-neutral source protocol and coordinator remain application seams.
- Four existing source owners are explicitly adapted. Document/media and future sources remain future adapters; no content owner is rewritten or silently copied.
- No third-party Python runtime dependency, new database, external search service, MCP server, embedding model, vector store, graph system, or external-index worker was added. PostgreSQL's existing `pg_trgm` extension is enabled by the migration for the explicit fuzzy lexical mode.
- Search scores are source-local lexical ranking heuristics; they are not probabilities, cross-source comparable numbers, truth judgments or recall guarantees. Pages are not a stable multi-request snapshot.
- Added allowlisted structured filters by source-owned metadata, exact-phrase mode, inclusive valid-time point filtering, and ISO timestamp bounds for supported observation times. Filters are bound into federated cursors and unsupported fields in the selected source namespace fail closed.
- Added privacy-safe federated retrieval counters/histograms to existing OpenTelemetry Metrics and connected the production composition callback. Labels include only retrieval mode and partial/complete status; query, evidence, principal, tenant, source IDs are excluded.
- Added true source-field ranking weights to generated full-text vectors: Stage 33B subject/predicate/object before evidence before free-text time context; Notebook title before content; Stage 36 endpoint labels before item kinds.
- Added safe prefix token matching with bound PostgreSQL tsquery terms and deterministic oldest/newest ordering with timestamp-plus-ID keyset continuation.
- Added offline `precision@k`, `recall@k`, MRR and graded `nDCG@k` implementation over caller-supplied qrels; no benchmark dataset or quality claims are bundled.
- The capability is internally composed only. There remains no authenticated student ingress, production source producer, public search API, Teacher/Judge consumer, real student-data flow, or production deployment.

## Research completed

On 2026-12-06, PostgreSQL 18 primary documentation for full-text functions, GIN indexes, generated search vectors, `pg_trgm` word similarity and RLS was checked. Primary documentation/repositories for OpenSearch, ParadeDB, Meilisearch, Typesense and Tantivy were compared against WaxPrep's source ownership, scope, lifecycle and CI architecture. PostgreSQL full text plus pg_trgm were selected as owner-local lexical/fuzzy mechanisms; external search products remain evaluated candidates, not adopted technologies. Decision details and links are maintained in [`SEARCH_RETRIEVAL.md`](SEARCH_RETRIEVAL.md).

## Verification record

- Ruff lint and format, strict mypy (`src/`, `migrations/`), Import Linter (12 contracts), and documentation integrity: **passed** on the expanded local tree.
- Focused retrieval, prefix/filter/sort/evaluation, federation, source-resolution, Notebook-owner guard, context, composition and observability suite: **236 passed**.
- Provider-neutral retrieval contract, federator, and PostgreSQL retrieval adapters: **100% line and branch coverage** (focused suite).
- Alembic offline SQL generation through `37a000000000`: **passed** after adding field-weighted projections; generated SQL adds `pg_trgm` and full-text/trigram indexes for four source datasets (five tables including Stage 36 endpoint labels).
- Final expanded-head hosted PostgreSQL 18/19 migrations/source tests, `alembic check` including weighted expressions, blocking static analysis, full-repository coverage and independent CI acceptance: **pending**.
- The first hosted PostgreSQL 18/19 run found `alembic check` schema drift on Stage 36 claim search-text column type (`TEXT` in migration versus `VARCHAR(500)` in metadata). The migration now matches the mapped type, and the hosted PostgreSQL 18/19 job passed on head `76d5d46a34481fb28fd7ae963220db8bb10f4397`.
- The first full hosted suite on head `76d5d46a34481fb28fd7ae963220db8bb10f4397` reported 2,529 passed, 1 skipped, 9 xfailed, but coverage was 99.93% because source-resolution guard branches were not exercised. Tests were added for invalid owner resolver inputs and optional temporal context.
- Broader local suite: **1,270 passed, 7 skipped, 9 xfailed before stopping** because the sandbox lacks the `git` executable required by an existing regression test. The pre-existing Taskiq worker and subprocess HTTP integration tests also cannot communicate with child processes here; no full local `make check` is claimed.
- The earlier federated implementation head `21c0e0b38fff30ed60036e65b53308f0afad190f` passed blocking static analysis, PostgreSQL 18/19 integration (6 passed), independent acceptance, and full coverage (2,531 passed, 1 skipped, 9 xfailed; 100% line and branch). These results do not validate the subsequently added exact/prefix modes, structured filters, historical ordering, evaluation runner or weighted projections.
- Final expanded local broad suite: **2,372 passed, 7 skipped, 2 deselected, 9 xfailed**; the 2 deselected tests require unavailable child-process networking, and Git-dependent test files were excluded because Git is not installed in the sandbox. Focused retrieval contract/database/federation/evaluation modules have **100% line and branch coverage**.
- Final expanded-head hosted PostgreSQL 18/19 migrations, blocking static analysis, full-suite coverage and independent acceptance: **pending**.

The earlier conversation-only and initial federation implementations are superseded. The final expanded Stage 37 code has not yet passed hosted checks on its exact head. PR #68 remains open and unmerged; do not claim acceptance until exact-head PostgreSQL 18/19, full-coverage, blocking quality and independent CI checks pass.

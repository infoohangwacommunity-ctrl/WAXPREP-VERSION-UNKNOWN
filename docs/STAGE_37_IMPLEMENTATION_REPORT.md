# Stage 37 Implementation Report

**Status:** Active — expanded source federation under implementation on the existing PR; hosted checks pending  
**Implementation scope:** PostgreSQL lexical/fuzzy-lexical federation across four source owners; no Stage 38 embeddings  
**Base main commit:** `758d6ce04da28cf3eff5c40571252ce1659f450c`  
**Pull request:** #68  
**Previously accepted implementation head:** `a4ea85e1878fad99323e66e634d5a4f67109a7fd` (conversation-only slice)  
**Expanded PR-head checks:** pending exact-head hosted results  
**Report date:** 2026-12-06

## Delivered scope

Stage 37 now adds a provider-neutral retrieval contract and a registered multi-source federation coordinator for original Stage 33 conversation records, Stage 33B sourced assertions, active Stage 35 Notebook revisions and Stage 36 knowledge claims. Each PostgreSQL adapter searches its source-owned table in place; the source text and derived index are not copied to another service. Exact IDs are resolved only through each source owner's grounded capability.

The request supports open-vocabulary lexical or explicit fuzzy-lexical mode, inclusive recorded-time filters, optional source selection, bounded pages and strict query/mode/scope-bound cursors. The coordinator concurrently requests each selected source page and merges by Reciprocal Rank Fusion over ordinal source ranks; raw source-local scores are never compared. Per-source continuation state and unreturned buffered candidates are carried in a bounded federated cursor. Source errors produce partial-result notes and do not become successful empty results. Each source page repeats trusted principal/tenant predicates and uses the existing authorized transaction/RLS boundary. Search output is a candidate, not semantic confirmation or factual truth.

## Design decisions and boundaries

- PostgreSQL native full-text and `pg_trgm` word-similarity provide lexical and fuzzy lexical modes in the existing database. Generated projections/indexes remain beside each authoritative source, avoiding a duplicate corpus lifecycle. The provider-neutral source protocol and coordinator remain application seams.
- Four existing source owners are explicitly adapted. Document/media and future sources remain future adapters; no content owner is rewritten or silently copied.
- No third-party Python runtime dependency, new database, external search service, MCP server, embedding model, vector store, graph system, or external-index worker was added. PostgreSQL's existing `pg_trgm` extension is enabled by the migration for the explicit fuzzy lexical mode.
- Search scores are source-local lexical ranking heuristics; they are not probabilities, cross-source comparable numbers, truth judgments or recall guarantees. Pages are not a stable multi-request snapshot.
- The capability is internally composed only. There remains no authenticated student ingress, production source producer, public search API, Teacher/Judge consumer, real student-data flow, or production deployment.

## Research completed

On 2026-12-06, PostgreSQL 18 primary documentation for full-text functions, GIN indexes, generated search vectors, `pg_trgm` word similarity and RLS was checked. Primary documentation/repositories for OpenSearch, ParadeDB, Meilisearch, Typesense and Tantivy were compared against WaxPrep's source ownership, scope, lifecycle and CI architecture. PostgreSQL full text plus pg_trgm were selected as owner-local lexical/fuzzy mechanisms; external search products remain evaluated candidates, not adopted technologies. Decision details and links are maintained in [`SEARCH_RETRIEVAL.md`](SEARCH_RETRIEVAL.md).

## Verification record

- Ruff lint and format, strict mypy (`src/`, `migrations/`), Import Linter (12 contracts), and documentation integrity: **passed** on the expanded local tree.
- Focused retrieval, federation, source-resolution, Notebook-owner guard, context and composition tests: **151 passed**.
- Provider-neutral retrieval contract, federator, and PostgreSQL retrieval adapters: **100% line and branch coverage** (focused suite).
- Alembic offline SQL generation through `37a000000000`: **passed**; generated SQL adds `pg_trgm` and full-text/trigram indexes for four source datasets (five tables including Stage 36 endpoint labels).
- The first hosted PostgreSQL 18/19 run found `alembic check` schema drift on Stage 36 claim search-text column type (`TEXT` in migration versus `VARCHAR(500)` in metadata). The migration now matches the mapped type, and the hosted PostgreSQL 18/19 job passed on head `76d5d46a34481fb28fd7ae963220db8bb10f4397`.
- The full hosted suite on that head reported 2,529 passed, 1 skipped, 9 xfailed, but coverage was 99.93% because three fail-closed argument-validation branches and one optional temporal-context branch in the new source-resolution capabilities were not exercised. Tests were added for those branches. New exact-head full-suite coverage/independent acceptance is pending.
- Broader local suite: **1,270 passed, 7 skipped, 9 xfailed before stopping** because the sandbox lacks the `git` executable required by an existing regression test. The pre-existing Taskiq worker and subprocess HTTP integration tests also cannot communicate with child processes here; no full local `make check` is claimed.
- Expanded-head PostgreSQL 18/19 live integrations, full-repository 100% coverage, blocking static analysis and independent CI acceptance: **pending hosted checks**.

The preceding conversation-only implementation passed hosted quality, PostgreSQL 18/19, 100% coverage and independent acceptance on PR head `a4ea85e1878fad99323e66e634d5a4f67109a7fd`. That evidence does **not** apply to the expanded source-federation changes described above. PR #68 remains unmerged; do not call the expanded Stage 37 work accepted until required checks pass on its exact head.

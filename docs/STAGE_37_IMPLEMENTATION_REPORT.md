# Stage 37 Initial Implementation Report

**Status:** Historical — initial implementation record; current contract is [`SEARCH_RETRIEVAL.md`](SEARCH_RETRIEVAL.md)  
**Implementation scope:** Source-owned PostgreSQL lexical retrieval for conversation history  
**Base main commit:** `758d6ce04da28cf3eff5c40571252ce1659f450c`  
**Report date:** 2026-12-06

## Delivered scope

This Stage 37 implementation adds a provider-neutral retrieval request/result/source contract, a PostgreSQL full-text source adapter over existing Stage 33 conversation records, and one bounded read-only CI capability that returns candidate source references. A generated `tsvector` column and GIN index are added by Alembic revision `37a000000000`; source text is not copied to a second service or table. CI results must be resolved through the existing owner-controlled conversation-history path to load original text.

The adapter supports open-vocabulary lexical search, inclusive filters on database `recorded_at`, source-local ranking, deterministic keyset continuation and strict query-bound cursor validation. Every page repeats the trusted principal/tenant predicates in the database query and uses the existing authorized transaction/RLS boundary. Search output is explicitly a candidate, not semantic confirmation or factual truth.

## Design decisions and boundaries

- PostgreSQL native text search is the initial backend because it is already the project's database foundation, keeps the derived index beside authoritative source records, and avoids a new content synchronization/deletion/authorization subsystem. The provider-neutral contract remains the application seam.
- The initial adapter covers only conversation history. Stage 33B, Notebook, Stage 36, documents, media, and future source owners are not rewritten or silently indexed.
- No third-party runtime dependency, database, external search service, MCP server, embedding model, vector store, graph system, `pg_trgm`, or new lifecycle/outbox worker was added.
- Search scores are source-local lexical ranking heuristics; they are not probabilities, cross-source comparable numbers, truth judgments or recall guarantees. Pages are not a stable multi-request snapshot.
- The capability is internally composed only. There remains no authenticated student ingress, production source producer, public search API, Teacher/Judge consumer, real student-data flow, or production deployment.

## Research completed

On 2026-12-06, PostgreSQL 18 primary documentation for full-text functions, GIN indexes, generated search vectors, `pg_trgm` and RLS was checked. Primary documentation/repositories for OpenSearch, ParadeDB, Meilisearch, Typesense and Tantivy were compared against the current WaxPrep persistence, tenant-scope, lifecycle and CI architecture. PostgreSQL native search was selected only for this initial, source-owned lexical use case. External search products remain evaluated candidates, not adopted technologies. Decision details and links are maintained in [`SEARCH_RETRIEVAL.md`](SEARCH_RETRIEVAL.md).

## Verification record

- Ruff lint: **passed** across `src/`, `tests/` and `migrations/`.
- Ruff formatting check: **passed** across `src/`, `tests/` and `migrations/`.
- Documentation integrity: **passed** (92 indexed Markdown docs; internal links/index/status roles verified).
- Import Linter: **passed**, 12 contracts kept, 0 broken.
- Strict mypy: **passed** for `src/` and `migrations/`.
- Focused retrieval/composition/context/migration-graph tests: **92 passed**.
- New provider-neutral retrieval contract and PostgreSQL adapter: **100% line and branch coverage** (focused unit suite).
- Alembic offline SQL generation through revision `37a000000000`: **passed**.
- Full local test suite: **not accepted**. In this sandbox, the existing independent-worker Taskiq integration timed out without executing its marker job, and the existing subprocess HTTP startup test could not connect to its child server. A later full run stopped at the startup test; the earlier attempt also hit the turn timeout. These tests do not exercise the new retrieval slice, but hosted CI remains required to establish the complete result.
- Full `make check`: **not completed locally**; hosted exact-commit quality and independent acceptance are pending.
- PostgreSQL 18/19 migration upgrade/check/downgrade and live RLS-backed retrieval integration: **pending hosted CI**.
- Exact-final-commit independent CI acceptance: **pending**.
- PR number/head and final merge state: **to be recorded after publication and hosted checks**.

Do not treat this report or focused green tests as Stage 37 completion or acceptance. The hosted acceptance decision on the exact final PR head is authoritative. Any implementation limitation or failed/pending gate must be reported plainly and updated here before calling the work accepted.

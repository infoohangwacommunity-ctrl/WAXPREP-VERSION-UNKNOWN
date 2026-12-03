# Stage 23 Implementation Report — Data Access Layer

**Status:** Historical — current boundaries are owned by [`DATA_ACCESS.md`](DATA_ACCESS.md) and [`ARCHITECTURE_BOUNDARIES.md`](ARCHITECTURE_BOUNDARIES.md).  
**Date:** 2026-12-03  
**Baseline:** `7bf9fa1a6713d3d790abfc438c6f30bae6ed9ae6` (Stage 22 merged to `main`)

## Research and design decision

The construction roadmap defines Stage 23 narrowly: “Separate database operations from application intelligence and business logic.” The repository had a PostgreSQL/SQLAlchemy lifecycle and empty schema from Stages 21–22, but no product models or data repositories. It did already have a useful consumer-owned persistence port: `waxprep.scheduling.store.ScheduleStore`, implemented by the volatile `InMemoryScheduleStore`.

Research reviewed Martin Fowler's Repository and Data Mapper descriptions, SQLAlchemy 2.0's async ORM guidance, Microsoft's persistence-layer architecture discussion, and the current WaxPrep engineering/architecture rules. Conclusions:

- Persistence contracts should be small and shaped around an actual consumer/domain operation, not a table, SQL query, provider or generic CRUD API. The existing `ScheduleStore` already demonstrates this.
- SQLAlchemy ORM already supplies object-relational mapping; create a separate mapper only when an authorized use case reveals a real difference between storage and application shapes.
- Keep application/domain imports pointed at consumer-owned contracts; provider-specific SQL, models, session handling and row mapping stay at the infrastructure edge, selected by the existing composition root.
- One SQLAlchemy `AsyncSession` is mutable task-local transaction state and must not be shared concurrently across asyncio tasks. The engine/session factory remains an application-process resource owned by the existing lifecycle.
- No current approved product data model or consumer needs student/conversation/notebook CRUD. Therefore Stage 23 must not manufacture domain entities, tables or fake repository interfaces to make the stage look larger. Transaction policy belongs to Stage 24.

## Changes implemented

- Added authoritative `docs/DATA_ACCESS.md` with responsibilities, dependency direction, port ownership, mapping guidance, async session rules, process/lifecycle boundaries, testing expectations and explicit future-stage deferrals.
- Tightened `DatabaseRuntime` to a lifecycle-only Protocol (`active`, `start`, `stop`). It no longer advertises a raw engine or session-factory accessor through the type carried by `ApplicationDependencies`; the concrete PostgreSQL adapter still owns its resources. This prevents normal application code from treating the lifecycle capability as a query API.
- Added Import Linter contract 13, preventing `waxprep.context`, `waxprep.services`, `waxprep.messaging` and `waxprep.scheduling` from importing `waxprep.database`, SQLAlchemy or asyncpg. This is a machine-enforced prohibition for those listed packages, not a claim about all possible packages.
- Added a regression assertion that the application-facing `DatabaseRuntime` protocol exposes lifecycle only.
- Updated architecture/database authorities, documentation index, tests reference, README status, dependency description and import-contract count.

## Verification performed

- Focused unit/composition/architecture tests: **48 passed**.
- Import Linter: **12 contracts kept, 0 broken**.
- Ruff: all checks passed; 219 Python files already formatted.
- Mypy: **113 source files**, no issues.
- Local full CI `make check`/full coverage and live database tests require GitHub's repository tooling and PostgreSQL service matrix; `make check` could not run because `make` is absent. The broader local unit+architecture selection had 301 passes and one unrelated mutation-pilot test failed because `git` is absent. This workspace snapshot has no `.git` metadata. Exact-head hosted CI remains authoritative.
- Initial exact-head CI run `47140828861` passed the blocking quality gate, full 100% coverage, all test categories, PostgreSQL 18/19, and both exploration lanes, but independent acceptance rejected exploration evidence because the branch's first push had an all-zero GitHub `before` SHA. Its advisory Pyright job recorded 527 repository-wide diagnostics; no blocking lane failed.
- Follow-up exact-head CI run `47141681217` passed, including CI audit, changed-code and repository-wide exploration, full coverage, PostgreSQL 18/19, blocking quality gate, all test categories, independent acceptance, Pyright and dependency review. It verified commit `ab0c7f8e2588d98a1cea8b7f8cb4d2ea2e19f7ce`. PR #45 merged at `2537ddda6d8d8f8cce00698a23cd6be5f3289b03`.
- The follow-up review identified a runtime-object leak risk: although `DatabaseRuntime` was lifecycle-only as a Protocol, the concrete `PostgresDatabase` instance was still the object stored in `ApplicationDependencies`. PR #46 proposes wrapping the selected object in a lifecycle façade and demonstrates a test-only adapter handoff. Its exact-head CI is the acceptance evidence for this follow-up; it does not establish a production repository or live product query. Contract 13 protects the current explicitly listed application/domain packages, and future packages must extend the rule as their actual boundaries are established.

## Scope exclusions

No product tables, ORM entities, repository operations, student/account identity, conversation history, notebook, context retrieval, durable schedule store, object storage, transaction/unit-of-work framework, isolation level, retry policy, privacy/access control, lifecycle retention, backup/restore or production provisioning are added. In particular, `ScheduleStore` remains in its scheduling-owned contract and the current in-memory implementation remains volatile. Stage 24 owns data-integrity and transaction guarantees; Stages 25–28 own identity, security/privacy, object storage and lifecycle/backup policy.

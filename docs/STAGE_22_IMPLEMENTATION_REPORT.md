# Stage 22 Implementation Report — Schema and Migration Management

**Status:** Historical — records the Stage 22 implementation; current migration authority is [`DATABASE_MIGRATIONS.md`](DATABASE_MIGRATIONS.md).  
**Date:** 2026-12-03  
**Baseline:** `5f69c708b53291b47568482d5e1e4a583344f978` (Stage 21 plus live PostgreSQL 18/19 verification)

## Scope implemented

Stage 22 of the construction roadmap asks for schema ownership, migrations, versioning and rollback procedures. This change adds an explicit Alembic migration toolchain over Stage 21's PostgreSQL/SQLAlchemy/asyncpg foundation.

- Alembic 1.20.1 is selected after official documentation and PyPI metadata review. Its MIT licence is approved by the repository policy; SQLAlchemy 2.x is a declared dependency. The database extra also declares SQLAlchemy's `asyncio` support so `greenlet` is installed for actual engine operation.
- One root-managed migration environment and one source-controlled revision graph own schema DDL. A unit regression test requires exactly one head; unreconciled branches fail CI.
- `src/waxprep/database/schema.py` establishes the `waxprep` application namespace, an empty shared SQLAlchemy `MetaData`, and deterministic naming conventions. No product model, table or record is defined.
- The first revision creates only the empty `waxprep` schema. Its downgrade is `DROP SCHEMA` without `CASCADE`; PostgreSQL refuses to remove it while objects remain, preventing an accidental destructive cascade.
- Alembic keeps its `alembic_version` table in PostgreSQL's existing `public` schema so it can record the base revision before the `waxprep` schema exists. This is migration metadata, not application data.
- `migrations/env.py` reads the existing secret-typed, validated `Settings` and requires database enablement plus a URL. It never writes the URL to Alembic configuration. Online runs use async SQLAlchemy/asyncpg with `NullPool`, configured TLS/connect timeout and reliable engine disposal. Reflection is scoped to the `waxprep` schema so public or unrelated schemas are not included in autogenerate.
- Online migration execution acquires a PostgreSQL session advisory lock on the same connection used by Alembic, serializing cooperating concurrent invocations. The lock is released on success and error; connection close releases the session lock if unlock itself fails.
- Application/web/worker/scheduler startup does not import or invoke Alembic. Migration operations are explicit operator/deployment commands; no server provisioning or application data access layer was added.
- Blocking PostgreSQL CI now installs the migration extra and tests real PostgreSQL 18 and 19 service containers for simultaneous upgrades, version/schema state, Alembic `check`, downgrade, and the prior connection/session test.

## Research basis

Alembic was selected because it is the migration system designed for SQLAlchemy and supports a revision graph, one authoritative version table, upgrade/downgrade, offline SQL and PostgreSQL transactional DDL where supported. Official Alembic documentation explicitly treats autogenerate output as a *candidate* requiring manual review and documents limitations (including renames and some constraint changes). The initial history is hand-authored because metadata contains no product models. PostgreSQL's official documentation informed schema namespace/filtering, advisory locking, and the exception for non-transactional operations such as `CREATE INDEX CONCURRENTLY`.

The full evidence and operating procedure are maintained in [`DATABASE_MIGRATIONS.md`](DATABASE_MIGRATIONS.md), which is the current authority. The historical Stage 21 database decision links to that document.

## Verification performed locally

- Ruff lint and formatting passed across `src/`, `tests/` and `migrations/` (**219 Python files**).
- Mypy passed for `src/` and `migrations/` (**113 files**).
- Focused migration-lock, revision-graph and live-database test selection: **6 passed, 4 skipped**. The skipped cases require PostgreSQL service URL variables; this sandbox does not provide PostgreSQL container services. Hosted CI must exercise them against the real 18/19 services.
- Alembic revision graph inspection reports exactly one head, `22a000000000`.
- Alembic offline SQL generation emitted only `public.alembic_version`, `CREATE SCHEMA waxprep`, and the base revision record; no product tables.
- Workflow audit passed; dependency trust gate passed with zero vulnerabilities, blocking findings and review findings; Import Linter passed (11 kept, 0 broken).
- Documentation integrity passed for 65 Markdown files; workflow audit passed; dependency trust gate passed with zero vulnerabilities, blocking findings and review findings; Import Linter passed (11 kept, 0 broken).

The full local repository coverage/inventory suite was not run: this execution environment does not include the `git` executable and does not provide PostgreSQL services. Therefore local full inventory/coverage evidence and live migration behavior are not claimed.

Hosted CI initially caught three defects in successive attempts: a job-wide DB-enabled flag conflicted with WaxPrep's global settings import; the independent asyncpg lock-holder needed the standard PostgreSQL DSN rather than SQLAlchemy's dialect URL; and the migration test disposed async engines on a different event loop than the one that opened them, leaving sockets that pytest reports as unraisable. These were corrected respectively by keeping enablement scoped to child migration commands, normalizing the lock-holder DSN only, and creating/using/disposing each test engine within one loop.

After those fixes, GitHub Actions run [47137019903](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/actions/runs/47137019903) passed all **19 jobs** at exact head `77148807573aef64616f3023e741d60cb5411835`, including the PostgreSQL 18/19 migration service job, the 100% coverage gate, and independent CI acceptance. This proves only the bounded CI-image migration checks described here, not production readiness or later product migrations. A final exact-head run remains required if this report changes.

## Explicit exclusions and operational limits

No student, conversation, message, notebook, context, evaluation, tenant or schedule tables; ORM entities; repositories; data integrity contracts; identity ownership; privacy controls; production roles/grants; backup/restore; or PostgreSQL server provisioning are included. Scheduling remains volatile/in-memory. A downgrade does not recover deleted data. Migrations that use autocommit or irreversible data transformations require an explicit reviewed recovery plan; Alembic transactional DDL is not universal. The schema advisory lock only coordinates invocations that use the same lock; manual DDL and foreign migration tools are outside its protection.

The live PostgreSQL 18/19 job proves compatibility of this initial migration path with those CI service images. It does not certify a production host, certificate chain, operational backup, schema drift adoption, or later product migrations.

## Documentation impact

Updated the README, tests reference, architecture boundaries, database architecture authority, documentation index, and added `DATABASE_MIGRATIONS.md` plus this report. Dependency declarations and lockfile, lint/typecheck scope, and the required PostgreSQL CI job were updated alongside code.

# Stage 21 Implementation Report — Database Foundation

**Status:** Historical — records the initial Stage 21 merge; not the current architecture authority. Follow-up PR #43 added live-driver CI verification. Its first run exposed the missing SQLAlchemy asyncio dependency; after adding the extra, the exact-head run passed against PostgreSQL 18 and 19.  
**Date:** 2026-12-03  
**Authority for current design:** [`DATABASE_ARCHITECTURE.md`](DATABASE_ARCHITECTURE.md)

## Scope delivered

Stage 21 selects PostgreSQL for WaxPrep's primary relational source of truth and adds an optional connection lifecycle. The PostgreSQL 19.0 release and current 18.7 minor were verified against the PostgreSQL versioning policy. PostgreSQL 19 is the preferred target; PostgreSQL 18 stays in the compatibility support set until hosted integration tests establish a single required major. SQLAlchemy 2.x and asyncpg provide the async connection stack. After initial exact-head CI correctly rejected Psycopg 3's LGPL-3.0-only license under the repository policy, the adapter was changed to Apache-2.0 asyncpg 0.32.0. Its CPython 3.14 Linux x86_64/aarch64 wheels and license were verified. No native Android/Termux wheel claim is made.

Implemented code:

- `waxprep.database.DatabaseRuntime`: narrow lifecycle and session-factory protocol.
- `PostgresDatabase`: lazily constructs an SQLAlchemy async engine/session maker, uses a bounded pool and `pool_pre_ping`, probes `SELECT 1` before activation, safely disposes on startup failure/cancellation, and disposes at shutdown.
- `WAXPREP_DATABASE_*` validated settings. The feature defaults disabled, the URL is a `SecretStr`, accepted PostgreSQL URL forms are normalized to `postgresql+asyncpg://`, pool bounds and startup connect timeout are validated, and `verify-full` TLS verification is the default. Disabling TLS is an explicit local-development choice.
- Optional `database` installation extra with bounded SQLAlchemy 2.x and asyncpg requirements; lockfile updated. Base app and default dev/test behavior do not install or connect to PostgreSQL.
- `CompositionRoot` selects the runtime through the existing composition root and supports a typed `database_factory` seam. `ApplicationLifecycle` starts and releases the connection resource; explicitly enabled database startup fails closed on connection/configuration errors.
- `ApplicationDependencies.database` carries the optional database capability. No application component reads the URL or creates an engine.
- Database configuration, architecture decision, pool-sizing, security, JSONB, PostgreSQL 18/19 compatibility, Python 3.14 and Termux packaging limits are documented in `DATABASE_ARCHITECTURE.md` and `CONFIGURATION_REFERENCE.md`.

## Explicitly not delivered

At the initial Stage 21 merge, no schema, ORM entity, Alembic setup, migration, product repository, student identity, tenant model, durable PostgreSQL `ScheduleStore`, database server/container, backup, restore, replication, high-availability service, or live PostgreSQL CI service was added. The separate follow-up verification change provisions ephemeral PostgreSQL 18 and 19 CI services only. Its initial hosted run failed before issuing a query because SQLAlchemy's `greenlet` asyncio dependency was missing. The database extra now uses `sqlalchemy[asyncio]`, and the lock includes greenlet. The corrected exact-head GitHub run passed both live service checks. The change still adds no application schema or durable store. These capabilities remain deferred to later data-foundation stages. Until a PostgreSQL-backed `ScheduleStore` is implemented and concurrency-tested against PostgreSQL, scheduling remains volatile/in-memory and must not be described as durable.

## Verification performed

- Ruff lint and formatting checks passed for all `src/waxprep`, `tests` and the documentation checker files (**212 Python files**).
- Mypy passed for `src/` and `scripts/check_documentation.py` (**110 source files**).
- Documentation checker passed (**63 docs Markdown files**, local links/index/status metadata).
- CI workflow audit passed. Import Linter passed (**11 kept, 0 broken**). Repository inventory passed (**336 tracked files, 0 unclassified** in a local verification snapshot).
- Database connection module suite reached **100% statement and branch coverage** with the fake engine; the suite checks URL secrecy/normalization, bounds, TLS options, startup probe, rollback/cancellation cleanup, missing extra, and composition wiring.
- Latest focused Stage 21/configuration/composition suite after the asyncpg driver switch and full-suite coverage fixes: **140 passed**. The next exact-head coverage run is still required to verify the previously uncovered branches within the complete suite. Earlier full category executions passed unit (**265**), lifecycle+architecture (**153**), regression (**411**), and configuration (**118**) before later additions to the Stage 21 tests; those counts are separate runs, not additive.

The full suite did not finish locally within the sandbox's per-command budget. Two unrelated integration tests that require a child process to communicate over localhost (the Uvicorn socket test and the ZeroMQ worker test) did not complete in this sandbox: the service processes logged successful startup/listening, but the parent-side socket connections were refused. They are not reported as local passes. At initial merge, no live PostgreSQL server connection was exercised. The follow-up CI verification change adds blocking real-driver/session checks against ephemeral PostgreSQL 18 and 19 services. Its first exact-head run failed because SQLAlchemy's asyncio integration requires `greenlet`, absent from the initial database extra. The extra and lockfile now include SQLAlchemy `[asyncio]` support; the corrected exact-head GitHub run passed all 19 required and advisory jobs, including both live database checks. This establishes connectivity and basic session queries for those CI images only, not production service readiness or application persistence.

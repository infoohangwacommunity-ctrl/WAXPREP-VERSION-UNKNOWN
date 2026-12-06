# Database Architecture — Stage 21

**Status:** Active — authoritative for the Stage 21 database technology and connection-runtime boundary  
**Owner:** Primary database technology, Python connectivity, process resource ownership and extension boundary  
**Last researched:** 2026-12-03

## Decision

WaxPrep selects **PostgreSQL as its primary relational source of truth**, accessed asynchronously through **SQLAlchemy 2.x** and **asyncpg**. PostgreSQL 19 is the preferred target for new deployments; PostgreSQL 18 remains a supported compatibility target while infrastructure providers and CI images catch up. Keep PostgreSQL 18 and 19 in the database integration matrix before selecting a single required server major. The connection runtime's startup probe remains a basic `SELECT 1`; the required CI job now verifies asyncpg/SQLAlchemy connectivity against PostgreSQL 18 and 19 service images. Stage 22 adds migration-level compatibility checks against those same CI images; neither result is a production-provider certification.

The Python driver is selected by the SQLAlchemy URL scheme `postgresql+asyncpg://`. The configuration layer also accepts `postgresql://` and the legacy `postgres://` spelling and normalizes them to asyncpg. The optional install extra is `waxprep[database]`. The database remains disabled unless `WAXPREP_DATABASE_ENABLED=true` is set.

Stages 21–25 establish connection, migrations and bounded identity storage; Stage 26 adds an authorization-scope transaction boundary and a disposable live-RLS test. Stage 27 adds owner-scoped object metadata in PostgreSQL, not object bytes or a provider SDK. Stage 33 adds a minimal private conversation-history schema for original text records, with owner-scoped RLS, ordered appends and bounded exact retrieval. Stage 33B adds source-linked, model-derived relationship candidates with owner/tenant RLS, followed by model-proposed meaning-based cross-source links between scoped candidate assertions; exact mention lookup remains separate. The current schema has principal, external identity, tenant, membership, stored-object metadata, conversation history, Stage 33B relationship candidates/links, Stage 35 Notebook entries/revisions/source references, and Stage 36 Notebook-owned knowledge items/claims/evidence/decisions. The Notebook stores derived text and references, not a fixed profile or duplicated conversation corpus. There are no production records, authenticated source producer, configured model gateway or DB deployment. See [`DATABASE_MIGRATIONS.md`](DATABASE_MIGRATIONS.md), [`CONVERSATION_HISTORY.md`](CONVERSATION_HISTORY.md), [`STAGE_35_STUDENT_NOTEBOOK.md`](STAGE_35_STUDENT_NOTEBOOK.md), and [`STAGE_36_NOTEBOOK_KNOWLEDGE.md`](STAGE_36_NOTEBOOK_KNOWLEDGE.md).

## Why PostgreSQL

WaxPrep's eventual durable records will have identity, ownership, references, uniqueness and concurrent update requirements. PostgreSQL gives the project relational constraints and transactional semantics as the default, while retaining JSON/JSONB for bounded extension payloads whose structure is genuinely variable. Keep canonical entities and relationships relational; JSONB is a field-level tool, not a substitute for data ownership or a universal document store. Do not put an entire student, conversation or notebook into one mutable JSON document.

PostgreSQL is also a proportionate first system: one primary relational database can support the future application and scheduler storage requirements without introducing a separate database per component. This does not assert that one server can serve every future workload indefinitely. Revisit topology, replicas, partitioning or specialized stores only against measured workload, availability requirements and tested recovery procedures.

SQLite remains useful for isolated unit tests where its semantics are sufficient; it is not the durable multi-process production target. A document database would not remove the need to design identities, ownership, constraints and transactions, and would add a second persistence model before the product schema exists. MySQL/MariaDB are credible alternatives, but no current hosting or compatibility requirement outweighs PostgreSQL's fit with the existing `ScheduleStore` atomicity requirements and the future relational data model. These are decision reasons, not claims that other engines cannot work.

## Python connection stack

- **SQLAlchemy 2.x async engine/session factory**: connection pooling, async database API, portable SQL construction and a later ORM option. An engine is created by composition and owned by one application lifecycle. Do not create engines per request or at module import.
- **asyncpg**: PostgreSQL driver built for asyncio with a dedicated SQLAlchemy dialect. Upstream publishes asyncpg 0.32.0 under Apache-2.0, lists Python 3.14 support, and publishes CPython 3.14 Linux x86_64/aarch64 wheels. This satisfies WaxPrep's dependency license policy, unlike Psycopg 3's LGPL-3.0-only license, which the blocking dependency-review gate rejects. Linux manylinux wheels do not imply Android/Termux Bionic compatibility. The default application does not require the extra; Termux users can use the app without a local database, or connect from a supported glibc environment. Native Termux installation is not claimed.
- **Alembic is the Stage 22 migration tool** and is installed as separate `waxprep[migrations]` operator tooling. The Stage 21 application runtime never creates tables, runs DDL, applies migrations, or calls ORM `create_all`. Migration commands are explicit deployment/operator actions; autogeneration produces candidate revisions that require human review and is not proof of migration correctness.

SQLAlchemy is optional at package base level. This preserves the existing database-free foundation and keeps deployment choices explicit. If configured but the optional extra/driver is missing, startup fails clearly instead of silently pretending that persistence is active.

## Implemented connection contract

`src/waxprep/database/` now owns a small `DatabaseRuntime` protocol and the optional `PostgresDatabase` adapter. The adapter:

1. is constructed through the existing `CompositionRoot` (or a typed `database_factory` override);
2. creates one async SQLAlchemy engine and session factory during lifecycle startup, not at import time;
3. sets bounded pool defaults (`pool_size=5`, `max_overflow=5`, `pool_timeout=10s`, `pool_recycle=1800s`, asyncpg `timeout=5s`, `ssl=verify-full`, `pool_pre_ping=True`). TLS hostname and CA verification is on by default; local development can explicitly configure `disable` where appropriate. This setting is not a substitute for testing the server certificate/CA chain and should not be disabled in deployed environments.
4. verifies the configured server with `SELECT 1` before declaring startup successful;
5. disposes the engine during lifecycle shutdown, including cleanup after a failed or cancelled startup;
6. keeps the engine and session factory inside the concrete infrastructure adapter; the application-facing `DatabaseRuntime` type and composition-supplied lifecycle façade expose lifecycle only. Future data-access adapters must receive the session capability through the composition boundary, not through application intelligence.

A configured database is a **mandatory lifecycle component**: connection failure fails application startup. When the feature is disabled (the default), no SQLAlchemy import, engine, connection attempt, database probe or PostgreSQL service is required. The optional connection is not yet included in readiness probes for runtime failures; a future feature that depends on persistence must define its request-time failure/readiness semantics before depending on it.

### Pool budgeting

The configured maximum connections per process are `database_pool_size + database_max_overflow` (10 by default). Across processes/replicas the upper bound is approximately `replica_count × process_count × (pool_size + max_overflow)`, plus migration/administrative connections. Operators must budget this against the server or pooler connection limit; defaults are conservative starting values, not a capacity recommendation. `pool_pre_ping` detects stale connections at checkout but does not make a transaction retry-safe.

Use one `AsyncSession` per unit of work and never share a session concurrently between tasks. Stage 24 adds `PostgresDatabase.transaction()` for infrastructure adapters; it commits on normal exit and rolls back on exceptions or cancellation. PostgreSQL’s configured isolation default remains unchanged (normally `READ COMMITTED`); no retry policy is supplied, and callers must establish that the whole operation is safe to repeat. Product-specific invariants, isolation choices and conflict policy require an authorized use case.

## Architecture and open-world extension

The implementation follows existing boundaries:

- `CompositionRoot` selects a `DatabaseRuntime`; it remains the one implementation-selection boundary.
- `ApplicationLifecycle` owns startup, failure handling and shutdown. The connection adapter does not own a second lifecycle manager.
- Application components receive the optional runtime in `ApplicationDependencies`; they must not read `WAXPREP_DATABASE_URL`, construct engines, or import database configuration directly.
- `DatabaseRuntime` is a narrow capability protocol. A different runtime can be injected by the composition root when a real compatibility or testing requirement exists. It is not permission to add a second production database now.
- Contracts in `waxprep.contracts` remain wire/message contracts, not ORM rows. ORM models must not be reused as public or internal message DTOs.

The root currently selects PostgreSQL when explicitly enabled, and supports a typed `database_factory` seam for tests and later adapters. It does not perform filesystem, entrypoint, or module scanning to discover providers. New engines may be added behind this seam only with an explicit need and same-PR tests/documentation.

## Security and operations

- Store `WAXPREP_DATABASE_URL` only in a hosting secret manager or a protected local environment. It is a `SecretStr`; do not print it, add it to traces/metrics, or persist it in repository examples. SQLAlchemy masks passwords in normal URL rendering, but callers must still treat the URL and driver errors as sensitive.
- Use a least-privilege non-owner runtime role, no `SUPERUSER`/`BYPASSRLS`, TLS certificate/hostname verification and a separate migration identity. Stage 26 documents the role model and tests a disposable restricted role against a live RLS fixture; it does not provision production roles, separate production URLs, rotate credentials or encrypt database volumes. See [`DATA_SECURITY_AND_PRIVACY.md`](DATA_SECURITY_AND_PRIVACY.md).
- Never put credentials in SQL statement parameters, logs, exception messages or metric labels. Do not enable SQLAlchemy `echo` in deployed environments.
- The database connection is not the Taskiq broker. The broker owns asynchronous job transport; PostgreSQL is the primary relational persistence target. Do not use database rows to imply broker durability, or Taskiq's in-memory broker to imply database persistence.
- No data backup, restore, point-in-time recovery, replication, pooling proxy or high-availability service is provisioned here. Operational RPO/RTO and restore tests must precede production data.

## Stage boundary

| Stage | Responsibility intentionally not implemented here |
|---|---|
| 22 | Implemented in [`DATABASE_MIGRATIONS.md`](DATABASE_MIGRATIONS.md): central Alembic revision stream, empty `waxprep` namespace, version tracking, explicit migration execution and documented downgrade/recovery boundaries |
| 23 | Implemented in [`DATA_ACCESS.md`](DATA_ACCESS.md): application/provider separation, consumer-owned persistence contracts, async session isolation and import enforcement; no product repositories or tables |
| 24 | Infrastructure transaction context and database-backed commit/rollback/unique-key race tests are implemented. Product-specific constraints, isolation policy, retries/idempotency and recovery guarantees remain operation-specific and are not implemented without a product consumer; see [`DATA_TRANSACTIONS.md`](DATA_TRANSACTIONS.md) |
| 25 | Implemented minimal principal, external identity, tenant and membership operations; provider authentication, profiles and production resource RLS are deferred to [`IDENTITY_AND_TENANCY.md`](IDENTITY_AND_TENANCY.md) |
| 26 | Data security and privacy engineering; request-scoped authorization scope and PostgreSQL security test foundation, not production content RLS or data-lifecycle machinery |
| 27 | Provider-neutral object metadata, ownership/RLS and upload finalization foundations; object bytes/provider adapter remain gated on deployment/provider selection |
| 28 | Lifecycle architecture boundary in [`DATA_LIFECYCLE_MANAGEMENT.md`](DATA_LIFECYCLE_MANAGEMENT.md): terminology, authority and future integration; no policy values or lifecycle mechanisms |
| 33 | Private original text history and bounded exact retrieval in [`CONVERSATION_HISTORY.md`](CONVERSATION_HISTORY.md); no authentication path, public caller, source-event idempotency, delivery retries, retention policy, or production data |
| 33B | Owner-scoped source references, model-derived assertions and model-proposed meaning-based cross-source link candidates in [`RELATIONSHIP_DISCOVERY.md`](RELATIONSHIP_DISCOVERY.md); no graph database/provider, embeddings, source producer, canonical fact validation, lifecycle policy, or production records |

The Stage 20 `ScheduleStore` protocol already requires atomic claim/fence/CAS operations, but no PostgreSQL implementation ships. The Stage 24 transaction helper is a building block only; it does not implement that store or imply durable scheduling. A later adapter needs operation-specific concurrency tests against real PostgreSQL. Do not claim durable scheduling merely because the connection engine exists.

## Research and primary sources

Facts below were checked on 2026-12-03; revisit them when changing dependency bounds or the server baseline.

- PostgreSQL's official [versioning policy](https://www.postgresql.org/support/versioning/) lists PostgreSQL 19.0 and 18.7 as supported on this date, with final releases scheduled for November 2031 and November 2030. It recommends the current minor release for each major. The official [PostgreSQL 19 release announcement](https://www.postgresql.org/about/news/postgresql-19-released-3449/) dates the 19.0 general release to 2026-11-19. That two-week-old major is why the project keeps 18 as a compatibility target pending a real CI service matrix rather than making an untested 19-only claim.
- The asyncpg [API reference](https://magicstack.github.io/asyncpg/current/api/index.html) documents async connection timeouts and SSL modes, including `verify-full` hostname and trusted-CA validation. The asyncpg [upstream license](https://github.com/MagicStack/asyncpg/blob/master/LICENSE) is Apache-2.0.
- The official [PostgreSQL MVCC overview](https://www.postgresql.org/docs/19/mvcc-intro.html) describes snapshot-based concurrency and transaction isolation. This supports the relational/transaction choice; it does not make application transactions automatically correct.
- The official [PostgreSQL JSON types documentation](https://www.postgresql.org/docs/19/datatype-json.html) describes `jsonb` processing/indexing trade-offs and recommends reasonably fixed document structures even when using JSON. JSONB is therefore selective, not the default shape of every record.
- SQLAlchemy's [asyncio documentation](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html) and [PostgreSQL dialect documentation](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html) document async engines and the asyncpg dialect.
- asyncpg's [installation and supported systems documentation](https://magicstack.github.io/asyncpg/current/installation.html) reports Python 3.10–3.15 and PostgreSQL 10–19 for the current docs, and explains the separate binary, C-extension and pure-Python install choices. The [PyPI release metadata for asyncpg](https://pypi.org/project/asyncpg/) reports asyncpg 0.32.0 with Apache-2.0 licensing, Python 3.14 support and CPython 3.14 Linux x86_64/aarch64 wheels. This does not imply an Android/Termux wheel.
- Alembic's [autogeneration documentation](https://alembic.sqlalchemy.org/en/latest/autogenerate.html) explicitly describes generated revisions as candidates and says they always need manual review. Stage 22's selected Alembic environment and limitations are documented in [`DATABASE_MIGRATIONS.md`](DATABASE_MIGRATIONS.md).

## Verification and current limits

Automated unit tests validate URL normalization/redaction, pool bounds, startup probe, failure cleanup, cancellation cleanup, shutdown idempotence, optional-disabled behavior, and composition/lifecycle wiring using a fake engine. These tests verify WaxPrep's connection adapter contract. The blocking GitHub Actions PostgreSQL job exercises the real asyncpg/SQLAlchemy runtime against PostgreSQL 18 and 19 service containers using read-only connection/session `SELECT` statements, and Stage 22 extends that job with real Alembic upgrade/version/check/downgrade tests against the same service majors. This is evidence for those CI images, not a production deployment certification, TLS-enabled hosted-service test, application persistence contract, backup/recovery proof, or guarantee for every PostgreSQL provider/configuration. The service matrix should be kept current as PostgreSQL majors change.

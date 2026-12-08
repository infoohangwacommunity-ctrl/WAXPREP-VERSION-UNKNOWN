# Data Access Layer — Stages 23–24

**Status:** Active — authoritative for application-to-persistence boundaries and transaction-scope use  
**Owner:** Persistence contracts, database adapters, mapping, session isolation and provider transaction scope  
**Last researched:** 2026-12-03

## Stage boundary

The roadmap defines Stage 23 as: **“Separate database operations from application intelligence and business logic.”** Stage 21 supplied an optional PostgreSQL/SQLAlchemy async connection lifecycle. Stage 22 supplied migration ownership and versioning; Stage 25 added identity/tenant tables; Stage 33 adds private conversation history; Stage 33B adds sourced model-derived relationship candidates and cross-source links; Stages 35/36 add owner-scoped Notebook notes, relationship claims and evidence over those existing data-access foundations. Stage 23 established and enforces the access boundary; Stage 24 adds PostgreSQL transaction scope; Stage 26 adds an authorized transaction context, but no authentication verifier or public history/relationship producer exists.

The repository has private conversation/history tables plus bounded owner-scoped metadata listing and exact source-record resolution. Stage 37 adds PostgreSQL lexical and opt-in fuzzy-lexical search in place across owner-owned conversation records, Stage 33B assertions, active Stage 35 Notebook revisions and Stage 36 claims, federated with reciprocal-rank fusion over source ordinal ranks. Stage 38 adds opt-in semantic/hybrid search through the same CI retrieval capability, but its current pgvector index covers active Notebook revisions only; the other source families remain lexical unless a later source-owner embedding integration is explicitly implemented. Fetched sources receive the trusted principal/tenant scope; original content must be resolved through its owning repository. Federated continuation can return buffered references without another source authorization check, and its cursor contents are not authenticated; see [`SEARCH_RETRIEVAL.md`](SEARCH_RETRIEVAL.md). Resolution after search does not prevent earlier metadata exposure. Scores remain source-local and candidates are not truth. Stage 33B still owns candidate extraction/links, Stage 35/36 retain their curator mutation ports outside planner capabilities, and Notebook overview remains the first CI read. Several later resource-table migrations configure enabled and forced RLS and the relevant adapters use scoped persistence; this source design alone does not verify every data path, applied migration, deployed role or effective isolation. This does not add external corpus synchronization/deletion, event-time filters, semantic embeddings for all four sources, graph traversal, authenticated producers, public routes or production student-data callers. Stage 20's `ScheduleStore` remains volatile. See [`SEARCH_RETRIEVAL.md`](SEARCH_RETRIEVAL.md), [`STAGE_34_CONTEXT_INTELLIGENCE.md`](STAGE_34_CONTEXT_INTELLIGENCE.md), [`STAGE_35_STUDENT_NOTEBOOK.md`](STAGE_35_STUDENT_NOTEBOOK.md), [`STAGE_36_NOTEBOOK_KNOWLEDGE.md`](STAGE_36_NOTEBOOK_KNOWLEDGE.md), and [`STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md`](STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md).

## Responsibility and dependency direction

```text
Application/domain capability (CI, Teacher, scheduler, future services)
    depends on a small, use-case-shaped persistence contract
                         ↑ implemented by
Database adapter (SQLAlchemy statements, ORM mappings, conversion)
                         ↓ uses
Lifecycle-owned database engine and session factory

CompositionRoot selects and supplies implementations.
ApplicationLifecycle starts/stops the database resource.
```

The dependency points inward: the contract is owned beside its consumer or domain, and the concrete adapter depends on that contract. The consumer never imports PostgreSQL, SQLAlchemy, `asyncpg`, schema names, ORM models or database configuration. Composition is the one implementation-selection boundary; lifecycle is the one resource-lifecycle owner. A worker and scheduler are separate processes and receive dependencies in their own composition bundle; they never share a web-process `AsyncSession`.

The existing Stage 21 `DatabaseRuntime` protocol is deliberately lifecycle-only (`active`, `start`, `stop`). `CompositionRoot` now wraps the selected concrete database runtime in a lifecycle-only façade before placing it in `ApplicationDependencies`; the application bundle therefore does not hold the concrete `PostgresDatabase` object or expose its `engine`/`sessions` properties even at runtime. The selected concrete provider remains an infrastructure concern at the composition boundary. When a real consumer contract exists, composition can construct its concrete adapter from that provider's session factory (or a lazy accessor to it) and inject only the consumer-owned contract. Do not add a generic adapter factory or unused production repository before such a consumer exists.

The composition unit test demonstrates this without inventing product data: the selected fake runtime provides a session factory to a test-only infrastructure probe adapter, the app dependency receives only the lifecycle façade, and the probe executes `SELECT 1` within a bounded fake session. This verifies the direction and lifetime handoff pattern, not a production repository or PostgreSQL operation. A future concrete adapter still requires live PostgreSQL integration tests when an authorized domain operation is introduced.

## Contract design

- Put an interface beside the capability that consumes it (as `ScheduleStore` already does), or beside a bounded domain that owns the data. Define only operations needed by an approved current use case.
- Express intent in domain terms (`get_schedule`, `claim_occurrence`) rather than leaking tables, SQL strings, SQLAlchemy statements, sessions, driver types or generic query builders.
- Return stable domain values or immutable, explicitly shaped results. Do not return ORM instances, lazy relationships, open cursors or session-bound objects across the boundary.
- Keep contracts and domain objects independent of storage packages. A database schema migration and a Python model are separate artifacts with separately reviewed evolution.
- Keep read/query needs narrow. Add a repository or query port only when a real consumer needs it; do not add a universal `Repository[T]`, `BaseRepository`, CRUD generator, unit-of-work framework or plugin registry without a concrete requirement.
- If one operation needs a distinct read projection, define a small query contract for that consumer. Do not contort a write repository into a generic query language or adopt CQRS as a framework by default.

## Implementations and mapping

Concrete persistence adapters own SQL construction, SQLAlchemy model mapping, query optimization, row locking when later authorized, and conversion to the consumer's returned types. They live in the infrastructure/database side and implement a consumer-owned contract. SQLAlchemy ORM's mapping facilities already provide a Data Mapper mechanism; an additional mapper layer is warranted only when an actual domain/storage shape mismatch calls for explicit conversion. Do not create mirrored ORM and Pydantic models for entities that do not yet exist.

Schema metadata stays in `waxprep.database.schema` and migration changes stay in the root Alembic stream described by [`DATABASE_MIGRATIONS.md`](DATABASE_MIGRATIONS.md). The application/domain contract must not import migration metadata. Migrations are not a runtime data access interface.

## Session ownership and async use

- The `AsyncEngine` and session factory have application/process lifetime and are created/disposed by the existing `PostgresDatabase` lifecycle through `CompositionRoot` and `ApplicationLifecycle`; never create an engine per request or per repository operation.
- An adapter opens and closes a session within the bounded operation/unit of work supplied by its caller. Sessions do not escape the adapter or consumer boundary as persistent shared state.
- An `AsyncSession` is mutable transaction state and is **not safe to share across concurrent asyncio tasks**. Use one session per task/unit of work; independent concurrent operations acquire independent sessions from the same factory.
- Never use `async_scoped_session` as a default convenience. Its task-local lifecycle and `remove()` obligations add hidden state; use explicit ownership unless a demonstrated application requirement justifies it.
- Database drivers and session APIs are absent from application/domain code. Do not stash a session in global state, a dependency singleton, a background job envelope, a schedule record or an ORM object returned to a caller.

SQLAlchemy's official asyncio documentation specifically notes that `AsyncSession` is mutable, stateful and unsafe for concurrent tasks, recommending a separate session per task. Stage 24 implements that rule through `PostgresDatabase.transaction()`, which obtains a fresh session and scopes commit/rollback to the context. The helper does not choose isolation levels or retry failed work.

## Composition, lifecycle and background processes

The existing `CompositionRoot` selects concrete implementations, typed bundles carry only process-needed dependencies, and `ApplicationLifecycle` owns database start/stop. Do not add another dependency container, lifecycle manager, or database engine. Persistence adapters and contracts are selected and supplied through the existing composition mechanism when an authorized data use case exists.

Application, worker and scheduler are independent entrypoints. Each process owns its own engine/pool if it needs persistence. A session never crosses a process boundary. Taskiq transports job envelopes; it is not a place for open database resources. The scheduler's `ScheduleStore` stays a scheduling-owned protocol; a future durable adapter can implement it without teaching recurrence/dispatch code about PostgreSQL.

## Testing expectations

- Unit-test application/domain behavior against a small fake implementation of the consumer-owned contract; keep those tests independent of SQLAlchemy and PostgreSQL.
- Test concrete mapping, SQL statements and adapter behaviour with an appropriate database-adapter test. A fake engine proves local adapter behavior only.
- Exercise SQLAlchemy/PostgreSQL behavior against PostgreSQL 18 and 19 for a real persistence adapter, including correct result conversion and clean async resource disposal. A test that skips without service URLs is not live-database evidence.
- Keep contract semantics and integration behavior distinct: a fake can show an application depends only on the port, while a live database test proves the adapter actually honors it.

Stage 25 adds one bounded identity repository using the transaction support. Stage 26 adds an authorization-scoped transaction boundary, not a public authentication path. Stage 27 adds a bounded object-metadata repository for pending intents/finalization and owner-authorized reads; the byte provider and consumer endpoint are not selected/implemented. Stage 28 documents lifecycle terminology and authority boundaries only; it adds no lifecycle code or policy values. Stage 33 adds an append/read contract for private original text history and its PostgreSQL adapter. Stage 33B adds model-assisted sourced candidate assertions, bounded same-owner comparison pools, model-proposed open-vocabulary cross-source link candidates, one-hop link reads, exact-mention reads, and bounded model-mediated relevance selection through its domain port and PostgreSQL adapter. Stage 34 now composes a read-only CI consumer over conversation-history and relationship-discovery contracts. No authenticated channel, public route, trusted source producer, or approved production student-data model flow is wired. The schedule in-memory store remains volatile; don't describe it as database-backed. See [`IDENTITY_AND_TENANCY.md`](IDENTITY_AND_TENANCY.md) and [`DATA_LIFECYCLE_MANAGEMENT.md`](DATA_LIFECYCLE_MANAGEMENT.md).

## Stage 23 deferrals and subsequent scope

| Concern | Owner |
|---|---|
| Product-specific entities, repositories and table definitions | The stage that authorizes each actual data domain and schema |
| Product-specific transaction boundaries, invariants, isolation choices and safe retry/idempotency policy | The stage that authorizes each operation; Stage 24 supplies a transaction scope but no product policy |
| Student profiles, authentication verification and deployment roles | Later stages requiring those capabilities; later resource-table migrations already contain content RLS, without proving production role provisioning or deployment |
| Classification, encryption, privacy and access-control policy | Stage 26; see [`DATA_SECURITY_AND_PRIVACY.md`](DATA_SECURITY_AND_PRIVACY.md). Stage 28 adds no new classification scheme |
| Object bytes/provider adapter and client-facing upload/download flow | Stage 27 provider/deployment decision; control-plane metadata is the current implementation slice |
| Data-lifecycle architecture and decision boundaries | Stage 28; [`DATA_LIFECYCLE_MANAGEMENT.md`](DATA_LIFECYCLE_MANAGEMENT.md) defines no policy values or execution mechanisms |
| Backup, restore, point-in-time recovery and disaster recovery | Stage 69 / operations per the roadmap; not implemented by Stage 28 |
| Student Notebook entries and derived notes | Stage 35 added bounded persistence; broader deployment and producer integration remain separate |
| Notebook-owned structured relationship claims/evidence | Stage 36 added bounded persistence; broader deployment and producer integration remain separate |
| CI Context Intelligence and Teacher behavior | Stages 34 and 39 |

Stage 23's separation is necessary groundwork, not proof of authenticated student access, production deployment, or durable scheduling. Stage 33's repository provides persistent operations only when called with an authorized scope and configured database; it is not wired to a verified user/channel flow.

## Transaction use (Stage 24)

Infrastructure adapters that perform a bounded multi-statement unit of work use `async with postgres_database.transaction() as session:`. Normal exit commits; an exception or cancellation rolls back, and the SQLAlchemy sessionmaker context closes the session. Each call creates an independent session, so concurrent tasks must each enter their own context. Stage 26 adds `authorized_transaction(SecurityContext(...))` for future protected data operations: it rechecks active principal and exact active membership in the same transaction, clears prior GUC scope, then sets principal/tenant settings transaction-locally. It does not row-lock identity tables because PostgreSQL requires UPDATE privilege for locking SELECTs; this avoids granting the runtime account write access to its own authorization state. Revocation is observed by subsequent transactions. It remains an infrastructure adapter and is not exposed through the lifecycle-only application `DatabaseRuntime` façade.

PostgreSQL uses its configured server/session isolation default (normally `READ COMMITTED`); this helper does not imply serializable execution. It does not retry deadlocks, serialization failures, or constraint violations, and it cannot make external calls atomic with the database. A retry must rerun the whole transaction and be justified by operation idempotency; retrying an unchanged unique-key conflict is not useful. Stage 33 conversation-history tables now exist, but there is no verified request authentication path or production consumer. The scoped transaction is a security foundation, not evidence of end-to-end identity verification or a claim that deployed student data is protected. Future repositories must use the scoped boundary and table-specific owner/resource checks; see [`DATA_SECURITY_AND_PRIVACY.md`](DATA_SECURITY_AND_PRIVACY.md).

## Research and primary sources

- Martin Fowler's [Repository pattern](https://martinfowler.com/eaaCatalog/repository.html) describes a collection-like mediator between domain and data mapping layers, and notes value when query construction is substantial or duplicated. It does not require a universal CRUD base class for every project.
- Fowler's [Data Mapper pattern](https://martinfowler.com/eaaCatalog/dataMapper.html) describes moving data between object and relational representations while keeping them independent. SQLAlchemy's ORM already supplies object-relational mapping; add explicit conversion only for a real representation mismatch.
- SQLAlchemy's [asyncio ORM guidance](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html) documents engine/sessionmaker use and that a single `AsyncSession` is not safe for concurrent asyncio tasks; the concurrency model is one session per task. Its [transaction guidance](https://docs.sqlalchemy.org/en/20/orm/session_transaction.html) specifies commit on normal exit, rollback on exception and session closure for `sessionmaker.begin()`.
- Microsoft Learn's [persistence-layer design guidance](https://learn.microsoft.com/en-us/dotnet/architecture/microservices/microservice-ddd-cqrs-patterns/infrastructure-persistence-layer-design) summarizes ports and provider-specific adapters, while also noting repositories are not mandatory and genericity is contextual. It is a secondary .NET example, not a WaxPrep implementation prescription.
- PostgreSQL's [transaction isolation documentation](https://www.postgresql.org/docs/current/transaction-iso.html) distinguishes anomalies by isolation level; `READ COMMITTED` permits nonrepeatable reads and serialization anomalies, so this stage does not call it serializable. PostgreSQL [constraints](https://www.postgresql.org/docs/current/ddl-constraints.html) enforce only invariants actually declared in the schema.
- Repository constraints in [`ENGINEERING-STANDARDS.md`](ENGINEERING-STANDARDS.md) require present consumers for abstractions and discourage speculative frameworks. The existing `ScheduleStore` protocol and `InMemoryScheduleStore` are the in-repository example.

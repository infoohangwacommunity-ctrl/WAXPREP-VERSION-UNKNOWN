# Data Transactions — Stage 24

**Status:** Active — authoritative for database transaction scope and guarantees  
**Owner:** Infrastructure transaction boundaries, atomicity, concurrency behavior and operational limits  
**Research checked:** 2026-12-03

## Stage boundary and current data model

Stage 24 builds on PostgreSQL/SQLAlchemy connection ownership (Stage 21), the `waxprep` schema and Alembic stream (Stage 22), the consumer-owned persistence boundary (Stage 23), and identity tables (Stage 25). Stage 26 adds `authorized_transaction()` with transaction-local request scope. Stage 33 adds private conversation-history tables and bounded append/read persistence operations. Stage 33B adds owner-scoped discovery-run and assertion tables; the authorized semantic follow-up adds cross-source link records with same-owner/tenant assertion references. A discovery's new assertions and candidate links are saved atomically in one authorized transaction, and comparison/link reads are bounded. Neither stage adds an authentication verifier, public caller or production data. Operation-specific constraints and transaction semantics remain owned by each real data capability.

Stage 24 implements the smallest useful building block for the existing database adapter: `PostgresDatabase.transaction()`. Infrastructure-side adapters may use it to group SQLAlchemy statements into one bounded asynchronous transaction. Operation-specific consumer contracts and adapters remain for stages that authorize them. This does not expose sessions to application/domain code or change the lifecycle-only `DatabaseRuntime` façade.

## Implemented transaction scope

```python
async with postgres_database.transaction() as session:
    await session.execute(statement_one)
    await session.execute(statement_two)
```

The context delegates to SQLAlchemy `async_sessionmaker.begin()`:

- Normal exit flushes pending work and commits.
- An exception or cancellation rolls back and propagates.
- The session is closed on exit.
- Every entry obtains an independent session; do not share `AsyncSession` across concurrent tasks.
- It is usable only while the database runtime is active. Stage 26 clears `waxprep.principal_id` and `waxprep.tenant_id` transaction-locally in this generic context; it is not suitable for protected tenant-owned rows.

It does not swallow exceptions or map database constraint failures into product errors. A consumer adapter owns that mapping. Stage 33's append operation increments its per-conversation order and inserts the record in one authorized transaction; it adds no automatic retry or source-event idempotency behavior.

For future protected data operations, Stage 26's `PostgresDatabase.authorized_transaction(SecurityContext(...))` checks active principal/membership and sets row-security scope in the same transaction. It does not lock identity rows or grant runtime UPDATE privileges; authorization is re-evaluated at the next transaction after revocation. It is not an authentication mechanism; see [`DATA_SECURITY_AND_PRIVACY.md`](DATA_SECURITY_AND_PRIVACY.md).

## ACID guarantees and limits

**Atomicity:** statements in this context share one database transaction. External calls, files, object storage and broker publishing are not part of it. A lost connection during commit can leave the caller uncertain whether the server committed; blind retry can duplicate effects.

**Consistency:** PostgreSQL enforces constraints declared in schema. Existing identity, object-metadata, Stage 33 conversation-history and Stage 33B relationship-candidate tables contain only their reviewed invariants; no student-profile, score, assessment, or lesson model exists. Stage 33 enforces conversation ownership references, allowed speaker values, positive per-conversation order and unique `(conversation_id, order_number)`. Stage 33B constrains source scope, non-empty candidate fields and model-confidence range, and ties every candidate row to a matching owner-scoped discovery. Its follow-up constrains each model-proposed link to two distinct same-scope assertions, non-empty open-text relation and a bounded model score; composite foreign keys enforce endpoint ownership. Later domains add only their own actual constraints; preflight reads do not replace database constraints under concurrent writes.

**Isolation:** no isolation override is imposed. PostgreSQL uses its configured server/session default (normally `READ COMMITTED`), which prevents dirty reads but permits nonrepeatable reads and serialization anomalies. This context does not promise serializable behavior. Locks, stronger isolation, optimistic checks or retries should be selected for a real operation with its own invariant and tests. Any retry must rerun the whole transaction from fresh state and be safe/idempotent; retrying an unchanged uniqueness conflict is not useful. No retry framework is added.

**Durability:** commit is delegated to PostgreSQL. Crash durability depends on server/storage configuration including WAL and synchronous-commit settings, which this package does not provision or verify. Backups, restore, PITR, replication and disaster-recovery targets remain later-stage/operations work.

A transaction cannot atomically commit to an unrelated external service. Stage 24
alone added no outbox. Later code defines an owner-scoped source-event outbox
and, when Notebook embedding work is enabled, inserts a Notebook work item in the
revision transaction. Their dispatch and recovery semantics are operation-specific;
these database handoffs do not make broker or external-provider execution atomic or
prove end-to-end delivery.

## Verification

- Unit tests cover normal commit, exception rollback and propagation, separate sessions for concurrent contexts, and pre-start rejection. They test WaxPrep's adapter behavior, not PostgreSQL itself.
- Blocking CI's PostgreSQL 18/19 service job tests real committed data, a competing unique-key insert (one succeeds, one gets `IntegrityError`), explicit rollback, and cleanup of a per-run table. Stage 33 additionally exercises concurrent per-conversation appends serialized by a row update in one transaction, with uniqueness enforced by PostgreSQL. Stage 33B exercises owner-scoped discovery/assertion and cross-source-link transactions, exact mention/link reads and RLS isolation. Local live-database cases skip without service URLs.
- `make check` and exact-commit GitHub acceptance remain required. No throughput or latency target is claimed without an actual product workload.

## Primary sources

- SQLAlchemy [Transactions and Connection Management](https://docs.sqlalchemy.org/en/20/orm/session_transaction.html): `sessionmaker.begin()` commits normally, rolls back on exceptions, closes the session.
- SQLAlchemy [asyncio ORM guidance](https://docs.sqlalchemy.org/en/20/orm/extensions/asyncio.html): an `AsyncSession` is mutable and unsafe to share across concurrent tasks.
- PostgreSQL [Transaction Isolation](https://www.postgresql.org/docs/current/transaction-iso.html): anomalies differ by isolation level; `READ COMMITTED` is not serializable.
- PostgreSQL [Constraints](https://www.postgresql.org/docs/current/ddl-constraints.html): uniqueness and referential invariants require declared constraints.
- Repo boundaries: [`DATA_ACCESS.md`](DATA_ACCESS.md), [`DATABASE_ARCHITECTURE.md`](DATABASE_ARCHITECTURE.md), [`DATABASE_MIGRATIONS.md`](DATABASE_MIGRATIONS.md), [`ARCHITECTURE_BOUNDARIES.md`](ARCHITECTURE_BOUNDARIES.md).

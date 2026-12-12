# Database Schema and Migration Management

**Status:** Active — authoritative Stage 22 design and operator procedure  
**Owner:** Schema ownership, version-controlled PostgreSQL changes and migration execution  
**Research checked:** 2026-12-03

## Decision

WaxPrep uses **Alembic**, the SQLAlchemy project's migration tool, for one central, reviewed migration history. PostgreSQL schema changes are represented by version-controlled revisions; Alembic's revision graph is the sole schema-version authority. Migration execution is an explicit operator/deployment action. Application, worker and scheduler startup never run schema changes.

The base revision creates the `waxprep` namespace; Stage 25 adds principal, external-identity, tenant and membership tables; Stage 27 adds owner-scoped `stored_objects` metadata; Stage 33 adds private conversation history; Stage 33B adds source-linked assertions and cross-source candidate links; Stage 34 adds the owner-scoped conversation discovery index. Stage 35 adds revision `35a000000000`: Notebook and revision storage. Stage 36 adds `36a000000000`: Notebook-owned claims, evidence and decisions. Stage 37 adds `37a000000000`: generated PostgreSQL `tsvector`/search-text projections plus GIN full-text/trigram indexes on the source-owned conversation records, Stage 33B assertions, Stage 35 revisions and Stage 36 claims. The Stage 33B completion migration `33d000000000` follows the Stage 37 head and adds source-revision/execution/evidence metadata, durable discovery runs and comparison batches, a scoped source-event outbox, entity-mention and unaccepted entity-match candidate tables, and owner-scoped forced RLS. Stage 38 revision `38a000000000` adds revision/profile/digest-bound embedding references and vectors in PostgreSQL using pgvector, with forced owner-scoped RLS and exact search indexes. Follow-up revision `38b000000000` adds the Notebook revision work outbox with forced owner-scoped RLS, a tenant/revision-composite cascade, lease/retry state, and no copied source content. Revision `38c000000000` adds globally immutable embedding-profile manifests, stamps a compatibility fingerprint on each vector and installs database triggers that reject profile mutation or vector/profile mismatch. Revision `38d000000000` adds a typed, owner-scoped foreign key from Notebook vectors to their source revisions with `ON DELETE CASCADE`, preventing an in-flight index write from resurrecting a vector after Notebook deletion. Any malformed or orphaned legacy Notebook vector is removed as derived data during upgrade; the source owner remains authoritative. Revision `38e000000000` strengthens the Stage 27 available-object database invariant so a nullable size or empty generation/checksum cannot pass its CHECK constraint. It fails visibly if malformed existing available rows need operator repair. Revision `39a000000000` adds nullable assistant-response completion metadata (`completed` or `incomplete`); existing rows remain unknown (`NULL`), and downgrade permanently removes the recorded status. Legacy vectors without a complete compatibility manifest are reserved under a fail-closed sentinel and must use a new profile ID for safe re-indexing. The vector migration requires pgvector server files to be preinstalled and an authorized migration identity to run `CREATE EXTENSION vector`; the application role does not install extensions. No approximate vector index or startup migration is added. Downgrade leaves the potentially shared `vector` extension installed. Production roles, real records, authentication, lifecycle policy and deployment remain unconfigured; `alembic_version` is control state in `public`.

## Scope and ownership

- The `migrations/` directory and single Alembic history own the DDL change stream for the database. Domain teams may own their future models and migration content, but changes are reviewed and merged into this one revision graph.
- The initial managed application namespace is `waxprep`. This stage does not choose domain tables, columns, identities, tenant ownership, retention rules, or repositories. A future need for additional namespaces requires an explicit architecture decision, not a second uncoordinated migration history.
- `alembic.ini` contains no database URL. `migrations/env.py` loads the existing validated `Settings` and requires both `WAXPREP_DATABASE_ENABLED=true` and `WAXPREP_DATABASE_URL`. The URL is secret typed, is not copied into Alembic config, and should be supplied by the deployment secret manager.
- Migration credentials are operationally separate from the application runtime role. Production role provisioning, grants, rotation, and least-privilege policy belong to security/operations work; this code does not create roles or grant privileges.
- SQLAlchemy metadata has deterministic names for primary/foreign keys, unique/check constraints, and indexes. Future models must use explicit, stable names for constraints where PostgreSQL/Alembic needs to compare them.

## Technology and research

Alembic is selected because it is the migration tool designed for SQLAlchemy and supports revision scripts, a version table, branching/merge operations, offline SQL generation, and PostgreSQL transactional DDL where supported. The reviewed PyPI release is Alembic 1.20.1: MIT licensed, Python `>=3.10`, depends on SQLAlchemy `>=2.0`, and supports the repository's Python 3.14 runtime. The selected dependency bound is `alembic>=1.20.1,<2.0`; the lockfile pins the resolved artifacts.

Alembic autogeneration is a **candidate generator, not an approval mechanism**. Official documentation says generated migrations require manual review and identifies undetected changes such as table/column renames and some constraints. Shared metadata registers the implemented identity, object-metadata and conversation-history tables; their reviewed migrations are hand-authored. Future model introduction can enable autogeneration only when those models exist, and candidates must be reviewed and corrected before merge.

One central linear head is the normal policy. Alembic can represent branch graphs and merge revisions, but independent heads create ambiguity for `upgrade head`; CI checks that the repository has exactly one head. If concurrently developed migrations meet at the same parent, authors must reconcile the DDL and commit an intentional Alembic merge revision rather than relying on deployment order.

## Execution contract

Install tooling and the optional database runtime with `uv sync --extra dev --extra database --extra migrations`. Set the validated `WAXPREP_DATABASE_ENABLED=true`, `WAXPREP_DATABASE_URL`, and the same TLS/connect-timeout settings used by the database runtime. Then run commands from the repository root, for example:

```bash
uv run --extra database --extra migrations alembic -c alembic.ini heads --verbose
uv run --extra database --extra migrations alembic -c alembic.ini history
uv run --extra database --extra migrations alembic -c alembic.ini current
uv run --extra database --extra migrations alembic -c alembic.ini upgrade head
uv run --extra database --extra migrations alembic -c alembic.ini downgrade -1
uv run --extra database --extra migrations alembic -c alembic.ini check
```

`upgrade head` should be performed by one deployment/migration job before application processes that require the new schema are rolled out. Do not add it to `ApplicationLifecycle`, web startup, worker startup, or scheduler startup. A new/empty database receives the reviewed schema in the single `waxprep` namespace; current domain tables include identity, object metadata, Stage 33 conversation history, Stage 33B sourced assertions and meaning-based cross-source link candidates.

Online migrations use a single async SQLAlchemy connection with `NullPool`, asyncpg's configured connect timeout and TLS mode. The migration URL must connect directly to PostgreSQL or through a session-pooling endpoint; transaction-pooling proxies are incompatible with the session-level lock contract. The connection acquires a reserved PostgreSQL **session advisory lock** for the WaxPrep migration stream before Alembic runs and releases it after the migration transaction. Competing migration processes using this tool serialize on that lock; a disconnected PostgreSQL session releases its session lock. The lock does not protect against manual DDL or a different tool that ignores the key. A failed migration fails the command and does not get reported as success.

The migration version table is stored in `public` because Alembic must have a place to record the base revision before the first revision creates `waxprep`. `public` is the standard schema created in PostgreSQL databases. Deployments that remove or deny access to `public` must adapt/provision the control-table schema explicitly before adopting this environment; do not silently stamp or create migration state outside the reviewed history.

## Versioning, review, and branch control

A migration revision is an immutable, reviewed source artifact. It has a unique revision id, parent reference(s), descriptive message, `upgrade()` and `downgrade()` operations. Do not edit or delete a revision after it has been applied to any shared environment; add a new forward revision instead. The Alembic version table is the applied-state record; the source revision graph is the set of available changes.

Before merge:

1. Review `alembic history` and require exactly one head (or include a reviewed merge revision).
2. Review the entire migration script and generated SQL where autogenerate is used; reject unexpected drops, table/column rename add-drop pairs, unnamed constraints, or unreviewed data transformations.
3. Test upgrade from an empty PostgreSQL database and upgrade from the previous supported revision on PostgreSQL 18 and 19 CI services.
4. Test downgrade only when the reverse semantics are intentional, and test the expected resulting schema and data behavior.
5. Keep exactly one Alembic head: a regression test enforces this for the central stream. Use `alembic check` only once model metadata exists and the database is at the expected revision; Stage 22 also runs it against the empty initial schema as a live compatibility check. It compares reflected structure to metadata using the same autogenerate limitations.

Production database contents that predate Alembic must not be blindly `stamp`ed. Inventory and compare the live schema to a known revision, resolve drift, and document an explicit adoption plan before recording a revision without executing it. Stamping is metadata-only; it does not apply or verify schema DDL.

## Transactions, downgrade, and recovery

PostgreSQL supports transactional DDL for many common operations; Alembic runs the default revision body inside transaction boundaries. This means a normal transactional revision failure can roll back its DDL and version update. It is not universal: migrations may use autocommit blocks or commands with transaction restrictions. PostgreSQL's `CREATE INDEX CONCURRENTLY`, for example, cannot run inside a transaction block. Such a migration must explicitly select Alembic's autocommit behavior, document the intermediate states and recovery steps, and be tested on realistic data before production.

Three actions are distinct:

- **Transaction rollback:** PostgreSQL/Alembic aborts uncommitted transactional work when a migration fails.
- **Downgrade:** a new execution of a migration's explicit reverse function. It may be unsafe or lossy; dropping a column cannot restore the values it contained.
- **Forward repair or restore:** a new corrective revision is often safer than a downgrade. Backups/PITR and tested restore are required to recover lost data and are not implemented by this stage.

Never promise a rollback just because a `downgrade()` function exists. Destructive/data-transforming migrations require a reviewed compatibility and recovery plan, pre-change backup/restore validation appropriate to the environment, and explicit approval by the database owner. This stage does not prescribe production RPO/RTO or provision backups; those remain data lifecycle/operations work.

The initial namespace downgrade uses PostgreSQL's non-CASCADE `DROP SCHEMA`, so it refuses to delete objects that remain in `waxprep`. That fail-closed behavior avoids cascading deletion. It is not a general data-recovery strategy.

## Explicit exclusions

The migration stream includes Stage 25 identity, Stage 27 object metadata, Stage 33 history, Stage 33B assertions/links and additive durable-run/outbox/entity state (`33d000000000` after Stage 37), Stage 34 index, Stage 35 Notebook, Stage 36 knowledge claims, Stage 37 retrieval projections, Stage 38 pgvector representations (`38a000000000`), transactional Notebook indexing handoff (`38b000000000`), immutable embedding-profile manifests (`38c000000000`), the revision-cascade repair (`38d000000000`), the Stage 27 available-object constraint repair (`38e000000000`), and nullable assistant response completion metadata (`39a000000000`, with legacy status preserved as unknown). Stage 26 added no production role provisioning. Protected tables use forced RLS and transaction-local principal/tenant scope; restricted-role PostgreSQL 18/19 integration is required for these adapters. Stage 38 CI uses pgvector-enabled service images because ordinary PostgreSQL images do not ship the extension. Production runtime role provisioning, real sources, student profiles, lifecycle policy and startup migrations remain unimplemented. Notebook archive/delete is not cross-store erasure. Stage 33B/38 technical processing foundations do not imply an authenticated producer or deployed production backfill.

## Primary sources

- [Alembic tutorial and migration environment](https://alembic.sqlalchemy.org/en/latest/tutorial.html)
- [Alembic autogenerate and its limitations](https://alembic.sqlalchemy.org/en/latest/autogenerate.html)
- [Alembic branch and merge management](https://alembic.sqlalchemy.org/en/latest/branches.html)
- [Alembic runtime and transaction behavior](https://alembic.sqlalchemy.org/en/latest/api/runtime.html)
- [Alembic command API](https://alembic.sqlalchemy.org/en/latest/api/commands.html)
- [Alembic package metadata and license](https://pypi.org/project/alembic/)
- [PostgreSQL 19 schemas and namespace security](https://www.postgresql.org/docs/19/ddl-schemas.html)
- [PostgreSQL 19 explicit locking, including advisory locks](https://www.postgresql.org/docs/19/explicit-locking.html)
- [PostgreSQL 19 `CREATE INDEX` and concurrent-build restrictions](https://www.postgresql.org/docs/19/sql-createindex.html)
- [PostgreSQL 19 constraints](https://www.postgresql.org/docs/19/ddl-constraints.html)

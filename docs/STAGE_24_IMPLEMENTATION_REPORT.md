# Stage 24 Implementation Report — Data Transactions

**Status:** Historical — current transaction policy is owned by [`DATA_TRANSACTIONS.md`](DATA_TRANSACTIONS.md).  
**Date:** 2026-12-03  
**Baseline:** `2927669114346ae43c11142747a195e01dee77db` (`main` at start)

## Scope and design

The brief describes ACID behavior using future student/lesson operations. The repo has PostgreSQL/SQLAlchemy connectivity, an empty `waxprep` schema, migrations and Stage 23 provider separation, but no product tables or persistence operations. To follow stage discipline and avoid speculative abstractions, this change adds a transaction context to the existing adapter and tests/docs only. It adds no product schema, repository, retry framework, isolation override, outbox, backup tooling or future-stage feature.

SQLAlchemy documentation supports `async_sessionmaker.begin()` for commit on successful exit, rollback on exception and session closure. PostgreSQL documents that default `READ COMMITTED` is not serializable, so the helper does not claim that guarantee or automatic retry safety.

## Changes

- `PostgresDatabase.transaction()` yields a fresh task-local session, commits on normal exit, rolls back and propagates exception/cancellation, and closes through SQLAlchemy's context manager.
- Unit tests cover commit, rollback, concurrent session separation, and pre-start rejection.
- PostgreSQL 18/19 live tests cover committed data, concurrent unique primary-key conflict, rollback and cleanup of a temporary test table.
- Updated transaction, boundary, README, test index and implementation documentation.

## Verification

- Baseline upstream commit: `2927669114346ae43c11142747a195e01dee77db`.
- Focused PostgreSQL adapter and live-test selection: **15 passed, 4 skipped**; skips require PostgreSQL 18/19 service URLs not available locally.
- Full `pytest tests/ -q`: **2,139 passed, 2 failed, 7 skipped, 9 xfailed**. Both failures are existing unrelated subprocess integration tests (`test_producer_and_independent_worker_communicate` cannot deliver over the test ZeroMQ worker; `test_entrypoint_binds_configured_host_and_port` cannot connect to its spawned local web server). The run nevertheless reported **100.00% line and branch coverage**. Do not treat this as a passing test suite.
- Ruff check/format, mypy (113 files), Import Linter (12 kept, 0 broken), documentation integrity (69 Markdown docs), workflow audit, lock check, dependency trust gate (zero findings) and `git diff --check`: passed.
- Full `make check` did not complete within the local execution window. Exact-head GitHub Actions PR run **47167180417** passed PostgreSQL 18/19 integration, full 100% coverage, static quality, all test-category jobs, exploration lanes, smoke test and independent CI acceptance for code commit `73962a6faeddf8a6cef1bc7f51c67e2fa48204a9`. This verifies the implementation commit; a documentation-only follow-up requires its own exact-head acceptance run.

## Limits

No application tables, domain conflict mapping, isolation tuning, automatic retries, outbox, backup/restore or crash durability proof. Actual invariants are added with their authorized domain schemas. No production performance or availability targets are claimed.

# Stage 27 Implementation Report — Object Metadata Control Plane

**Status:** Historical — partial control-plane implementation; provider selection and byte-plane remain gated  
**Date:** 2026-12-03  
**Base:** Stage 27 specification branch based on `effca4459a4c6fcaa89e9245b6e1d2f067aefd62`  
**Specification:** [`STAGE_27_OBJECT_STORAGE_SPEC.md`](STAGE_27_OBJECT_STORAGE_SPEC.md)

## Scope implemented in this slice

- Added provider-neutral `ObjectState`, `VerifiedObjectReceipt`, `ObjectRecord`, error types and narrow metadata/byte-provider protocols in `waxprep.storage`. The receipt is a value type, not a provider verifier. No content-category enum or byte parser is present.
- Added PostgreSQL `stored_objects` metadata with tenant, owner, creator, idempotency key, random provider key, pending/available state, generation, 64-bit byte size, full-object checksum labels/values, optional untrusted display/content-type hints, and timestamps. Object bytes are not in PostgreSQL.
- Added one Alembic migration after identity revision `25a000000000`. The metadata table has ENABLE+FORCE RLS, default row predicates for tenant and owner via the already-authorized transaction-local scope, ownership FKs, state-shape checks and private/idempotency indexes.
- Added `PostgresObjectMetadataRepository`: owner/tenant-scoped pending intent creation with idempotency, randomized storage keys, one-time finalization from a verified provider receipt, exact-receipt retry idempotency, conflict on changed finalization, and owner-only available metadata lookup.
- Added unit tests for value validation and repository branches; wired real PostgreSQL 18/19 RLS/role/idempotency/finalization tests into the existing migration integration path.
- Updated the migration and architecture/data-access documentation and README/test index to describe this accurately.

## Explicitly not implemented

No provider SDK or concrete byte-storage adapter, cloud bucket/account/credential, transfer capability URL, upload/download endpoint, public client flow, signed URL issuance, streaming implementation, multipart/resumable support, provider conformance test, provider provisioning, production role provisioning/grants, or provider-specific exact-generation verification is included. No provider was chosen because no account/host/region/data residency/volume/network/cost requirement was supplied; “S3-compatible” is not feature equivalence. `ObjectStorageProvider` is an extension contract, not an implemented capability. Do not claim Stage 27 complete or that objects can yet be uploaded/downloaded.

## Known trust boundary

`SecurityContext` still does not authenticate a principal. The repository's metadata methods assume a trusted internal caller. The custom GUC-backed RLS policy and app code are not a boundary against arbitrary SQL or a compromised application process. No public endpoint accepts user-provided principal IDs. The provider still must demonstrate that an expired/reused upload capability cannot change the exact bytes recorded as available.

## Verification run locally

- Ruff check/format passed across `src/`, `tests/` and migrations; mypy passed for `src/` and migrations (122 files); Import Linter passed (12 contracts kept, 0 broken); documentation integrity passed (75 Markdown files).
- 339 unit tests passed. The new provider-neutral storage values and PostgreSQL metadata repository achieved 100% line and branch coverage in a focused run (34 passed); architecture/storage/migration tests passed (47 passed).
- Alembic reports one head, `27a000000000`, parent `25a000000000`. Offline `upgrade head --sql` succeeded and includes the stored-object table, indexes, RLS enable/force and owner-scope policy.
- The two required live migration tests skip locally because no PostgreSQL service URL is configured here. This is not live database evidence.
- Exact-final-commit hosted PostgreSQL 18/19 tests, full 100% line/branch coverage, all required CI and independent acceptance remain required before merge. Provider conformance cannot pass until a real provider is selected and a safe integration environment is provisioned.

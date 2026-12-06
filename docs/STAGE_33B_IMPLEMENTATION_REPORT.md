# Stage 33B completion implementation report

**Status:** Review — non-authoritative completion report; hosted coverage acceptance remains blocked  
**Scope:** Source-versioned evidence/provenance, bounded durable processing, transactional outbox/Stage 19 seam, Stage 37 candidate reuse, entity-match data groundwork, bounded graph paths, lifecycle dependency contract, evaluation and documentation.  
**Not a production activation:** No authenticated source producer, live student data, configured source-owner registry, approved model route, production broker, Stage 28 policy, or Stage 38 capability is deployed.

## Delivered

- Added the authoritative `docs/STAGE_33B_SPECIFICATION.md` and reconciled current relationship-discovery, roadmap-status, README, architecture-boundary, Stage 34 and migration documentation.
- Added source revision identity, owner resolution and SHA-256 verification; evidence quotes with half-open source-revision offsets, including exact-offset handling for repeated quotes; execution/prompt/schema provenance; semantic support outcomes; explicit ambiguity/unassessed states; uncalibrated-only confidence; and optional valid-time fields.
- The model-backed processor sends extraction, cross-source comparison and evidence assessment through the existing `generate_text` model-adapter port. The selected `AdapterSelection.model` is used; no deterministic keyword or overlap heuristic substitutes for semantic reasoning. Reusing one configured model profile for extraction and assessment is explicitly **not** independent verification.
- Added durable run, idempotency, expiring claim lease, persisted extraction, comparison batch identity, checkpoint/cursor, bounded invocation work, explicit partial/failure/cancellation and controlled publication. The previous synchronous API is capped at 10 comparison pages by default (hard max 100) and refuses to claim a complete scan past its budget.
- Fixed expired outbox lease recovery: a dispatcher can reclaim an expired `leased` event without a manual status reset. Added a hosted integration scenario for a crash after claim and before submit.
- Fixed empty-extraction handling: a valid empty result transitions directly to ready-to-publish and can be published with zero assertions, links and comparison batches.
- Excluded assertions from the current source before the semantic comparison call, in addition to persistence-layer validation.
- Added PostgreSQL persistence for durable runs, batches and provenance; Stage 19 typed job contributor; tenant-scoped outbox/dispatcher contract; and same-transaction source-event insertion that emits references/digests, not source text.
- Added a Stage 37 lexical candidate adapter and provider-neutral candidate union. It preserves provider/rank provenance, combines ordinal ranks without comparing raw scores, resolves candidate IDs through the source-owner repository, and marks provider/owner-resolution failures partial. Stage 38 remains future work.
- Added anchored entity-mention and possible-match contracts/tables **only**. No mention extractor, match generator or end-to-end entity-matching persistence pipeline is implemented; no identity or concept is merged.
- Added an owner-scoped PostgreSQL adjacency adapter and bounded multi-hop path capability. Stage 34 currently registers selected read capabilities, not this multi-hop graph traversal, lifecycle dependency enumeration or entity-match groundwork.
- Added lifecycle dependency enumeration and independent-verifier ports without making retention, deletion, correction, legal-erasure, calibration or truth decisions.
- Added additive Alembic revision `33d000000000` following Stage 37 (`37a000000000`) with forced owner-scoped RLS and composite scope FKs for new tables.

## Validation

- After the lease-fencing follow-up, local Ruff lint/format, strict mypy, import-boundary contracts, documentation integrity and offline Alembic upgrade/downgrade SQL generation: passed.
- After the review fixes and lease-fencing change, focused local Stage 33B, migration-graph, lifecycle and static-task-ownership tests: **89 passed**.
- Broad local suite: **2,412 passed, 7 skipped, 2 deselected, 9 xfailed**, with sandbox-only exclusions.
- Prior hosted full-coverage result was **97.10% versus the required 100%** (2,605 passed, 1 skipped, 9 xfailed); coverage and independent acceptance did not pass on that earlier head. The review-fix and fencing changes require fresh exact-head PostgreSQL 18/19, static, exploration, full-coverage and independent-acceptance checks before merge.

## Known remaining hardening and gates

- Durable run leases now renew during long calls; a fresh UUID fencing token is checked for extraction, batch writes and publication, and workers stop if the token is lost. PostgreSQL 18/19 restricted-role integration must still verify renewal/reclaim and stale-token rejection on the hosted exact head before acceptance.
- Hosted full-suite coverage must meet the repository's 100% line and branch gate and independent evidence acceptance must pass on the exact final head.
- Human-adjudicated extraction, relationship, entity, temporal and abstention examples; representative quality/performance measurements and any confidence calibration remain external.
- Approved Stage 25/26 authentication, trusted source producers/resolvers, production broker/model route, Stage 32 route-aware token budgeting, Stage 28 lifecycle policy and authorized downstream propagation remain external.
- Stage 38 semantic retrieval and filtered approximate-index recall; eventual Stage 39 typed consumer integration; and Phoenix privacy approval/deployment remain external.

These gates prevent claims of real-student production readiness or measured semantic quality. PR #68 Stage 37 remains merged. PR #69 must remain open until correctness fixes, exact-head hosted tests, full coverage and independent acceptance all pass; no merge should occur while a required gate fails.

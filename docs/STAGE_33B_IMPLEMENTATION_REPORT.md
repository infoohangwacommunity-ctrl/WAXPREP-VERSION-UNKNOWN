# Stage 33B completion implementation report

**Status:** Review — non-authoritative completion report; hosted checks pending  
**Scope:** Source-versioned evidence/provenance, bounded durable processing, transactional outbox/Stage 19 seam, Stage 37 candidate reuse, owner-scoped entity-match candidates, bounded graph paths, lifecycle dependency contract, evaluation and documentation.  
**Not a production activation:** No authenticated source producer, live student data, configured source-owner registry, approved model route, production broker, Stage 28 policy, or Stage 38 capability is deployed.

## Delivered

- Added the authoritative `docs/STAGE_33B_SPECIFICATION.md` and reconciled current `RELATIONSHIP_DISCOVERY.md`, roadmap status references, README, architecture boundaries, Stage 34 and migration documentation. The Stage 33B proposal-only wording is superseded by an explicit current scope and honest external gates.
- Added source revision identity, owner resolution and SHA-256 verification; evidence quotes with half-open source-revision offsets; execution/prompt/schema provenance; semantic support outcomes; explicit ambiguity/unassessed states; uncalibrated-only confidence; and optional valid-time fields. The model-backed processor sends extraction, cross-source comparison and evidence assessment through the existing `generate_text` model-adapter port, so `AdapterSelection.model` may be the configured real gateway API route; there is no keyword/deterministic semantic substitute. Reusing one configured profile for extraction and support assessment is explicitly **not** called independent verification.
- Added durable run, idempotency, claim lease, persisted extraction stage, comparison batch identity, checkpoint/cursor, bounded invocation work, explicit partial/failure/cancellation and controlled publication. The previous synchronous API is now capped at 10 comparison pages by default (hard max 100) and refuses to claim a complete scan past its budget.
- Added PostgreSQL persistence for durable runs, batches and provenance; Stage 19 typed job contributor; a tenant-scoped leased outbox and dispatcher contract; and a same-transaction source-event insertion helper that sends references/digests, never source text. Production event producers and broker setup remain intentionally unwired.
- Added a Stage 37 lexical candidate adapter and a provider-neutral multi-stage candidate union contract that preserves provider/rank provenance, combines ordinal ranks without comparing raw scores, resolves every result through its source owner, and marks provider/owner-resolution failures partial. Stage 38 remains a future semantic provider; no embedding/vector dependency was added.
- Added anchored entity-mention and unaccepted entity-match contracts/tables. No identity or concept is merged and no Stage 25 identity decision is made.
- Added a PostgreSQL owner-scoped adjacency adapter and bounded multi-hop breadth-first path capability with direction/type/source filters, cycle detection, path-edge provenance, and work/depth/fanout/result ceilings. Paths do not become new transitive facts.
- Added lifecycle dependency and independent verifier ports without making retention, deletion, correction, legal-erasure, calibration or truth decisions. Added Brier, ECE and selective precision/recall utilities for human-reviewed data only.
- Added additive Alembic revision `33d000000000` following Stage 37 (`37a000000000`) and forced owner-scoped RLS/composite scope FKs for new tables.

## Validation

- Local Ruff lint and formatting: passed.
- Strict mypy over source and migrations: passed.
- Focused Stage 33B/retrieval/context tests: **169 passed**.
- New Stage 33B infrastructure tests: **20 passed**, including resumable budgeted run, source digest/span integrity, owner scope, path/cycle/budget behavior and calibration metrics.
- Offline Alembic SQL generation through `33d000000000`: passed.
- Full local suite and hosted PostgreSQL 18/19 migration/owner-RLS acceptance are pending for the exact PR head. No full-suite or hosted claim is made until these complete.

## Research and architecture decisions

Primary-source review covered W3C PROV-O, PostgreSQL recursive queries and RLS, Temporal durable-execution semantics, pgvector filtering/approximate recall, Phoenix's OpenTelemetry/OpenInference evaluation functions, plus the team-provided Graphiti/Context7/LongMemEval/LoCoMo references. PostgreSQL stays authoritative; PROV-O is a relational design guide, not an RDF runtime. PostgreSQL bounded adjacency is used before considering recursive SQL or external graph products. Taskiq/Stage 19 is the integration seam; Temporal is not adopted without measured need. Phoenix is an opt-in synthetic/redacted development/evaluation tool only. Graphify/Context7 are engineering-time tools; no MCP runtime dependency is added.

## Genuine remaining gates

- Hosted full-suite, schema metadata check, PostgreSQL 18/19 restricted-role migration/run/outbox/graph integration and all blocking static analysis at the final head.
- Human-adjudicated extraction, relationship, entity, temporal and abstention examples; representative quality/performance measurements and any confidence calibration.
- Approved Stage 25/26 authentication and trusted source producers/resolvers; production broker/model route; Stage 32 route-aware token budgeting.
- Stage 28 retention/correction/deletion/erasure policy and authorized downstream propagation.
- Stage 38 semantic retrieval and filtered approximate-index recall; eventual Stage 39 typed consumer integration.
- Phoenix privacy approval and operational deployment.

These do not prevent the technical foundation from being ready for team review, but they do prevent claims of real-student production readiness or measured semantic quality. PR #68 Stage 37 remains merged; this Stage 33B PR will be left open and unmerged for review.

# Stage 33B — Relationship Discovery Implementation Report

**Status:** Review — non-authoritative; exact-head hosted acceptance required  
**Implementation date:** 2026-12-05  
**Base:** canonical `main` `f5635432fc4b9280222d7a36af4408ba8c0d8027`

## Scope implemented

Stage 33B adds a first WaxPrep-owned cross-domain relationship-candidate layer, informed by independent official-source research across Graphiti, Cognee, LightRAG, Microsoft GraphRAG and Neo4j GraphRAG. It does not install or wrap those frameworks. Because the five candidate projects substantially overlap in graph extraction, databases, embeddings and search, combining all five would create competing subsystems rather than independent quality checks. `docs/RELATIONSHIP_DISCOVERY.md` records the comparison, official citations, integration choice and stage boundaries.

The implementation includes:

- Generic, immutable non-streaming model text request/response values with distinct system instructions and source input. The existing gateway adapter implements this additional operation using its current configured route/client; the Teacher-specific request/response contract remains unchanged.
- A provider-neutral source-reference, open-vocabulary relationship-candidate, extraction-run, assertion-page and repository contract.
- Model-assisted extraction with untrusted-source instructions, typed response validation, a 50-candidate bound, rejection of incomplete/malformed output, and a strict exact-verbatim source-evidence check. Confidence is explicitly uncalibrated model self-assessment, not probability or truth.
- Owner/tenant-scoped PostgreSQL discovery-run and candidate assertion tables, with composite scope foreign keys, checks, lookup indexes, forced RLS, atomic batch save using one bounded multi-row assertion insert, and bounded exact case-folded mention lookup.
- Restricted-role live PostgreSQL coverage for RLS, source evidence/persistence, matching across independently sourced candidate rows, and same-tenant/different-owner and cross-tenant denial.
- Updated central migration graph, architecture dependency contract, docs authority/index, data/security/lifecycle/transaction/README/test references, and the live `the task` to record the user's Stage 33B research/implementation authorization.

## Deliberate limits

- The layer stores source references and evidence snippets, not a duplicate full source document or conversation.
- Candidate assertions are not validated or canonical facts. Contradictions can coexist; model score does not establish a probability; exact substring proves quotation only, not semantic support.
- Exact case-folded mention matching can retrieve repeated labels but does not establish entity identity, merge records, or perform fuzzy/semantic search.
- No graph database, graph framework, vector store, embedding service, search subsystem, community detection, knowledge ontology, automatic entity resolver, graph traversal, corrections, conflict adjudicator, evaluation framework, semantic ranking, or generic RAG stack was added.
- No source producer, composition caller, worker job, authenticated endpoint, student data, configured gateway, production model call, or production deployment exists.
- Stage 34 CI, Stage 35 Notebook, Stage 36 canonical knowledge, Stage 37 general retrieval, Stage 38 embeddings, Teacher/Judge/channels and lifecycle decisions remain outside scope.
- No retention/deletion policy, retry/idempotency guarantee, outbox, source synchronization or derived-copy cascade is established. A repeated input creates another discovery run by design; lifecycle semantics await the owning stage and real producer.

## Local verification actually completed

- Focused tests: **64 passed** across Stage 33B unit tests, model-gateway adapter tests, migration metadata/lock tests and the existing model-interaction contract tests.
- Stage 33B unit suite: **7 passed**, **100% line and branch coverage** for `waxprep.relationship_discovery` and `waxprep.database.relationship_discovery` (211 statements, 82 branches).
- Ruff lint passed and changed Python files were Ruff-formatted.
- Strict mypy passed on the six new/changed production source modules.
- Alembic graph has one head `33b000000000`, parent `33a000000000`.
- Offline `upgrade head --sql` generated the full migration chain including both new tables, forced RLS on both, and the four owner-scoped SELECT/INSERT policies.
- `scripts/check_documentation.py` passed for **86 Markdown files**, verifying local links, docs-index completeness and status/role metadata.
- No local PostgreSQL service URL was available, so live PostgreSQL 18/19 integration was not run in the implementation workspace. It is required hosted acceptance evidence; offline SQL is not an integration pass.

## Acceptance record

The first hosted PostgreSQL 18/19 run found a test-fixture expectation that treated exact lexical lookup as if it plural-normalized `neuron` to `neurons`. That expectation was incorrect for the deliberately exact contract; follow-up commit `a35864bbf6ea01cdad92ff44abe9003cb2ab3cee` changed the test to provide both exact mentions. The initial independent evidence run also reported the new-branch all-zero base-SHA limitation on the first push; after the PR established its base, follow-up evidence used the real base.

**Verified hosted result for code head `a35864bbf6ea01cdad92ff44abe9003cb2ab3cee` on PR #63: 39/39 check runs succeeded.** This includes PostgreSQL 18/19 integration (`145667158542`), the full 100% coverage gate (`145667158521`), and independent CI Acceptance (`145667678542`) in workflow [47517782747](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/actions/runs/47517782747). A second fresh workflow on the same exact head also passed all 39 checks, PostgreSQL integration (`145667157929`), coverage (`145667157813`) and independent acceptance (`145667581867`) in [47517788562](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/actions/runs/47517788562). This verifies code head `a35864…`; a later report-only commit still requires its own exact-head check run before merge. No production database or student data has been touched.

# Stage 33B Follow-up — Model-Mediated Cross-Source Links

**Status:** Historical — non-authoritative record of an earlier implementation slice; superseded by `STAGE_33B_SPECIFICATION.md`  
**Date:** 2026-12-05  
**Base:** canonical `main` `aae80b6b03d1bff2f8f2b42f8b7387513f235149`

## Authorization and purpose

After reviewing merged Stage 33B, the user explicitly approved implementing cross-source meaning-based relationship links now and explicitly prohibited keyword matching. This follow-up records that authorization in the live repository task. It extends the existing candidate/provenance layer; it does not replace PR #63 or claim that the original large-system vision is complete.

## Implemented in this draft

- After model extraction for an explicitly supplied source, fetch at most 20 recent assertions from a different source in the same principal/tenant scope. The query runs in an authorized PostgreSQL transaction with explicit owner/tenant predicates and forced RLS.
- Ask the existing generic model-text adapter to compare assertion meaning and evidence, using open natural-language descriptions. No keyword dictionary, fixed vocabulary, exact-mention match, embedding, vector store, graph framework or graph DB decides the link.
- Bound combined instructions and assertion input per comparison request to 100,000 characters and split new assertions into bounded packets without omitting the comparison set silently. If an assertion cannot be compared with any prior assertion inside the request bound, fail closed.
- Validate the returned payload and every pair of assertion IDs against the exact new/prior inputs shown to the model. Reject incomplete output, invented IDs, malformed links and more than 50 candidate links per source operation.
- Persist new assertions and proposed links in one authorized transaction. Migration `33c000000000` adds owner-scoped `relationship_cross_source_links` with composite FKs to both endpoint assertions, checks, indexes and forced RLS. Add bounded one-hop reads returning both source-backed assertions and their evidence.
- Preserve model confidence only as uncalibrated self-assessment. Link text is a model proposal; cited evidence supports the two underlying assertion records but does not independently prove their semantic relation.

## Explicit boundaries and remaining product gap

The source argument is still supplied to `RelationshipDiscoveryService.discover()` by an internal caller; **there is no authenticated producer, automatic conversation/document ingestion workflow, application composition caller, configured model endpoint or production student-data flow** in the repository. Thus this is a working model-mediated cross-source capability when invoked with suitable dependencies, but not yet application-wide automatic ingestion or a validated live-model production feature.

No entity resolution or merging, arbitrary graph traversal, general search, embeddings, vector backend, production ingestion queue, source authentication/authorization verifier, lifecycle/deletion propagation, retry/idempotency system, CI, Notebook, Stage 36 knowledge governance, Stage 37 search, or Stage 38 embeddings is implemented. Do not send real student data to an external model endpoint until its recipient, data-use/retention terms and privacy/security requirements are separately reviewed and approved. PostgreSQL RLS and `SecurityContext` enforce/express internal scope but do not authenticate a caller.

The five researched projects remain research references, not five bundled frameworks. This follow-up borrows the general idea of comparing sourced assertions while avoiding duplicated extraction/storage/retrieval stacks. It does not claim feature parity with Graphiti, Cognee, LightRAG, Microsoft GraphRAG or Neo4j GraphRAG.

## Verification recorded so far

- Related focused tests: **43 passed** across relationship discovery, the cross-source PostgreSQL adapter, migration lock/metadata and the model interaction contract. The complete local unit + contract folders reported **736 passed, 1 failed**: the unrelated mutation-pilot test invokes `git init`, but this sandbox has no `git` executable; hosted CI is required to verify that check.
- The two production modules `waxprep.relationship_discovery` and `waxprep.database.relationship_discovery` currently have **100% line and branch coverage** in their focused unit tests (439 statements, 200 branches combined).
- Ruff lint/format passed for the changed Python files; strict mypy passed for the four changed production/migration modules.
- All 12 active Import Linter contracts passed; the documentation integrity check passed across 87 Markdown files, including this report.
- Alembic has one head `33c000000000`, parent `33b000000000`. Offline SQL includes the new table, forced RLS, scoped policies and endpoint ownership constraints.
- A local PostgreSQL service was unavailable. Hosted code head `3ec6b73ee85b17df412f596c3842f5ca2d81015d` passed PostgreSQL 18/19 integration, full coverage, blocking quality, Pyright, Vulture and repository-wide exploration. One initial independent-acceptance job rejected that workflow's all-zero exploration base SHA; a second workflow compared against canonical base `aae80b6b03d1bff2f8f2b42f8b7387513f235149` and returned **ACCEPTED** (job `145703159078`, workflow [47529265445](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/actions/runs/47529265445)). The initial rejection is retained as a distinct result. Fresh exact-head evidence after this report-only follow-up remains necessary before merge.
- No live model endpoint has been exercised; hosted tests use deterministic mocks. No production data or endpoint has been used.

Do not report this follow-up as merged or production-ready until fresh exact-head checks pass.

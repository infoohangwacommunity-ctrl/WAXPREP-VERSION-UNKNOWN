# Documentation Index

**Status:** Active — documentation index
**Owner:** Navigation only. Each entry links to the document that owns the subject.

Start here. Every active document under `docs/` is listed, with one sentence of
purpose and its role. If a document is not in this index, it is either missing or
should be added.

Roles: **Authoritative** — owns the subject. **Procedural** — how to do
something. **Historical** — records a past state. **Archived** — superseded, not
current guidance. **Review** — independent assessment or discussion, not authority.
Every indexed document also carries header status metadata that agrees with its
role; the blocking documentation check verifies this mechanically.

---

## 1. Start here

| Document | Purpose | Role |
|---|---|---|
| [`README.md`](../README.md) | Project identity, verified current status, entry links | Authoritative (entry point) |
| [`AGENTS.md`](../AGENTS.md) | Repository-wide working agreement for developers and agents | Authoritative (working agreement) |
| [`docs/DOCUMENTATION_GOVERNANCE.md`](DOCUMENTATION_GOVERNANCE.md) | Documentation ownership, truth labels, update triggers, review policy | Authoritative (policy) |

## 2. Repository working agreement and governance

| Document | Purpose | Role |
|---|---|---|
| [`AGENTS.md`](../AGENTS.md) | Mandatory repository working agreement | Authoritative |
| [`docs/DOCUMENTATION_GOVERNANCE.md`](DOCUMENTATION_GOVERNANCE.md) | Documentation policy and authority map | Authoritative |
| [`docs/PR_REVIEW_CHECKLIST.md`](PR_REVIEW_CHECKLIST.md) | Operational pre-merge checklist | Procedural |

## 3. Architecture and subsystem contracts

| Document | Purpose | Role |
|---|---|---|
| [`docs/ARCHITECTURE_BOUNDARIES.md`](ARCHITECTURE_BOUNDARIES.md) | Package ownership, dependency direction, enforced Import Linter contracts | Authoritative |
| [`docs/DEPENDENCY_INJECTION_AND_COMPOSITION.md`](DEPENDENCY_INJECTION_AND_COMPOSITION.md) | Composition root, dependency graph and lifetime design | Authoritative |
| [`docs/MODEL_ADAPTER_ARCHITECTURE.md`](MODEL_ADAPTER_ARCHITECTURE.md) | Model-adapter composition boundary, optional Stage 31 gateway adapter, and exclusions from model catalogues/routing | Authoritative |
| [`docs/APPLICATION_LIFECYCLE.md`](APPLICATION_LIFECYCLE.md) | Lifecycle state machine and component orchestration design | Authoritative |
| [`docs/LIFECYCLE_OPERATIONS.md`](LIFECYCLE_OPERATIONS.md) | Runtime startup/shutdown behaviour and readiness transitions | Authoritative |
| [`docs/INTERNAL_COMMUNICATION_CONTRACTS.md`](INTERNAL_COMMUNICATION_CONTRACTS.md) | Typed contracts at subsystem boundaries | Authoritative |
| [`docs/CONTRACT_EVOLUTION.md`](CONTRACT_EVOLUTION.md) | Contract versioning and compatibility rules | Authoritative |
| [`docs/BACKGROUND_EXECUTION.md`](BACKGROUND_EXECUTION.md) | Job execution, worker mechanics, submission boundary | Authoritative |
| [`docs/SCHEDULING.md`](SCHEDULING.md) | Recurrence, occurrence identity, claims, leases, dispatch, delivery guarantee | Authoritative |
| [`docs/DATABASE_ARCHITECTURE.md`](DATABASE_ARCHITECTURE.md) | PostgreSQL technology decision, async connection runtime, lifecycle/composition boundary and data-stage boundaries | Authoritative |
| [`docs/DATABASE_MIGRATIONS.md`](DATABASE_MIGRATIONS.md) | Stage 22 schema ownership, Alembic migration/versioning procedure, transactional behavior and rollback/recovery limits | Authoritative |
| [`docs/DATA_ACCESS.md`](DATA_ACCESS.md) | Stage 23–24 consumer-owned persistence contracts, database adapters, async session isolation and provider transaction scope | Authoritative |
| [`docs/DATA_TRANSACTIONS.md`](DATA_TRANSACTIONS.md) | Stage 24 transaction scope, isolation limits, ACID guarantees and integrity testing | Authoritative |
| [`docs/IDENTITY_AND_TENANCY.md`](IDENTITY_AND_TENANCY.md) | Stage 25 WAX IDs, principal/external identity, tenant ownership and membership authorization | Authoritative |
| [`docs/DATA_SECURITY_AND_PRIVACY.md`](DATA_SECURITY_AND_PRIVACY.md) | Stage 26 data inventory, authorization scope, PostgreSQL/RLS boundaries and privacy engineering | Authoritative |
| [`docs/DATA_LIFECYCLE_MANAGEMENT.md`](DATA_LIFECYCLE_MANAGEMENT.md) | Stage 28 lifecycle terminology, decision authority and future integration boundaries; no lifecycle policy or mechanism | Authoritative |
| [`docs/CONVERSATION_HISTORY.md`](CONVERSATION_HISTORY.md) | Stage 33 private original-text history, per-conversation ordering, durable append and bounded exact retrieval; no authentication or delivery integration | Authoritative |
| [`STAGE_33B_SPECIFICATION.md`](STAGE_33B_SPECIFICATION.md) | Reconciled authoritative purpose, source/provenance/security contracts, durable processing, graph/candidate interfaces, lifecycle boundaries and open gates | Authoritative |
| [`docs/RELATIONSHIP_DISCOVERY.md`](RELATIONSHIP_DISCOVERY.md) | Initial Stage 33B domain/service research and compatibility details; read with the newer completion specification | Historical |
| [`docs/STAGE_34_CONTEXT_INTELLIGENCE.md`](STAGE_34_CONTEXT_INTELLIGENCE.md) | Stage 34 investigation controller, source tools, cursor-bound continuation, evidence provenance and availability limits | Authoritative |
| [`docs/STAGE_35_STUDENT_NOTEBOOK.md`](STAGE_35_STUDENT_NOTEBOOK.md) | Stage 35 Notebook domain, provenance, owner-scoped revisions, CI-first reading, lifecycle and current implementation gaps | Authoritative |
| [`docs/STAGE_36_NOTEBOOK_KNOWLEDGE.md`](STAGE_36_NOTEBOOK_KNOWLEDGE.md) | Stage 36 Notebook-owned evidence-linked relationship claims, Stage 33B provenance seam, CI neighborhood read and explicit limitations | Authoritative |
| [`docs/SEARCH_RETRIEVAL.md`](SEARCH_RETRIEVAL.md) | Stage 37 retrieval contracts, exact/prefix/fuzzy search, structured and temporal filtering, historical ordering, four-source RRF federation, evaluation, observability and index operations | Authoritative |
| [`docs/STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md`](STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md) | Stage 38 provider-neutral embedding contracts, provider adapter seam, PostgreSQL/pgvector exact search, CI/Stage 37 integration, research findings and external acceptance gates | Authoritative |
| [`docs/STAGE_39_TEACHER.md`](STAGE_39_TEACHER.md) | Stage 39 internal Teacher, CI handoff, evaluation boundaries and production gates | Proposed |
| [`docs/ERROR_HANDLING.md`](ERROR_HANDLING.md) | Error taxonomy, retry semantics, failure classification | Authoritative |
| [`docs/OBSERVABILITY_AND_LOGGING.md`](OBSERVABILITY_AND_LOGGING.md) | Structured logging, telemetry and metrics | Authoritative |
| [`docs/SECURITY_AND_SECRETS.md`](SECURITY_AND_SECRETS.md) | Secret handling, gateway credential inventory, and security controls | Authoritative |
| [`contracts/README.md`](../contracts/README.md) | Contract schemas and generated artefacts | Authoritative |

## 4. Engineering standards and contributor workflow

| Document | Purpose | Role |
|---|---|---|
| [`docs/ENGINEERING-STANDARDS.md`](ENGINEERING-STANDARDS.md) | Canonical mandatory engineering rules | Authoritative |
| [`docs/CONTRIBUTING.md`](CONTRIBUTING.md) | Setup, branch, test and submission workflow | Procedural |

## Numbering: architecture stages versus assurance phases

WaxPrep uses distinct construction-stage and assurance-phase numbering.
**Stages 01–20** record the original engineering-foundation implementation
sequence. The construction roadmap's **Phase 3 (Data Foundation)** covers
Stages 21–28: PostgreSQL connection and migrations, provider-neutral data access,
transaction behavior, identity, security, object metadata and data-lifecycle
architecture. Those foundations by themselves did not implement product history.
**Phase 4 (Intelligence Infrastructure)** began with Stage 29's typed,
provider-neutral model-interaction boundary. Stage 31 adds an opt-in gateway
adapter; the default remains deterministic fake, and there is no configured live
inference service. Stage 33 provides private conversation history; Stage 33B provides sourced assertions, bounded synchronous compatibility discovery, source-versioned durable runs, transactional outbox/worker contracts, evidence assessments, Stage 37 candidate reuse, entity-match candidates and bounded multi-hop provenance paths. Its canonical purpose and external gates are in [`STAGE_33B_SPECIFICATION.md`](STAGE_33B_SPECIFICATION.md). Stage 34 composes a Notebook-first bounded investigator with
scope-bound continuation and read-only sources. Stage 35 adds an owner-scoped,
open-vocabulary Notebook with source-backed revisions, optimistic writes and
Notebook-specific archive/delete. Stage 36 adds Notebook-owned, evidence-linked,
open-vocabulary relationship claims and a bounded read-only CI neighborhood
capability; a cited candidate is not canonical truth. Stage 37 adds owner-scoped
PostgreSQL lexical/fuzzy-lexical federation across conversations, Stage 33B
assertions, Notebook revisions and Stage 36 claims, with owner resolution and RRF.
Stage 38 now contributes a shared provider-neutral embedding/index/search capability and optional CI semantic/hybrid reads. See [`STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md`](STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md) for implementation, security and quality gates. These stages do not add
authenticated ingress, trusted production source population, a durable backfill
worker, or a production student-data flow; Stage 39 adds an internal Teacher and coordinator, not authenticated delivery. These remain internal foundations,
not a complete production memory product. See the [Stage 29 implementation report](STAGE_29_IMPLEMENTATION_REPORT.md),
[Stage 31 implementation report](STAGE_31_IMPLEMENTATION_REPORT.md), [Stage 33
implementation report](STAGE_33_IMPLEMENTATION_REPORT.md), [Stage 34
specification](STAGE_34_CONTEXT_INTELLIGENCE.md), and [Stage 35 specification](STAGE_35_STUDENT_NOTEBOOK.md)
for scope and limits. **Phases 1–10** are the separate behavioral-assurance and
CI programme, not construction stages. Phase plans and designs are indexed below
as historical records, while `tests/README.md` and CI policy documents describe
what currently runs.

## 5. Stage specifications and implementation reports

| Document | Purpose | Role |
|---|---|---|
| [`docs/STAGE_10_CI_SPECIFICATION.md`](STAGE_10_CI_SPECIFICATION.md) | Current deterministic acceptance and per-commit exploration policy (extended by Phase 10.1) | Authoritative |
| [`docs/STAGE_10_PHASE_10_REPORT.md`](STAGE_10_PHASE_10_REPORT.md) | Phase 10 continuous exploration CI implementation, research, evidence and limits | Historical |
| [`docs/STAGE_10_IMPLEMENTATION_REPORT.md`](STAGE_10_IMPLEMENTATION_REPORT.md) | Stage 10 implementation evidence | Historical |
| [`docs/STAGE_10_CORRECTION_REPORT.md`](STAGE_10_CORRECTION_REPORT.md) | Stage 10 correction record | Historical |
| [`docs/STAGE_11_CORRECTION_REPORT.md`](STAGE_11_CORRECTION_REPORT.md) | Stage 11 correction record (no separate Stage 11 implementation report exists; see Stages 12–15) | Historical |
| [`docs/STAGE_11_HARDENING_REPORT.md`](STAGE_11_HARDENING_REPORT.md) | Stage 11 hardening record | Historical |
| [`docs/STAGE_12_15_IMPLEMENTATION_REPORT.md`](STAGE_12_15_IMPLEMENTATION_REPORT.md) | Stages 12–15 implementation evidence | Historical |
| [`docs/STAGE_12_15_CORRECTION_REPORT.md`](STAGE_12_15_CORRECTION_REPORT.md) | Stages 12–15 correction record | Historical |
| [`docs/STAGE_16_IMPLEMENTATION_REPORT.md`](STAGE_16_IMPLEMENTATION_REPORT.md) | Stage 16 lifecycle implementation evidence | Historical |
| [`docs/STAGE_17_IMPLEMENTATION_REPORT.md`](STAGE_17_IMPLEMENTATION_REPORT.md) | Stage 17 implementation evidence | Historical |
| [`docs/STAGE_18_IMPLEMENTATION_REPORT.md`](STAGE_18_IMPLEMENTATION_REPORT.md) | Stage 18 composition implementation evidence | Historical |
| [`docs/STAGE_19_IMPLEMENTATION_REPORT.md`](STAGE_19_IMPLEMENTATION_REPORT.md) | Stage 19 background execution evidence | Historical |
| [`docs/STAGE_20_IMPLEMENTATION_REPORT.md`](STAGE_20_IMPLEMENTATION_REPORT.md) | Stage 20 scheduling implementation evidence | Historical |
| [`docs/STAGE_21_IMPLEMENTATION_REPORT.md`](STAGE_21_IMPLEMENTATION_REPORT.md) | Stage 21 PostgreSQL connection foundation: shipped scope, verification, and explicit limits | Historical |
| [`docs/STAGE_22_IMPLEMENTATION_REPORT.md`](STAGE_22_IMPLEMENTATION_REPORT.md) | Stage 22 migration management implementation, verification, and deferred data capabilities | Historical |
| [`docs/STAGE_23_IMPLEMENTATION_REPORT.md`](STAGE_23_IMPLEMENTATION_REPORT.md) | Stage 23 data-access boundary decisions, enforced architecture, verification and deferred product persistence | Historical |
| [`docs/STAGE_24_IMPLEMENTATION_REPORT.md`](STAGE_24_IMPLEMENTATION_REPORT.md) | Stage 24 transaction-scope implementation, verification and explicit limits | Historical |
| [`docs/STAGE_25_IMPLEMENTATION_REPORT.md`](STAGE_25_IMPLEMENTATION_REPORT.md) | Stage 25 identity and tenant ownership implementation, verification and limits | Historical |
| [`docs/STAGE_26_IMPLEMENTATION_REPORT.md`](STAGE_26_IMPLEMENTATION_REPORT.md) | Stage 26 security/privacy scope, code, tests and explicit limits | Historical |
| [`docs/STAGE_27_IMPLEMENTATION_REPORT.md`](STAGE_27_IMPLEMENTATION_REPORT.md) | Stage 27 object-metadata control-plane slice, verification and deferred provider implementation | Historical |
| [`STAGE_29_MODEL_GATEWAY_SPECIFICATION.md`](STAGE_29_MODEL_GATEWAY_SPECIFICATION.md) | Approved Stage 29 implementation specification; Stage 29 scope only, with successor-stage assumptions superseded by the model-adapter decision | Authoritative |
| [`STAGE_29_IMPLEMENTATION_REPORT.md`](STAGE_29_IMPLEMENTATION_REPORT.md) | Stage 29 typed model invocation boundary implementation evidence, verification and explicit limitations | Historical |
| [`STAGE_31_IMPLEMENTATION_REPORT.md`](STAGE_31_IMPLEMENTATION_REPORT.md) | Stage 31 optional provider-neutral gateway adapter scope, verification, configuration, and remaining deployment/privacy gates | Review |
| [`STAGE_33_IMPLEMENTATION_REPORT.md`](STAGE_33_IMPLEMENTATION_REPORT.md) | Stage 33 private conversation-history persistence implementation, verification and explicit limits | Review |
| [`STAGE_33B_IMPLEMENTATION_REPORT.md`](STAGE_33B_IMPLEMENTATION_REPORT.md) | Stage 33B completion PR scope, verification evidence and remaining external gates | Review |
| [`STAGE_33B_SEMANTIC_LINKS_REPORT.md`](STAGE_33B_SEMANTIC_LINKS_REPORT.md) | Earlier Stage 33B meaning-link implementation and compatibility history | Historical review |
| [`STAGE_37_IMPLEMENTATION_REPORT.md`](STAGE_37_IMPLEMENTATION_REPORT.md) | Historical Stage 37 implementation scope, hosted acceptance evidence and limits; current retrieval contract is in `SEARCH_RETRIEVAL.md` | Review |
| [`STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md`](STAGE_38_EMBEDDINGS_AND_SEMANTIC_RETRIEVAL.md) | Stage 38 provider-neutral embedding contracts, implementation scope, research, security and external acceptance gates | Authoritative |
| [`docs/STAGE_27_OBJECT_STORAGE_SPEC.md`](STAGE_27_OBJECT_STORAGE_SPEC.md) | Approved Stage 27 provider-neutral scope, object ownership, transfer safety, recovery and provider-selection gates | Authoritative |
| [`docs/PHASE_6_MUTATION_TESTING_PILOT.md`](PHASE_6_MUTATION_TESTING_PILOT.md) | Historical mutmut pilot evidence and command; the reviewed target now runs in required Phase 10 CI lanes | Historical |
| [`docs/PHASE_8_FUZZING_PILOT.md`](PHASE_8_FUZZING_PILOT.md) | Historical Atheris pilot evidence and command; reviewed targets now run in required Phase 10 CI lanes | Historical |
| [`docs/PHASE_9_EXPLORATION_ORCHESTRATION.md`](PHASE_9_EXPLORATION_ORCHESTRATION.md) | Shared exploration contract, reviewed target capabilities, engine registry and commands; CI acceptance is defined in the Phase 10 policy | Procedural |

Implementation reports record what shipped and what was corrected. They are not
current design authority; for current behaviour link to the subsystem document
in section 3.

## 6. Testing, quality gate, CI and security

| Document | Purpose | Role |
|---|---|---|
| [`tests/README.md`](../tests/README.md) | Test directory layout, CI matrix categories, coverage semantics | Authoritative |
| [`docs/COMPOSITION_TESTING.md`](COMPOSITION_TESTING.md) | Composition testing approach | Procedural |
| [`docs/CONTRACT_TESTING.md`](CONTRACT_TESTING.md) | Contract testing approach | Procedural |
| [`docs/LIFECYCLE_TESTING.md`](LIFECYCLE_TESTING.md) | Lifecycle testing approach | Procedural |
| [`docs/CI_ACCEPTANCE_POLICY.md`](CI_ACCEPTANCE_POLICY.md) | What "accepted" means and which evidence is required | Authoritative |
| [`docs/CI_OPERATIONS.md`](CI_OPERATIONS.md) | Operating and diagnosing the CI workflows | Procedural |
| [`docs/CI_SECURITY.md`](CI_SECURITY.md) | CI security controls and workflow hardening | Authoritative |
| [`docs/DETECTOR_SPECIFICATION.md`](DETECTOR_SPECIFICATION.md) | Coverage-gap detector specification | Historical |
| [`docs/security/DEPENDENCY_EXCEPTION_POLICY.md`](security/DEPENDENCY_EXCEPTION_POLICY.md) | Scoped dependency-vulnerability exceptions | Authoritative |
| [`docs/security/STAGE_09_DEPENDENCY_SECURITY.md`](security/STAGE_09_DEPENDENCY_SECURITY.md) | Stage 9 dependency-security record | Historical |

## 7. Changed-code analysis

| Document | Purpose | Role |
|---|---|---|
| [`docs/CHANGED_CODE_IMPACT.md`](CHANGED_CODE_IMPACT.md) | Changed-tree classification, Python dependency impact, completeness and limitations | Authoritative |

## 8. Configuration and environment setup

| Document | Purpose | Role |
|---|---|---|
| [`docs/CONFIGURATION_REFERENCE.md`](CONFIGURATION_REFERENCE.md) | Canonical catalogue of settings, defaults, types, secret classification and optional gateway settings | Authoritative |
| [`docs/ENVIRONMENT_SETUP.md`](ENVIRONMENT_SETUP.md) | How to supply values locally and in supported deployments | Procedural |

## 9. Operations and runbooks

| Document | Purpose | Role |
|---|---|---|
| [`docs/OPERATIONS_RUNBOOK.md`](OPERATIONS_RUNBOOK.md) | Operational diagnosis and response procedures | Procedural |

## 10. Implementation and correction reports

Correction reports (Stage 10, 11, 12–15) are listed with the stage reports in
section 5. They are historical evidence of defects found and their resolution.

## 11. Reviews and research

These records preserve independent assessments and discussion. They are
non-authoritative: confirm claims against accepted code, tests and executable
configuration before treating them as requirements.

| Document | Purpose | Role |
|---|---|---|
| [`docs/reviews/2026-12-03-documentation-integrity-audit.md`](reviews/2026-12-03-documentation-integrity-audit.md) | Initial documentation-integrity audit and recommendations; findings are validated and addressed in the current documentation work | Review (non-authoritative) |
| [`docs/reviews/2026-12-03-source-documentation-audit.md`](reviews/2026-12-03-source-documentation-audit.md) | Line-by-line review of 1,104 source docstrings/comments across 105 production modules, with per-file counts and corrections | Review (non-authoritative) |
| [`docs/reviews/2026-12-04-stage-29-model-gateway-research.md`](reviews/2026-12-04-stage-29-model-gateway-research.md) | Stage 29 Model Gateway research, repository findings, architecture recommendations and open decisions; does not approve implementation | Review (non-authoritative) |
| [`docs/reviews/2026-12-04-stage-31-provider-adapter-research.md`](reviews/2026-12-04-stage-31-provider-adapter-research.md) | Stage 31 repository and transport research with a draft implementation boundary; no provider selected and no code authorized | Review (non-authoritative) |
| [`docs/reviews/2026-12-12-stage-40-quality-judge-design-review.md`](reviews/2026-12-12-stage-40-quality-judge-design-review.md) | Independent Stage 40 Quality Judge design review, repository evidence, risks and proposed synthetic-only first slice; non-authoritative and not an implementation approval | Review (non-authoritative) |
| [`docs/reviews/2026-11-30-phase-3-and-phase-4-review.md`](reviews/2026-11-30-phase-3-and-phase-4-review.md) | Historical independent review of property-based and stateful testing | Review (non-authoritative) |

## 12. Plans and design records

The plans and designs below record work that is already implemented; they are
kept for traceability and are not pending instructions.

| Document | Purpose | Role |
|---|---|---|
| [`docs/superpowers/plans/2026-11-30-phase-3-property-based-testing.md`](superpowers/plans/2026-11-30-phase-3-property-based-testing.md) | Completed Phase 3 implementation plan | Historical |
| [`docs/superpowers/plans/2026-11-30-phase-4-stateful-testing.md`](superpowers/plans/2026-11-30-phase-4-stateful-testing.md) | Completed Phase 4 implementation plan | Historical |
| [`docs/superpowers/specs/2026-11-30-phase-3-property-based-testing-design.md`](superpowers/specs/2026-11-30-phase-3-property-based-testing-design.md) | Phase 3 design record; implementation is complete | Historical |
| [`docs/superpowers/specs/2026-11-30-phase-4-stateful-testing-design.md`](superpowers/specs/2026-11-30-phase-4-stateful-testing-design.md) | Phase 4 design record; implementation is complete | Historical |

## 13. Historical archive

Nothing in `docs/archive/` is current guidance.

| Document | Purpose | Role |
|---|---|---|
| [`docs/archive/IMPLEMENTATION_PLAN.md`](archive/IMPLEMENTATION_PLAN.md) | Original multi-stage plan | Archived |
| [`docs/archive/STAGE_01_02_SPEC.md`](archive/STAGE_01_02_SPEC.md) | Stages 1–2 specification | Archived |
| [`docs/archive/STAGE_03_ARCHITECTURE.md`](archive/STAGE_03_ARCHITECTURE.md) | Original Stage 3 architecture (superseded by `ARCHITECTURE_BOUNDARIES.md`) | Archived |
| [`docs/archive/STAGE03_BOUNDARIES.md`](archive/STAGE03_BOUNDARIES.md) | Stage 3 boundary notes (superseded by `ARCHITECTURE_BOUNDARIES.md`) | Archived |
| [`docs/archive/STAGE06_STATIC_ANALYSIS_RESEARCH.md`](archive/STAGE06_STATIC_ANALYSIS_RESEARCH.md) | Stage 6 static-analysis research | Archived |
| [`docs/archive/STAGE_07_STATIC_ANALYSIS.md`](archive/STAGE_07_STATIC_ANALYSIS.md) | Stage 7 static-analysis record | Archived |
| [`docs/archive/TEST_PLAN_STAGE_03.md`](archive/TEST_PLAN_STAGE_03.md) | Stage 3 test plan | Archived |
| [`docs/archive/FUNDATION_CORRECTION_REPORT.md`](archive/FUNDATION_CORRECTION_REPORT.md) | Early foundation correction record | Archived |
| [`docs/archive/INDEPENDENT_AUDIT_STAGE_01_07.md`](archive/INDEPENDENT_AUDIT_STAGE_01_07.md) | Independent audit of Stages 1–7 | Archived |

---

## Adding or moving a document

1. Choose the authority: check the map in
   [`DOCUMENTATION_GOVERNANCE.md`](DOCUMENTATION_GOVERNANCE.md#authority-map).
   If the subject already has an owner, update it — do not create a second
   document.
2. Add the entry here, in the section that matches its role.
3. Update every inbound link in the same pull request.
4. Give the new document a status line stating its role.

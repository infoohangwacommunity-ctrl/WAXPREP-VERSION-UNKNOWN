# Documentation Governance

**Status:** Active — authoritative policy
**Version:** 1.0
**Last updated:** 2026-11-29
**Owner:** Documentation policy, ownership, lifecycle and review

This document is the single authority for how documentation in WaxPrep is
owned, written, reviewed and retired. Every other document may reference it;
none may redefine it.

The repository-wide working agreement that summarises this policy for agents
lives in [`AGENTS.md`](../AGENTS.md). The index of all documents lives in
[`docs/README.md`](README.md).

---

## A. Documentation quality objective

Documentation must accurately describe current behaviour, supported contracts,
deliberate exclusions, and known limitations.

It must not present plans, placeholders, protocols, or extension points as
completed features. A protocol with no concrete implementation is a seam, not a
capability. A registry with no registered production implementation is
infrastructure, not a product feature.

The test is simple: **can a developer or coding agent read this document and
correctly predict what the code does?** If not, the document is wrong, however
well written it is.

---

## B. Truth labels

Every non-obvious capability claim must be resolvable to one of these labels.
Use the label explicitly when a reader could otherwise over-read the statement.

| Label | Meaning |
|---|---|
| **Implemented** | Present in the current code and verified by tests or execution. |
| **Supported** | An implemented capability with a defined, documented contract. |
| **Extension point** | A seam that accepts future implementations. Not itself proof that those implementations exist. |
| **Deferred** | Deliberately not implemented. Include the reason and, where useful, the trigger for reconsideration. |
| **Planned** | Approved future work. Not current functionality. |
| **Historical** | Describes an earlier state. Never current instruction. |

Avoid vague assurance unless evidence supports the exact claim. Do not write
"fully supported", "production-ready", "durable", "exactly once", "complete" or
"impossible" without naming the mechanism that makes it true — and if the
mechanism only holds within a bounded scope (for example, within one store
contract, or before a crash boundary), state that scope in the same sentence.

Worked example of the failure this prevents: a scheduling document claiming
duplicate dispatch is impossible, while the same document later acknowledges
that a crash between handoff and dispatch-recording causes resubmission. Both
statements cannot stand. The correct claim is at-least-once delivery, with
atomic claim preventing simultaneous *live* ownership.

---

## C. Documentation update triggers

A documentation-impact review is mandatory when a change affects any of:

- public or internal contracts;
- package ownership or dependency direction;
- startup, shutdown, readiness or lifecycle;
- configuration names, defaults, validation, precedence or secret handling;
- error semantics or retry behaviour;
- logging, telemetry or metrics;
- worker execution, scheduling, recurrence, claims, leases or dispatch;
- test layout, CI jobs, coverage semantics or acceptance evidence;
- commands, installation, supported Python version or dependencies;
- security controls or operational procedures;
- examples, diagrams, package trees or links.

The trigger is the *effect of the change*, not the size of the diff. A one-line
change to a readiness reason string is a documentation trigger because
operators diagnose with it.

---

## D. Same-PR policy

Relevant documentation changes belong in the same pull request as the
implementation, by default.

A separate documentation PR is acceptable only when the implementation is
already correct and the separation is explicitly approved. Do not merge known
misleading documentation with a promise to fix it later.

When a change deliberately corrects an earlier misleading statement, the
correction belongs in the same PR as the claim it invalidates.

---

## E. Source-code documentation rules

- **Module docstrings** describe the module's current responsibility and
  boundary. They are not a history of the stages that created it.
- **Class docstrings** describe the class's role, contract, invariants and
  meaningful lifecycle.
- **Function and method docstrings** explain non-obvious behaviour,
  input/output expectations, side effects, exceptions, concurrency or resource
  ownership.
- **Comments** explain *why* a non-obvious decision exists. They do not narrate
  obvious syntax, repeat the code, or record the diff.
- Remove or update comments that describe removed behaviour, old package
  ownership, obsolete stage scope, or a guarantee that no longer holds.
- Stage numbers may appear as historical context but must not make a historical
  implementation description look current. Prefer "the scheduling subsystem"
  over "Stage 20's scheduler" when describing present behaviour.
- Do not add noisy comments to every line. A redundant comment is a maintenance
  liability that will drift.

---

## F. Specifications versus implementation reports

These are different document types and must not be merged:

| Type | Records |
|---|---|
| Stage specification | Intended scope, contracts, boundaries, exclusions and acceptance criteria. |
| Implementation report | What actually shipped, evidence, deviations, defects found, corrections, deferred work and limitations. |
| Correction report | A historical defect and its resolution. |

Do not rewrite historical reports to erase the fact that a defect existed. That
destroys the only record of why the current design looks the way it does.

If an implementation report contains an obsolete design statement:

1. keep the historical narrative;
2. mark the obsolete statement clearly as superseded, inside a clearly labelled
   historical subsection;
3. correct the final-state summary so a reader who stops after the summary is
   not misled;
4. link to the authoritative current design document.

An implementation report is never a second current design authority. It links
to the subsystem design document for the current contract.

---

## G. Archive rules

- Preserve useful historical reports and research. They record decisions and
  rejected alternatives that are expensive to reconstruct.
- Clearly label archived or superseded material with a status line.
- Add a **Status** and **Superseded by** note where the successor is known.
- Do not link archived documents as primary current instructions.
- Do not delete an archive item until its unique historical value has been
  assessed and preserved elsewhere.

`docs/archive/` holds superseded material. Its index must state that nothing in
it is current guidance.

---

## H. Link and example rules

- Use repository-relative links for internal documents.
- Verify path case and filename exactly. Linux CI is case-sensitive.
- Do not link to an obsolete repository, fork or branch.
- Commands must be tested, or explicitly labelled illustrative.
- Configuration examples must match actual setting names and defaults.
- Code examples must compile, or be labelled pseudocode.
- Diagrams and package trees must match actual package ownership and dependency
  direction. A diagram that contradicts `.importlinter` is a defect.
- When you move or rename a document, update every inbound link in the same PR
  and update the index.

---

## I. Documentation review record

Every PR must contain a documentation-impact statement. The template is in
`.github/pull_request_template.md`.

A "no documentation change" answer must include a reason, not a blank checkbox
and not "N/A". Acceptable: "No docs affected — internal refactor with no
contract, configuration, lifecycle, CI or docstring change; verified by
searching `docs/` for the affected symbols."

Unacceptable: an unticked checklist with no explanation.

---

## J. Automated mechanical integrity check

`python scripts/check_documentation.py` is the repository's mechanical
Markdown integrity check. It runs as part of `make check` and the blocking GitHub
quality gate. It verifies that local Markdown link targets exist and that every
Markdown document under `docs/` (including archived and review records, except
the index itself) is registered in `docs/README.md` with a recognized role.
The repository inventory may therefore report `doc-link-check` for Markdown.

Every indexed document also needs a header `Status` label consistent with its
index role: active/supporting status for authoritative or procedural guidance,
Historical for historical records, Archived for archived material, and
non-authoritative for reviews. The check catches missing status metadata and
obvious role/status disagreement; reviewers still decide whether the label is
truthful.

The check is intentionally bounded: it does not fetch external URLs, validate
heading fragments, prove that prose agrees with implementation, or evaluate
whether a role is substantively correct. Human review remains responsible for
truthful architecture, status and guarantee claims. Do not describe this check
as semantic documentation verification.

---

## K. Conflict resolution

When two sources disagree, use the precedence order in `AGENTS.md` §B and
`docs/ARCHITECTURE_BOUNDARIES.md`, and resolve as follows:

1. Record the conflicting claims, with file and line.
2. Inspect current implementation, tests and executable configuration.
3. Determine the correct authority for that subject.
4. Fix every affected document — not only the one you happened to read first.
5. Add a regression check when the contradiction could recur (a test for a
   behavioural claim, a link check for a navigation claim).

Never silently choose whichever source is convenient. If the code is genuinely
ambiguous, record the ambiguity instead of inventing an architectural rule.

---

## Authority map

Each subject has one authoritative document. Others summarise and link; they do
not redefine.

| Subject | Authoritative document | Other documents' role |
|---|---|---|
| Project identity, current implementation summary, entry links | `README.md` | Entry point only; not the architecture manual |
| Repository-wide agent/developer working agreement | `AGENTS.md` | Loaded by contributors and coding agents |
| Documentation ownership, lifecycle, accuracy and review | `docs/DOCUMENTATION_GOVERNANCE.md` | Referenced by AGENTS, CONTRIBUTING, PR checklist |
| Mandatory engineering rules | `docs/ENGINEERING-STANDARDS.md` | CONTRIBUTING and checklist link to it |
| Package responsibilities and dependency direction | `docs/ARCHITECTURE_BOUNDARIES.md` | Other docs link; no competing diagrams |
| Setup, branch, test and submission workflow | `docs/CONTRIBUTING.md` | Workflow only; does not reproduce standards |
| PR verification | `docs/PR_REVIEW_CHECKLIST.md` | Short operational checklist |
| Test categories and CI execution | `tests/README.md` | Actual test layout and workflow behaviour |
| Runtime settings and environment variables | `docs/CONFIGURATION_REFERENCE.md` | Canonical settings catalogue |
| Local/deployment environment setup | `docs/ENVIRONMENT_SETUP.md` | Practical setup; links to the catalogue |
| Scheduling contract and current design | `docs/SCHEDULING.md` | Technical authority for the scheduler |
| Stage 33 conversation-history contract and current design | `docs/CONVERSATION_HISTORY.md` | Technical authority for original private history records and exact retrieval |
| Stage 33B relationship-discovery contract and current design | `docs/RELATIONSHIP_DISCOVERY.md` | Technical authority for model-derived source-linked relationship candidates and exact-mention lookup |
| Stage 36 Notebook knowledge relationships | `docs/STAGE_36_NOTEBOOK_KNOWLEDGE.md` | Technical authority for Notebook-owned source-specific relationship claims, independent evidence, bounded CI reads and explicit limits |
| Background execution contract and design | `docs/BACKGROUND_EXECUTION.md` | Technical authority for worker/job execution |
| Lifecycle and startup/shutdown behaviour | `docs/LIFECYCLE_OPERATIONS.md` | Technical authority for lifecycle operations |
| Operational diagnosis and response | `docs/OPERATIONS_RUNBOOK.md` | Procedures; links to the technical authorities |
| CI/security workflow controls | `docs/CI_SECURITY.md` + workflow YAML | Explains controls; YAML is executable implementation |
| Changed-tree classification and Python dependency impact | `docs/CHANGED_CODE_IMPACT.md` | Describes the Phase 5 CLI, report, limits and non-gating status |
| CI acceptance decision and evidence requirements | `docs/CI_ACCEPTANCE_POLICY.md` | Acceptance contract; separate from impact prioritization |
| Stage implementation evidence | `docs/STAGE_*_IMPLEMENTATION_REPORT.md` | Historical record of what shipped |
| Historical proposals and superseded decisions | `docs/archive/` | Historical context only; never current instruction |

### Precedence when documents disagree

1. Current accepted code and executable configuration — what currently runs.
2. Accepted architecture contracts and tests — enforced boundaries and
   behaviour.
3. The active technical design document — intended contract for that subsystem.
4. Engineering standards — cross-cutting development rules.
5. Contributor instructions — workflow.
6. README — high-level overview and links.
7. Implementation reports — historical implementation and verification.
8. Archived documents — superseded history.

This order is a conflict-resolution procedure, not permission to ignore a design
document because code appears to disagree. Identify the discrepancy, inspect the
accepted decisions and tests, then correct either the code or the document.

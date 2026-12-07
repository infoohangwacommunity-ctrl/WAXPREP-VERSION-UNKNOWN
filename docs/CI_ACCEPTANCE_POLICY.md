# CI Acceptance Policy

**Status:** Active — authoritative guidance.

The rule set that decides whether a commit is accepted. Implemented in
`src/waxprep/ci/acceptance.py`; enforced by the `ci-acceptance` job.

## 1. Definitions

- **Required job** — a job listed in `REQUIRED_JOBS`. Its success is necessary
  for acceptance. This includes `postgres-integration`, which exercises the async
  engine and session factory against live PostgreSQL 18 and 19 service containers.
- **Advisory job** — a job listed in `ADVISORY_JOBS`. Its outcome is reported
  but never changes the decision.
- **Evidence** — the JSON record a job writes to `ci-evidence/`, uploaded as an
  artifact.
- **Required report** — an artifact whose *contents* are validated: coverage
  XML, CycloneDX SBOM, changed-code exploration bundle, and repository-wide
  exploration bundle.
- **Acceptance** — a decision bound to one full commit SHA.

## 2. Decision table

| Situation | Decision |
| --- | --- |
| Every required job succeeded with evidence for this commit, reports valid | Accepted |
| A required job failed | Rejected |
| A required job was cancelled | Rejected |
| A required job was skipped | Rejected |
| A required job produced no evidence | Rejected |
| A required job's evidence names another commit or workflow run/attempt | Rejected |
| Acceptance has no exact workflow run ID/attempt to compare against | Rejected |
| Evidence is malformed or unreadable | Rejected |
| A record's job id does not match its file name | Rejected |
| A record's run identifier is not `<run id>` or `<run id>-<attempt>` | Rejected |
| A record's timestamp is not ISO 8601 with a timezone | Rejected |
| A record's exit code contradicts its status | Rejected |
| Duplicate evidence exists for a required job | Rejected |
| A required job is recorded as advisory | Rejected |
| The assessed commit is not a full 40-character SHA | Rejected |
| The checked-out revision differs from `github.sha` | Rejected |
| Coverage XML is missing, malformed, wrong root or `line-rate` below 1.0 | Rejected |
| Coverage XML has no `branch-rate`, or `branch-rate` below 1.0 | Rejected |
| Coverage XML's stated rate contradicts its own `covered`/`valid` counters | Rejected |
| Coverage XML lacks a named source-file class with a syntactically valid line | Rejected |
| Coverage XML lacks either line counter, has invalid/negative counters, or `lines-valid=0` | Rejected |
| Coverage XML lacks either branch counter, has invalid/negative counters, or `branches-valid=0` while branch policy is active | Rejected |
| A 100% rate results from rounding despite uncovered line or branch counters | Rejected |
| SBOM is missing, not CycloneDX, empty or has components without `purl` | Rejected |
| Either exploration lane is missing, stale, from another run/attempt, or malformed | Rejected |
| Exploration omits a registered target decision, invents a target/engine, or selects a zero-target pass | Rejected |
| Exploration campaign is incomplete, timed out, unsupported, invalid, or finds a reproducible defect | Rejected |
| Exploration budget, tool version, target identity, source inventory, run seed, or runtime differs from policy/evidence | Rejected |
| Exploration artifact path escapes its bundle, is a symlink, oversized, missing, tampered, or not referenced by the manifest | Rejected |
| Changed-code analysis is incomplete, stale, has unknown changed paths, or reports changed-line coverage as sufficient | Rejected |
| Repository-wide lane omits any currently supported engine/target pair | Rejected |
| Engine campaign completes its bounded budget with no findings and all evidence validates | Accepted, non-exhaustive |
| An advisory check executed and passed | Accepted, no warning |
| An advisory check executed and failed | Accepted, warning `failed` |
| An advisory job never reached its check (infrastructure failure) | Accepted, warning `infrastructure-failure` |
| An advisory job was skipped or cancelled | Accepted, warning `not-executed` / `cancelled` |
| An advisory job produced no evidence | Accepted, warning `missing` |
| An unrecognised job wrote evidence | Accepted, with a warning |

There is no override flag. A rejection is resolved by fixing the cause and
running again, never by editing the decision.

## 3. Blocking versus advisory

A check is blocking when its failure makes the software unacceptable. In
Stage 10:

- **Blocking:** workflow audit, environment preparation, ruff, ruff format,
  mypy (strict), import-linter, semgrep, supply-chain gate, detector (its
  blocking rules), the documentation links/index/status-role check, repository
  inventory, every test category, coverage at 100% of the measured scope (line
  **and** branch), smoke test, SBOM generation.
- **Advisory:** pyright (strict type check), vulture (dead code report).

A blocking check is never reclassified to advisory to obtain a green pipeline.
Pyright and vulture are advisory because the project already enforces strict
types with mypy and treats dead-code findings as review material; that decision
predates Stage 10 and is documented in `pyproject.toml`.

## 4. Evidence requirements

Per job record: job id, classification, status, commit, workflow run id and
attempt, timestamp, optional exit code, execution phase. Per assessment: coverage
XML, SBOM and two exploration bundles, validated by content. Exploration records
bind to the full source commit, exact workflow run/attempt, lane/policy version,
registered engine and version, target inventory, runtime, configured budget and
seed. For a newly-created push ref whose `before` SHA is all zeros, exploration
normalizes the comparison base to the pushed commit's first parent; the
exploration producers and acceptance verifier must all have that parent in their
checkout so they derive the same base. Each run retains both the orchestration report and engine-native report;
referenced corpora/finding inputs are copied once into bounded artifacts and
verified by path, size and SHA-256. The source inventory identity is the
immutable Git tree object ID and tracked-entry count for that commit, not the
mutable checkout index. Hashes prove byte identity, not truth of the underlying
measurement.

The changed-code lane records the impact report, selected and non-selected
registered pairs with reasons, the affected modules left outside the supported
target matrix, and the targeted campaign results. The repository lane must run
all current supported pairs. Its current policy is Mutmut 3.10.0 / `core-pure`
for 180 seconds, Atheris 3.1.0 / `cron-parser` and `contract-validation` for 30
seconds each. Changed-code Atheris campaigns use 15 seconds. Mutmut survivor
counts and Atheris findings are blocking and retained for review. Completion
means the configured budget ran; it is not exhaustive exploration. No result is
reused from another commit, workflow run or attempt.

The registered matrix is finite and reviewed: it is not a claim that every
changed component is explored. Targets outside that matrix are named in the
impact report's unexamined-module section; unknown paths or incomplete impact
analysis reject acceptance.

"Uploaded" is not "valid". The acceptance engine parses the XML and the SBOM and
rejects empty, truncated or structurally wrong files. Coverage XML uploads use
`if: always()` so a below-threshold pytest run still leaves its generated report
available for diagnosis; this preserves evidence and does not pass the gate.

## 4a. Repository inventory (Phase 2)

`python -m waxprep.ci.cli inventory` enumerates every **Git-tracked** file and
classifies it by a registration rule (not a hardcoded extension chain). A
tracked file that matches no rule and no explicitly reviewed disposition is
reported as `unclassified`, and a tracked generated artifact is reported as
`generated`; either makes the inventory **fail**. An unknown category is never
treated as safe. The report records the classifier version, policy version and
the exact commit it describes.

The inventory is a **classification** step: it records which verification
methods apply to a file; it does not itself execute them (the blocking gate
does). A method may only be recorded when this repository actually runs it.
Markdown files now receive `doc-link-check`: the blocking quality gate executes
`scripts/check_documentation.py`, which checks repository-local Markdown targets,
complete `docs/README.md` indexing, and status metadata against each indexed
role. This is a mechanical check only; external URLs, heading-fragment accuracy,
and semantic truth remain human-review responsibilities.

Standalone Python maintenance tools under `scripts/` are classified for syntax,
lint, type-check and test verification; they are not production coverage targets.
The corresponding tracked scripts must have focused tests just like the mutation
pilot runner.

A record is also checked internally, so that a malformed file can never be read
as success:

- the job id must match the record's file name;
- `workflow_run_id` must be numeric (`<run id>` or `<run id>-<attempt>`);
- `recorded_at` must be an ISO 8601 timestamp with a timezone;
- `exit_code` must agree with `status` (a `success` with a non-zero code, or a
  failure with code 0, is malformed).

`phase` records whether the status is the check's own outcome (`check`) or the
job failed before reaching it (`setup`). This is what lets advisory reporting
distinguish a failed check from an infrastructure failure.

## 5. Commit binding

- The acceptance job asserts `git rev-parse HEAD == github.sha` before deciding.
- Every record must contain the same SHA.
- A record from another commit rejects the assessment.

This prevents an older accepted run from being presented as evidence for a newer
commit.

## 6. Reporting

The decision is written twice: `ci-acceptance/acceptance.json` for machines and
the job summary for humans. Both list the commit, the decision, every observed
job status, every blocking failure and every advisory warning. The report also
has a dedicated advisory table that states, per advisory job, whether it
`passed`, `failed`, was `not-executed`, hit an `infrastructure-failure`, was
`cancelled`, or produced no evidence (`missing`) or evidence from another commit
(`stale-evidence`). An advisory result is always labelled non-blocking, and a
check that never ran is never described as having passed.

## 7. The workflow audit enforces the policy

The policy is only as strong as the definition that implements it, so
`src/waxprep/ci/workflows.py` checks the workflow structure against this
document. The audit fails when:

- an action reference is a mutable tag, a branch or a container image;
- least-privilege `permissions` are absent, or a required trigger is missing;
- a required, advisory or acceptance job is absent, or a job exists that is
  neither required nor advisory;
- the test matrix diverges from `TEST_CATEGORIES`;
- a job does not record evidence, records it for the wrong id, or records it
  under the wrong classification;
- a job does not upload its `ci-evidence-<job>` artifact, or uploads it from a
  directory other than `ci-evidence/`;
- the acceptance job does not download `ci-evidence-*` or a required report
  artifact;
- a required report is not produced by its declared job, or the acceptance job
  validates a file that is not that job's output;
- the acceptance job does not run with `if: always()`;
- the acceptance job does not depend on every required and advisory job;
- a job has no positive `timeout-minutes`.

The audit proves these structural properties. It cannot prove that GitHub
expressions evaluate as intended at run time; only the run's evidence can.

## 8. Changing the policy

Policy changes require:

1. an edit to `REQUIRED_JOBS`/`ADVISORY_JOBS` and any rule in
   `src/waxprep/ci/acceptance.py`;
2. matching workflow changes (`needs`, evidence steps);
3. regression tests that still prove skipped, cancelled, failed, missing and
   stale evidence are rejected;
4. a note in this document.

Adding a required job is always allowed. Removing one, or turning a blocking
check into an advisory one, needs an explicit justification in the pull request
and must not be done to make a failing pipeline pass.

### Coverage artifact limitation

The XML checks reject missing measurements and inconsistent root counters; a
named file and line, and a source hit for a positive covered count, are only
structural evidence. The validator does not bind
the coverage XML to the checkout, expected source-file inventory, measured
line entries, producing job, or run identity. An unrelated or fabricated file
can satisfy the structural check. The blocking coverage job separately runs
`pytest --cov=waxprep --cov-fail-under=100`; neither that job nor XML syntax
validation alone proves an adversarial artifact or full source scope is authentic.

The measured scope depends on coverage.py's source discovery and configured omit
rules, not simply every tracked `.py` file. An empty source file can appear as a
class with no executable lines. Any future inventory check must account for the
actual coverage.py configuration and output, generated or untracked files, and
checkout revision rather than inferring scope from the XML's `sources` element.
The successful coverage-job record is checked against the expected commit and
workflow run/attempt, but the XML does not itself carry a verified binding to
that record. A hash or matching path list alone would not authenticate a report
if its producer or the workflow itself were malicious.

# CI Operations

**Status:** Active — procedural guidance.

How to run, read, investigate and re-run the Stage 10 acceptance system.

## 1. What runs when

| Event | Workflow |
| --- | --- |
| Push to any branch | `CI — Quality Gate` (`quality-gate.yml`) |
| Pull request targeting `main` (`opened`, `synchronize`, `reopened`, `ready_for_review`) | `CI — Quality Gate` + `Dependency Review` |
| Manual | `CI — Quality Gate` via **Actions → CI — Quality Gate → Run workflow** |
| Weekly schedule and push to `main` | `Dependency Security` (`dependency-security.yml`) |

A pull-request run is superseded by a newer run for the same ref
(`cancel-in-progress`). A `main` run is never cancelled by another event: the
concurrency group includes the event name, so a manual dispatch or a re-run
cannot cancel the `push` run whose evidence is the record for that commit.

### Local Phase 5 impact report

To compare two commits locally, run `make impact BASE=<full-base-sha>
HEAD=<full-head-sha>`. This creates `artifacts/impact-report.json`. The required
changed-code lane uses this report as one selection input; the standalone report
is still only a prioritization aid and never replaces repository-wide
deterministic checks. See [`CHANGED_CODE_IMPACT.md`](CHANGED_CODE_IMPACT.md) for
report semantics, incomplete-analysis handling and static-import limitations.

## 2. Reading the result

Open **Actions → CI — Quality Gate → the run for the commit**. The run view
lists one job per responsibility. The authoritative result is the
`CI Acceptance — Independent Evidence Verification` job:

- its **Summary** contains the Markdown acceptance report (commit, decision,
  per-job status, failures, warnings);
- its artifact `ci-acceptance-<sha>` contains the same decision as JSON
  (`acceptance.json`).

Every job also uploads `ci-evidence-<job>` with its own record. Reading those
records answers "what ran, for which commit, and how did it end?" without
trusting the run's badge.

A run is **ACCEPTED** only if that job succeeded. If any earlier job failed,
the acceptance job still runs (`if: always()`), reports exactly which
requirements were unmet, and fails. The same decision binds every record and
both exploration artifacts to the exact commit **and** workflow run/attempt.

Two blocking exploration jobs run for every applicable branch push, PR update
and manual dispatch:

- `Exploration — Changed Code` compares the event base with the checked-out
  head, validates import/contract impact, records all registered target
  decisions, and runs the policy-selected targets. If no domain target matches
  (e.g. a docs-only PR), it still runs the required `core-pure` mutation
  sentinel and states why other targets were not selected.
- `Exploration — Repository Wide` runs every currently registered supported
  pair under fixed budgets: Mutmut 180 s; Atheris 30 s per target.

The changed-code Atheris budget is 15 s. Both lanes preserve the complete
orchestration and native reports, plus bounded corpus/crash inputs where
produced. The summary shows counts, budgets, selected targets and limitations.
A survivor, finding, unsupported/missing target, engine error, timeout, invalid
report or incomplete budget rejects acceptance. A clean bounded campaign is not
an exhaustive correctness proof. Changed modules outside the reviewed engine
targets are called out as unexamined; full deterministic tests and line/branch
coverage continue to run independently.

For a change that affects a new fuzz or mutation target, extending the reviewed
target matrix is a separately reviewed part of the change. Do not bypass target
validation or claim an unsupported area was explored.

## 3. Interpreting statuses

| Recorded status | Meaning | Blocking effect |
| --- | --- | --- |
| `success` | The job executed and exited zero | none |
| `failure` | The job executed and failed | rejection |
| `cancelled` | The run was cancelled before the job finished | rejection |
| `skipped` | The job did not execute | rejection |
| missing record | No evidence was produced | rejection |

For advisory jobs (`pyright`, `vulture`) the same statuses appear, but only as
warnings. Their workflow step uses `continue-on-error: true`, so the job is
green while the record preserves the tool's real outcome (`steps.<id>.outcome`).
Because a step that never ran has an empty outcome, the workflow also records
`--phase setup` when the job failed before reaching the tool. The acceptance
report therefore reports advisory jobs by execution state:

| State | Meaning |
| --- | --- |
| `passed` | The tool ran and exited zero |
| `failed` | The tool ran and failed (the record carries the exit code) |
| `not-executed` | The job was skipped, so the tool never ran |
| `infrastructure-failure` | The job failed during setup (uv sync, cache), before the tool |
| `cancelled` | The run was cancelled before the tool finished |
| `missing` | No evidence artifact was produced at all |
| `stale-evidence` | The record names a different commit |

None of these states changes the decision. They exist so that a tool that never
ran is never described as a tool that passed.

## 4. Investigating a rejection

1. Read the acceptance report's **Failures** list. It names each job and the
   reason (`finished as failure`, `produced no evidence`, `recorded commit …
   expected …`, `is missing`, `below the required …`).
2. Open that job's log. Blocking static checks abort on the first failing
   command because they run under `set -euo pipefail`.
3. For coverage, read the `coverage-report` artifact and the
   `--cov-report=term-missing` output. The artifact upload runs even when the
   threshold command fails, so diagnosis should not lose the generated XML. The
   measured scope is `waxprep` minus
   `waxprep/detector/quality_gate.py` (documented exclusion); 100% means 100% of
   that scope, not of every file in the repository.
4. For supply-chain, read the `supply-chain-evidence` artifact. A policy failure
   names the check id (`SC-0xx`).
5. For missing evidence or reports, confirm the job actually started. A job that
   never started (queue cancellation, runner loss) produces no evidence by
   design and cannot be accepted.

## 5. Re-running

- Prefer a fresh complete workflow run (or re-run all jobs) so every required
  job and both exploration bundles produce evidence for the same run and
  attempt. Inspect the result: a re-run is not automatically accepted, and
  artifact download or upload problems must be investigated.
- **Re-run failed jobs** can leave successful jobs or exploration bundles from
  the previous attempt. Acceptance rejects required records and exploration
  bundles that do not match its current run/attempt; re-running the acceptance
  job alone cannot repair stale or missing upstream evidence. Run all required
  producers again in one attempt instead.
- A newer commit always needs its own run. An earlier accepted run is never
  evidence for a later commit, and the acceptance engine rejects evidence whose
  commit does not match.

## 6. Local equivalents

```bash
# Workflow audit (pinning, permissions, triggers, jobs, matrix, evidence)
uv run python -m waxprep.ci.cli audit

# Blocking quality gate, as CI runs it
make check            # or: just check

# Any single system
uv run python -m waxprep.detector.cli --format summary     # Stage 08
uv run python -m waxprep.supplychain.cli check --format summary   # Stage 09
uv run pytest tests/regression -q                          # CI/acceptance adversarial tests

# Optional: reproduce bounded exploration from a clean, committed checkout.
# Both output directories must be new and outside the repository.
uv sync --extra dev --extra mutation --extra fuzzing --frozen
uv run --extra dev --extra mutation --extra fuzzing --frozen \
  python scripts/exploration_ci.py --lane changed-code \
  --commit "$(git rev-parse HEAD)" --base-commit <full-base-sha> \
  --workflow-run-id 1-1 --event-name workflow_dispatch \
  --output-directory /tmp/exploration-changed-code
uv run --extra dev --extra mutation --extra fuzzing --frozen \
  python scripts/exploration_ci.py --lane repository-wide \
  --commit "$(git rev-parse HEAD)" --base-commit <full-base-sha> \
  --workflow-run-id 1-1 --event-name workflow_dispatch \
  --output-directory /tmp/exploration-repository
```

Before running these commands, check out the intended commit yourself. The
Mutmut pilot refuses a dirty worktree; local output is not GitHub CI evidence.
These local commands are for reproduction and debugging only.

Local runs cannot create acceptance evidence for a commit; only the workflow
can. Local green output is useful for diagnosis, not for acceptance.

## 7. Adding or changing a required job

1. Add the job to `.github/workflows/quality-gate.yml` with a `timeout-minutes`,
   explicit pinned action SHAs and an evidence step (`--job <id> --class
   blocking`).
2. Add the id to `REQUIRED_JOBS` in `src/waxprep/ci/acceptance.py`.
3. Add the id to `needs` of `ci-acceptance`.
4. Run `uv run python -m waxprep.ci.cli audit`; it fails until the job records
   and uploads evidence under `ci-evidence-<id>`, is classified correctly, has a
   positive timeout, and is listed in `needs` of `ci-acceptance`.
5. Add or update a regression test in `tests/regression/`.

Removing a required job requires the same changes in reverse and must be
justified in the pull request; the acceptance policy forbids silently
downgrading a blocking check to advisory.

## 8. What the audit enforces

`uv run python -m waxprep.ci.cli audit` is a blocking job (`ci-audit`). Its
rules:

| Rule | Fails when |
| --- | --- |
| `workflow-invalid` | The file is not valid YAML, has no `jobs`/triggers, or a job is not a mapping |
| `workflow-permissions` | Least-privilege `permissions` are absent |
| `missing-trigger`, `push-scope`, `missing-pr-activity-type`, `pull-request-target` | A branch push is restricted, or PR target/activity coverage differs from policy |
| `unsafe-pr-trigger` | `pull_request_target` is used to run untrusted PR code |
| `exploration-report-missing` / `exploration-report-mismatch` | Acceptance does not validate the correct current-run exploration bundles |
| `action-not-pinned` | An action reference is a tag, branch or `docker://` image |
| `missing-job` | A required, advisory or acceptance job is absent |
| `unregistered-job` | A job exists that is neither required nor advisory |
| `matrix-mismatch` | The test matrix diverges from `TEST_CATEGORIES` |
| `missing-evidence-recording` | A job does not record evidence for the expected id |
| `misclassified-evidence` | A job records evidence as the wrong blocking/advisory class |
| `evidence-artifact-missing` / `evidence-artifact-mismatch` | A job does not upload `ci-evidence-<job>` from `ci-evidence/` |
| `acceptance-download-mismatch` | `ci-acceptance` does not download `ci-evidence-*` or a required report |
| `report-producer-mismatch` | A required report is not produced by its declared job, or acceptance validates another file |
| `acceptance-report-missing` | Acceptance has no `--coverage` or `--sbom` argument; exploration lanes have the dedicated `exploration-report-missing` rule |
| `acceptance-not-always` | `ci-acceptance` does not use `if: always()` |
| `acceptance-missing-dependency` / `acceptance-unknown-dependency` | `needs` omits a required job, or names an undeclared one |
| `missing-timeout` | A job has no positive `timeout-minutes` |

The audit does not evaluate GitHub expression semantics; only the run's evidence
can establish what actually executed.

## 9. Required checks in branch protection

The original Stage 10 scope did not configure server-side protection. The
repository now carries a desired policy in
[`.github/branch-protection.json`](../.github/branch-protection.json); that
file does not establish the live settings. It lists `CI Acceptance — Independent
Evidence Verification` as a required check. `Dependency Review` is a separate
workflow and is not listed in that desired policy. Whether it should also be
required is a repository-owner decision, not something this file has applied.

For the protection API comparison, see the commands in
[Contributing](CONTRIBUTING.md#branch-protection-on-main). Verify live branch
protection, repository rulesets and bypass privileges independently; a local
policy or successful CI run does not establish their current enforcement.

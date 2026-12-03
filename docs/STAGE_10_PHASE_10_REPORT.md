# Stage 10 / Phase 10.1 — Continuous Exploration CI Report

**Status:** Implemented, merged and accepted on `main`. This is the historical implementation and evidence record; current acceptance requirements are in [`CI_ACCEPTANCE_POLICY.md`](CI_ACCEPTANCE_POLICY.md).  
**PR:** [#38](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/pull/38)  
**Merged commit:** `bb3ef1408c064d8c5fe504614a18e622a9cf9b75`  
**Post-merge workflow:** [run 47072468306](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/actions/runs/47072468306), completed successfully for the merge commit.

## Research and design decisions

The existing workflow already has deterministic full-suite testing, 100% line-and-branch coverage, required per-job evidence, coverage/SBOM validation, an `if: always()` acceptance job and a structural workflow audit. The missing scope was continuous per-branch/PR execution of Phase 9 exploration: changed-code selection and a bounded repository-wide pass. Phase 9 already offers an opt-in explicit registry and adapters, so this phase composes those mechanisms rather than reimplementing either engine.

The Phase 10 specification and current implementation were compared first. Research reviewed GitHub Actions workflow/event semantics, especially pull-request activity types, push/path-trigger implications, `merge_group`, cancellation/concurrency, untrusted pull request code and artifact download. The design intentionally keeps `pull_request` (not `pull_request_target`), declares `merge_group` unnecessary because no merge queue is configured, and uses no secrets or write permissions in exploration jobs. Source checkout credentials are disabled for both lane jobs.

Mutmut and Atheris produce incomparable native evidence: per-mutant test outcomes versus coverage-guided byte-input campaigns. The CI report keeps a common, versioned lane envelope and the complete native report; the validator checks each engine-specific format rather than inventing a shared score. Bounded completion is not called exhaustive. The GitHub Actions event reference notes that activity types are explicit and that `merge_group` is only relevant to merge queues; workflow syntax docs warn skipped required workflows can leave checks pending. References: [GitHub Actions workflow syntax](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-syntax), [events that trigger workflows](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows), and the repository-local Phase 9 research documentation.

## Per-commit execution

The workflow now runs on pushes to every branch, PR `opened`/`synchronize`/`reopened`/`ready_for_review` targeting `main`, and manual dispatch. The event name remains part of concurrency grouping. Only PR runs may be superseded by a newer run for that PR; branch push and manual runs do not cancel one another. There is no scheduled-only dependency and no `merge_group` trigger because no queue is configured.

Two required lanes depend on environment setup and run in parallel with the deterministic checks:

- **Changed-code lane:** receives the event base and exact head commit, runs the existing committed-tree impact analyzer, fails closed on incomplete analysis/unclassified paths, records all registered engine/target choices with reasons, runs the bounded `core-pure` Mutmut sentinel for otherwise unmatched/doc-only changes, and adds the cron or contract-validation Atheris target when import impact matches those target boundaries. Affected modules outside the current three-target reviewed catalog are reported as unexamined rather than implied covered.
- **Repository lane:** executes every current supported pair: Mutmut 3.10.0 / `core-pure` for 180 seconds, Atheris 3.1.0 / `cron-parser` for 30 seconds, and Atheris 3.1.0 / `contract-validation` for 30 seconds.

Changed-code Atheris campaigns are 15 seconds. Seeds are stable from the full commit SHA. All campaigns retain explicit budgets, source/runtime/target identity and report start/finish times. Engine runs remain serial within each lane; the two lane jobs run concurrently. Each job has a 20-minute outer job limit and campaign-specific bounds.

## Evidence and acceptance

Each lane writes an envelope under `$RUNNER_TEMP` and uploads its entire bounded directory. The envelope records schema/policy versions, lane, event, full commit, full base, workflow run and attempt, tracked-file inventory digest, reviewed target-catalog digest, engine/runtime inventory, impact report, selected and omitted pairs with rationale, budgets, seeds, native reports, limitations and a bounded artifact manifest. Atheris corpora, crash/timeout inputs and minimized inputs are copied alongside their native report when present.

The existing evidence validator and acceptance engine are extended (no parallel validator). Acceptance now compares every required job record with both the assessed full commit and exact workflow-run attempt. It validates the two lane envelopes, required selected-pair set, target matrix, version, budget, timestamps/status, per-engine outcome counters/progress, raw native report copies, safe relative artifact paths, no symlink traversal, file count/size limits and SHA-256 byte integrity. It also checks the acceptance checkout's HEAD and tracked-file inventory against each envelope. Hashes bind bytes; they do not prove that an engine's measurement is truthful.

`findings` are preserved and explicitly reject acceptance. Failures, timeouts, zero-progress, invalid/missing evidence, unsupported or incomplete results, path traversal, artifact tampering, unclassified changed paths and missing selected pairs fail closed. Successful bounded campaigns are accepted only as completed within their declared budget, not as proof of exhaustiveness. The generated job summary reports engine/target, status, budget, Mutmut outcome counts or Atheris run/feature counts, findings and unexamined-module limitations.

## Security and scope

Exploration jobs use the read-only workflow permissions already declared; no secrets, write-capable token, persistent checkout credential or report execution is introduced. The acceptance job parses JSON and checks replay artifacts by bytes but never executes uploaded artifact contents. Atheris uses its reviewed network-syscall denial and resource-bounded runner. Mutmut remains the existing isolated commit-checkout pilot, with no credentials passed to its child. This does not claim a complete network/filesystem sandbox for Mutmut; that bounded isolation and untrusted test code remain a risk stated in `CI_SECURITY.md`.

No new Python dependency or CI service was added. The full existing deterministic acceptance, branch coverage threshold, supply-chain gate, workflow audit, and branch protection stay intact. Phase 10 changes only CI orchestration/evidence/acceptance and related documentation; no application runtime code or scheduled task is added.

## Follow-up corrections from the first exact-head CI run

The first exact-head run exposed implementation gaps, which this PR update
addresses without weakening any acceptance threshold:

- The Atheris run directory is now copied recursively once. This preserves its
  corpus and finding files without a second copy registering duplicate paths.
- Exploration envelope schema version 2 records the full commit's Git tree SHA
  and tracked-entry count. The runner and acceptance job independently derive
  that identity from the immutable commit tree, not their mutable index state;
  mismatch errors include both observed identities and counts.
- Engine/target pairs, tool versions, budgets, and target contracts now live in
  one versioned CI exploration policy consumed by the runner and validator.
- The coverage artifact upload runs with `if: always()`, preserving the XML
  generated by a below-threshold run while keeping the coverage gate blocking.
- `extract_keywords()` uses `[a-z0-9]+` after lowercasing, removing the
  redundant uppercase range that generated the previously reviewed equivalent
  Mutmut survivor. The original pilot observation remains in its historical
  report, with this correction linked there.

## Validation record

### Local checks actually run

- `ruff check src/ tests/ scripts/`: passed.
- `ruff format --check src/ tests/ scripts/`: 214 files already formatted.
- `mypy src/ scripts/exploration scripts/exploration_ci.py`: passed (111 source files in the final run).
- `waxprep.ci.cli audit`: passed against the modified workflow.
- `import-linter lint --no-logo`: 11 contracts kept, 0 broken.
- `uv lock --check`: passed.
- `waxprep.contracts.cli check --schemas contracts/schemas`: schemas in sync.
- Semgrep security/policy scan on `src/`: 0 findings after two documented suppressions for required markdown table labels and explicit Mutmut/Atheris renderer branch.
- Repository inventory: 322 tracked files, 233 verified, 89 reviewed non-verifiable, 0 generated, 0 unclassified.
- Targeted Stage 10/Phase 9 CI, evidence, impact, inventory, runner and workflow regression suite: **350 passed**.
- Architecture, unit, contract and lifecycle directories: **707 passed**.
- Regression, detector and supply-chain directories: **654 passed, 1 skipped, 9 xfailed**.
- Integration, configuration, observability, secrets and scheduling directories: **649 passed, 2 failed**. The failures are the independent Taskiq worker subprocess not communicating and the startup test's local loopback HTTP connection being refused. Both pass on the repository's GitHub-hosted CI environment on previous exact-head runs; this restricted local host cannot establish those behaviors. They are reported, not suppressed.
- One attempt to run the whole `tests/` suite in one local process exceeded the sandbox command limit without returning a result; it is not counted as a pass. A final local 100% line/branch coverage run did not complete and remains **unverified locally**.

The local suites overlap (the 350 targeted cases are included in the category runs); counts must not be summed as a unique test total. GitHub exact-head CI is required to validate the full deterministic suite and 100% coverage.

### Exact-commit CI and merge record

- PR #38 head at merge: `ef4f8a83afbf368ffb6bb3508544a346c03401c5`.
- Merge commit on `main`: `bb3ef1408c064d8c5fe504614a18e622a9cf9b75`.
- Post-merge run: [47072468306](https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/actions/runs/47072468306), event `push`, exact head `bb3ef1408c064d8c5fe504614a18e622a9cf9b75`, conclusion `success`.
- All jobs in that workflow run reported success, including the 100% coverage gate, changed-code exploration, repository-wide exploration, integration tests, supply-chain evidence, and independent CI Acceptance.

This confirms acceptance for that exact merge commit. It is historical evidence, not a substitute for the CI run on a future change.

## Documentation impact

Updated `docs/STAGE_10_CI_SPECIFICATION.md`, `docs/CI_ACCEPTANCE_POLICY.md`, `docs/CI_OPERATIONS.md`, `docs/CI_SECURITY.md`, `docs/README.md`, `tests/README.md`, and the root `README.md`. The previous Stage 10 report and correction history remain historical and unedited.

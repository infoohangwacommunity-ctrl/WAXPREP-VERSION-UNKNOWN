# Phase 9 — Exploration Registry and Orchestration

**Status:** Active — Experimental engines and reviewed targets; integrated into required Phase 10 per-commit CI lanes. Atheris orchestration has an end-to-end local smoke result. The Mutmut adapter's exact end-to-end local campaign remains constrained by the small coding workspace; its per-commit CI campaign is independently validated by the Phase 10 evidence policy and GitHub acceptance.  
**Scope:** A small shared run contract and explicit in-process registry for the reviewed Phase 6 mutmut and Phase 8 Atheris pilots.

## Research and design decision

The two pilots exercise different questions and return fundamentally different evidence:

| Engine | Technique | Existing WaxPrep runner | Native evidence that remains intact |
|---|---|---|---|
| `mutmut` 3.10.0 | Mutates source expressions and asks focused tests whether they detect the change | `scripts/mutation_pilot.py` | Per-mutant ID, raw process status, killed/survived/timeout/invalid/undetermined counts, source spans, survivor diffs, timeout and review flag |
| `atheris-libfuzzer` (Atheris 3.1.0 / libFuzzer) | Mutates byte inputs using coverage feedback at reviewed parser/validation boundaries | `scripts/fuzz_pilot.py` | Fuzz execution/coverage progress, campaign status, corpus and artifact hashes, crash/timeout replay and minimization details, sandbox evidence |

These are independent exploration modalities, not interchangeable implementations of one metric. mutmut mutates the program and evaluates the tests; Atheris mutates inputs and observes target behavior. Atheris uses libFuzzer internally, so this pilot counts it as one fuzzing engine, not as separate Atheris and libFuzzer registrations. The completed pilots give the Phase 9 prerequisite: the Phase 6 experiment recorded 28 killed and one manually reviewed equivalent survivor; Phase 8 found and fixed a cron-parser defect, then ran bounded campaigns on two targets.

A common interface is therefore intentionally limited to orchestration facts: engine identity, target identity, declared capabilities, source commit, run budget and seed, lifecycle timestamps, process outcome, a conservative common status, and a short summary. The complete engine-native JSON is retained under `engine_evidence.report`; orchestration does not compare scores, discard tool-specific statuses, classify surviving mutants as equivalent, or treat a completed fuzzer campaign as exhaustive. Unknown result shapes, stale source IDs, contradictory exit/report states, timeouts, plugin exceptions and missing reports become explicit non-success outcomes.

Research consulted: [mutmut documentation](https://mutmut.readthedocs.io/en/latest/) describes focused and incremental mutation runs, process isolation and review of survivors. [Atheris upstream](https://github.com/google/atheris) describes its coverage-guided Python instrumentation and use of libFuzzer; [LLVM's libFuzzer guide](https://llvm.org/docs/LibFuzzer.html) emphasizes narrow deterministic targets, byte-input entrypoints, seed corpora and replayable failures. [pytest's plugin documentation](https://docs.pytest.org/en/stable/how-to/writing_plugins.html) illustrates well-specified hooks and explicit plugin registration, but WaxPrep does not need runtime entry-point discovery for this two-engine private pilot. The registry is local, explicitly composed, and dependency-free; a future engine can implement the structural protocol and register independently.

## Contract and registry

The implementation is in `scripts/exploration/` and remains outside the product runtime package and production dependency graph:

- `contract.py` owns the stable `ExplorationEngine` protocol, safe target and engine descriptors, bounded `RunRequest`, capability decision, common statuses and versioned evidence envelopes.
- `registry.py` owns duplicate-checked registration and deterministic capability plans. Unknown engine or target names produce unsupported plan rows, not implicit success or silent filtering.
- `engines.py` adapts the two existing runner CLIs. Their actual runners keep ownership of their specialized sandbox, mutation parsing, seed handling, replay, minimization and raw-report formats.
- `orchestrator.py` is the explicit composition point. It requires a clean, commit-identified checkout; runs supported pairs serially via argument arrays, never a shell; caps wall time, terminates process groups, strips inherited secrets/configuration from child environments, and writes reports outside the source tree.
- `exploration_pilot.py` exposes `plan` and `run`. Nothing imports the registry from WaxPrep's application startup or from the CI acceptance code.

Capability matching is a declared matrix, not optimistic guessing. `mutmut` currently supports only `core-pure`, on Linux/macOS with `uv`; Atheris currently supports only `cron-parser` and `contract-validation`, with Atheris 3.1.0 installed on CPython 3.14 / Linux x86_64. Other engine/target combinations and unknown names remain visible as `unsupported`. The target catalog only contains the reviewed bounded pilots; the engine protocol does not grant permission to fuzz arbitrary imports or application entrypoints. The Phase 10 CI selector uses this matrix and independently validates the selected runs; it does not move engine internals into the acceptance package.

The Mutmut adapter checks the native source target against the requested target. The independent acceptance validator uses the reviewed target contract instead of assuming a particular source file, checks each outcome count against the actual per-mutant rows, and rejects duplicate IDs. Completed native results must bind the exact focused test paths and claim a clean checkout; when the acceptance repository is available, the source digest is checked against the Git blob at the assessed commit and changed-code impact is recomputed from the exact commit diff. This recomputation uses the same impact analyzer as the producer, so it is not an independent algorithm; neither metadata nor hashes attest to honest execution on a compromised runner. This does not register any additional mutation target or change the mandatory `core-pure` sentinel.

Common result statuses are `completed`, `findings`, `failed`, `timed_out`, `unsupported`, and aggregate `partial`. `partial` specifically means at least one requested pair is unsupported; it is not a pass. A report-level `failed`/`timed_out`/`findings` takes precedence over unsupported rows. CLI exit codes are 0 only for a fully completed supported selection, 1 for findings, and 2 for unsupported, partial, timed out, or failed orchestration. Each row retains its full engine evidence, including on failure when a raw report exists.

## Use

From a clean checkout, install both optional pilots only when intentionally using the registry:

```bash
uv sync --extra dev --extra mutation --extra fuzzing --frozen
```

See the exact host/engine/target support matrix before a run:

```bash
uv run --extra dev --extra mutation --extra fuzzing --frozen \
  python scripts/exploration_pilot.py plan --target all --engine all
```

Run the focused mutation pilot:

```bash
uv run --extra dev --extra mutation --extra fuzzing --frozen \
  python scripts/exploration_pilot.py run \
  --engine mutmut --target core-pure --budget-seconds 120 \
  --output /tmp/waxprep-exploration-mutmut.json
```

Run Atheris against one reviewed target:

```bash
uv run --extra dev --extra mutation --extra fuzzing --frozen \
  python scripts/exploration_pilot.py run \
  --engine atheris-libfuzzer --target cron-parser --budget-seconds 30 \
  --seed 20261203 --output /tmp/waxprep-exploration-cron.json
```

The registry's `--target` and `--engine` flags are repeatable. `all` plans the complete matrix; use a specific engine/target pair for campaigns. Unsupported pairs are present in the report. Do not interpret a partial matrix or a successful run of one engine as evidence the other engine ran. The output path must be new and outside the checkout; a versioned common JSON report and per-engine raw sidecar reports bind to the exact commit.

## Verification and limits

On exact source commit `935b30e82ae1b0f7f5a74414435efd1efb35718d`, the common runner executed Atheris against `cron-parser` with a 2-second requested budget and seed `20261203`. It completed successfully, reported 237,345 executions, 48 edge events / 135 features, and no findings. The envelope preserved the raw report and commit identity. This is a bounded adapter smoke run, not a substitute for the Phase 8 30-second campaign.

The Mutmut adapter has passing tests for its declared capability, argv construction, raw result normalization, killed/survived counts, and conservative rejection of timeouts, invalid/undetermined outcomes, stale commits, and incomplete reports. An end-to-end Mutmut orchestration attempt was blocked twice while its isolated environment was provisioned: the host exceeded its 1 GiB workspace-plus-temp storage ceiling, and the process was killed before producing a report. **No Mutmut orchestration result is claimed.** Phase 6's earlier independent runner campaign remains evidence that mutmut itself worked; the adapter's full runner handoff still needs an environment with sufficient temporary storage.

Other local verification: `tests/unit/test_exploration_registry.py` (including a third independent fake engine) and the focused fuzz/mutation/inventory tests passed; Ruff lint/format, mypy for production source and the scripts, import-linter, lock check, contract schema check, Semgrep (zero findings), and repository inventory passed. A broader local run was split by test category: 707 architecture/unit/contract/lifecycle tests passed; 654 regression/detector/supply-chain tests passed (one skipped, nine xfailed); the integration/configuration/observability/secrets/scheduling group had 649 passes and two failures caused by the local host refusing loopback connections and failing independent worker process communication. The full all-suite command exceeded the sandbox command limit before returning a result and is not counted as a pass. Exact-head GitHub acceptance CI is authoritative for the complete full-suite coverage run.

The test suite does not require either optional engine just to import or unit-test the registry. The registry remains an explicit local/CI orchestration component: it does not auto-load third-party packages, run engines concurrently, or compare engine-native metrics. Phase 10 supplies event-driven workflow scheduling, lane policies, artifact transport and independent evidence validation around this engine contract. The runner adapters and capabilities remain bounded to reviewed targets and recorded versions; installing the opt-in extras is required for actual campaigns.

**Historical local follow-up limitation:** the original authoring workspace could not provision the isolated Mutmut environment within its 1 GiB storage ceiling, so that local orchestration run produced no result. This is not a pending CI acceptance requirement: the adapter/target now runs in the required Phase 10 lanes, whose exact-run evidence is validated under [`CI_ACCEPTANCE_POLICY.md`](CI_ACCEPTANCE_POLICY.md). Do not use the failed local attempt to imply that current CI acceptance is unverified.

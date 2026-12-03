# Phase 6 — Mutation Testing Pilot

**Status:** Historical pilot record; Mutmut now runs in required Phase 10 CI exploration lanes.
**Role:** Pilot evidence and run instructions. Current CI acceptance is authoritative in [`CI_ACCEPTANCE_POLICY.md`](CI_ACCEPTANCE_POLICY.md) and [`STAGE_10_CI_SPECIFICATION.md`](STAGE_10_CI_SPECIFICATION.md).
**Initial manual-pilot commit:** `8aa4569b54351c5a70e198956c0c03684950dfb5`
**Initial manual run:** `waxprep-phase6-mutmut-core-pure-8aa4569-01`
**Runner-validation commit:** `3ec5b9679d3708fe269f0c9da4267a80afd03c99`
**Runner-validation run:** `waxprep-mutmut-3ec5b9679d37-39a64b0f38f0`

## Decision

A bounded trial of **mutmut 3.10.0** completed on one pure production module and its focused unit tests. The implementation is a repeatable command in `scripts/mutation_pilot.py`; it builds a temporary archive of a clean commit, installs the explicit `mutation` extra in a temporary environment, runs focused tests, and writes a JSON report outside the checkout. The pilot was first exercised manually, then the committed runner was validated separately against the same target. Both use the repository's Python 3.14 / pytest 9.2 stack; test selection is restricted to the target's tests and the project's global coverage options are overridden for the mutation invocation only.

This original pilot was bounded evidence for one pure module, not proof that every package or test type is compatible. The `mutation` extra remains opt-in for normal developer and runtime environments; the dedicated Phase 10 exploration jobs explicitly install it and run the reviewed target. Those bounded campaign outcomes are required CI evidence, but there is no numeric mutation-score threshold. A mutation score is not a correctness claim.

## Repeatable command

From a **clean committed checkout**, run:

```bash
uv run --extra dev --extra mutation python scripts/mutation_pilot.py \\
  --target src/waxprep/core/pure.py \\
  --tests tests/unit/test_core_pure.py \\
  --output /tmp/waxprep-mutation-report.json
```

The command requires `git` and `uv` on `PATH`; the output location must be outside the checkout. It refuses dirty trees, untracked targets/tests, paths outside `src/` and `tests/`, invalid time/worker limits, or a mutmut version other than the lock-pinned 3.10.0. It archives `HEAD`, creates a temporary environment with the frozen lock, uses a temporary isolated home and strips the inherited environment down to a small non-secret allowlist before running test code, copies the full `src/` tree for package imports, and mutates only the requested target. It uses `forkserver`, disables pytest coverage **only inside this focused mutation run**, enforces a wall-clock campaign timeout, and terminates the process group before removing temporary files. The output JSON records source commit and target SHA-256, tool/runtime versions, limits, duration, raw mutant IDs/exit codes, source spans, category totals, bounded tool output and campaign status. It also saves each survivor's `mutmut show` diff before the temporary mutant workspace is removed, so the surviving change can be reviewed from the report. `campaign_status: complete` means only that mutmut completed with interpretable outcomes; a surviving mutant still sets `review_required: true`. Unknown, skipped, interrupted, timeout, internal-error, no-test and incomplete outcomes are not treated as kills. A timed-out process group is terminated before temporary files are removed.

The optional extra is explicit: `uv sync --extra dev --extra mutation --frozen`. A normal `uv sync --extra dev --frozen` does not install mutmut; the dedicated CI exploration lanes explicitly sync with `--extra mutation`. `uv.lock` records the exact tool version and supporting packages.

## Research and tool selection

| Criterion | mutmut 3.10.0 | Cosmic Ray 8.9.0 |
|---|---|---|
| Python support evidence | PyPI metadata explicitly lists Python 3.14; `Requires-Python >=3.10`. | `Requires-Python >=3.9`, but PyPI's classifiers stop at Python 3.13; 3.14 compatibility is not explicitly declared. |
| Repository test stack | The changelog records Python 3.14 support and a pytest 9.2 stats-collection fix. The pilot passed on Python 3.14.3 / pytest 9.2.0. | No execution trial was done; the missing 3.14 classifier leaves compatibility unverified. |
| Isolation / runtime | Supports `fork`, `forkserver`, and `spawn`; the pilot used `forkserver` and an external temporary checkout. | Runtime and isolation not evaluated in this pilot. |
| Incremental behavior | Documents cached per-function results and test-change invalidation; a no-source-change rerun reused the pilot's mutant outcomes. | Not evaluated in this pilot. |
| Result semantics | Distinguishes killed, survived, timeout, no-tests, skipped, suspicious, segfault, interrupted, not-checked, and type-check-caught outcomes. Equivalence still requires human review. | Not evaluated in this pilot. |
| License / provenance | BSD-3-Clause. The 3.10.0 PyPI files had no provenance attestation at inspection time. The isolated `pip-audit` run found no known vulnerabilities. | MIT. PyPI reported full provenance for both 8.9.0 artifacts. |
| Maturity / cost | PyPI labels the project Beta. Version 3.10.0 was uploaded on 2026-12-02, so it is a very recent release. It is pinned in an opt-in extra; its supporting packages are not installed by the normal dev extra, but dedicated CI exploration jobs install the extra. | Also labelled Beta; version 8.9.0 was released 2026-11-10. Its actual dependency/runtime cost was not measured here. |

**Selection:** mutmut was chosen for the small experiment because it explicitly declares Python 3.14 support, has a documented pytest runner, isolated process modes, resumable per-function caching, and an inspectable result set. Cosmic Ray remains a candidate for later comparison, especially if PyPI provenance or mutmut's fresh Beta release becomes a blocker; it was not represented as Python-3.14-compatible without a direct test.

### Reviewed transitive license

The PR's dependency review reported `libcst==1.9.0` with the compound expression `Apache-2.0 AND MIT AND Python-2.0`, which was not on the repository's allow-list. LibCST's PyPI project page and upstream repository describe the project as MIT-licensed; the Python-2.0 term still requires an explicit decision under this repository's policy. On 2026-12-02, Oha-Ngwa Community approved that license for this optional, isolated mutation-tool dependency, with re-review due by 2027-06-30. The recorded decision is in [`license-policy.toml`](../security/dependency-policy/license-policy.toml). The allow-list includes explicitly reviewed IDs only when that decision and a review-by date are present; the general approved-license list and runtime dependency set are unchanged. This is a project policy decision, not legal advice.

References: [LibCST on PyPI](https://pypi.org/project/libcst/1.9.0/) and [SPDX Python-2.0 license text](https://spdx.org/licenses/Python-2.0.html).

## Reproducible pilot scope

- Immutable source tree: commit `8aa4569b54351c5a70e198956c0c03684950dfb5`.
- Interpreter and test runner: CPython 3.14.3, pytest 9.2.0.
- Mutation tool: mutmut 3.10.0.
- Production target: `src/waxprep/core/pure.py` only (four pure functions).
- Tests: `tests/unit/test_core_pure.py`; clean baseline was **32 passed in 0.11 s**.
- Process isolation: `forkserver`.
- Mutant workspace: `/tmp/mutmut-pilot-mutants`; the project was created from `git archive` in `/tmp/mutmut-pilot`, not run against the developer's checkout.
- `source_paths = ["src/"]` copies the package tree needed by the repository's root `tests/conftest.py`; `only_mutate` limits actual mutations to the single target file.
- `pytest_add_cli_args = ["--no-cov"]` prevents the repository's global 100% coverage threshold from rejecting the intentionally partial, one-file test selection. This override is local to the mutation runner; the project coverage configuration and CI remain unchanged.

The effective mutmut configuration in the isolated copy was:

```toml
[tool.mutmut]
source_paths = ["src/"]
only_mutate = ["src/waxprep/core/pure.py"]
pytest_add_cli_args_test_selection = ["tests/unit/test_core_pure.py"]
pytest_add_cli_args = ["--no-cov"]
mutants_dir = "/tmp/mutmut-pilot-mutants"
process_isolation = "forkserver"
```

The pilot source SHA and run identifier are recorded above because mutmut's console output is not itself bound to a WaxPrep commit. The source-file SHA-256 before and after execution in the isolated copy was identical: `6e7ae82daeb90436410749ee424d214869d35c9093796df1391b385c91b21b09`. The repository worktree remained clean.

## Results

The initial direct-tool experiment generated **29 mutants** for the four functions and finished in about **13 seconds** (mutmut reported 3.63 mutations/second). The repeat run against the unchanged source took about **6 seconds**; it repeated collection and clean tests but did not execute the already cached mutants. The committed repeatable runner was then exercised end to end on CPython 3.14.3 / pytest 9.2.0 / mutmut 3.10.0 at source commit `3ec5b9679d3708fe269f0c9da4267a80afd03c99`, run ID `waxprep-mutmut-3ec5b9679d37-39a64b0f38f0`. It completed in **22.85 seconds** and generated 29 mutants: **28 killed, 1 survived, 0 timed out, 0 invalid, 0 undetermined**. The runner saved the survivor's diff in its JSON report and set `review_required: true`. The earlier manual run and the reproducible runner returned the same outcome counts.

| WaxPrep assessment | Raw mutmut result | Count | Notes |
|---|---|---:|---|
| Killed | `killed` | 28 | A selected test failed under each mutation. |
| Meaningful survivor | `survived` | 0 | None remained after manual review of the sole survivor. |
| Equivalent | `survived` | 1 | `waxprep.core.pure.x_extract_keywords__mutmut_9`; see the review below. |
| Timed out | `timeout` | 0 | No mutant reached the timeout condition. |
| Invalid | Not a per-mutant mutmut status | 0 observed | All 29 generated mutants were evaluated; generation errors would fail the campaign and must be retained as an invalid/incomplete run, never counted as killed. |
| Undetermined | `no tests`, `skipped`, `suspicious`, `segfault`, interrupted, or `not checked` | 0 | No such outcomes occurred. A future consumer must map these outcomes and unrecognized tool failures to undetermined, not pass. |

### Review of the survivor

`mutmut show waxprep.core.pure.x_extract_keywords__mutmut_9` reports this change:

```diff
- words = re.findall(r"[a-zA-Z0-9]+", text.lower())
+ words = re.findall(r"[a-za-z0-9]+", text.lower())
```

The input is converted to lowercase before matching, so the uppercase range is unreachable. The new pattern's duplicated lowercase range recognizes the same characters; this mutant is equivalent for the function's declared transformation. The surviving ID, source span, and diff are preserved in the runner's JSON evidence report. This is a human-reviewed equivalence judgment, not a tool conclusion or a rule for automatically waiving future survivors. The later CI adoption removes the redundant uppercase range from the source regex (`[a-z0-9]+`) because `text.lower()` runs first; that keeps the function's behavior while preventing this particular redundant-range mutation from being generated. New survivors still require individual inspection.

The pilot does **not** claim a 100% mutation score, exhaustive defect detection, or that all generated survivors are equivalent. It reports the raw survivor separately from the disposition after review.

### Verification of the runner change

- `tests/unit/test_mutation_pilot.py` plus `tests/regression/test_ci_inventory.py`: **61 passed**.
- Ruff lint and formatting, mypy for the runner and inventory module, contract schema/compatibility checks, Import Linter (11 kept, 0 broken), workflow audit, repository inventory (285 tracked, 0 unclassified), dependency trust audit (0 vulnerabilities), and `pip-audit` for the optional environment: passed.
- Semgrep: **0 findings**; 8 files were partially analyzed by the tool and 3 configured exclusions were skipped.
- The full suite with 100% coverage was attempted with 4 workers, but the local run exceeded the 150-second execution window without returning a summary. It is **not** reported as passing; exact-head CI/acceptance is required.

## Compatibility, limits, and follow-up decision

- Python 3.14.3, pytest 9.2.0, `forkserver`, focused source selection, clean baseline, result export, survivor inspection, and cached rerun all worked in this environment.
- The first setup attempt intentionally revealed two configuration hazards: selecting a single file as `source_paths` copied too little of the package for the root `conftest.py`, and inherited pytest coverage options caused a focused stats run to fail its repository-wide threshold. Copying the whole source tree while limiting `only_mutate`, and using mutmut's `--no-cov` argument for this isolated run, resolved both without altering project coverage policy.
- mutmut's result model has no dedicated per-mutant `invalid` or `equivalent` status. Generation failure is a campaign failure; suspicious, segfault, skipped, no-tests, interrupted, and not-checked results must remain undetermined. Equivalence is a separate manual review disposition.
- Only a small pure module was tested. This does not establish safety for async tests, subprocess-dependent tests, stateful code, the full repository, other operating systems, or GitHub-hosted runners. Timeout behavior and failed mutant-generation behavior were not deliberately injected in this pilot.
- The isolated dependency audit reported no known vulnerabilities. The package's own license is BSD-3-Clause; the transitive LibCST Python-2.0 license is explicitly accepted for this optional toolchain through 2027-06-30 as recorded above. The mutmut release lacked PyPI provenance at inspection time. Mutmut is pinned in an explicit `mutation` extra and `uv.lock`; it is not installed by the normal dev extra, while dedicated CI exploration jobs install it explicitly. Current CI uses bounded runs and explicit outcome handling; limits remain documented in [`CI_ACCEPTANCE_POLICY.md`](CI_ACCEPTANCE_POLICY.md).
- The initial pilot proposed no mutation-score threshold. The current Phase 10 policy requires bounded, valid exploration evidence but does not set a numeric mutation-score threshold.

## Sources

- [mutmut documentation](https://mutmut.readthedocs.io/en/latest/) — configuration, process isolation, cached runs, and result workflow.
- [mutmut 3.10.0 on PyPI](https://pypi.org/project/mutmut/3.10.0/) — release metadata, Python classifiers, dependencies, license and provenance status.
- [mutmut changelog](https://github.com/boxed/mutmut/blob/main/HISTORY.rst) — Python 3.14 and pytest 9.2 fixes and mutation-run behavior.
- [mutmut license](https://github.com/boxed/mutmut/blob/main/LICENSE) — BSD-3-Clause text.
- [Cosmic Ray 8.9.0 on PyPI](https://pypi.org/project/cosmic-ray/8.9.0/) and [documentation](https://cosmic-ray.readthedocs.io/en/latest/) — alternate candidate metadata and tool overview.

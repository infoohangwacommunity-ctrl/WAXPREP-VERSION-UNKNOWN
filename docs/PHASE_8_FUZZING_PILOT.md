# Phase 8 — Coverage-Guided Fuzzing Pilot

**Status:** Historical pilot record; Atheris now runs in required Phase 10 CI exploration lanes.  
**Engine:** Atheris 3.1.0 / libFuzzer, CPython 3.14, Linux x86_64  
**Scope:** Two allowlisted input boundaries; no arbitrary application entrypoints

## Research and design choice

Fuzzing engines are effective when the target is narrow, deterministic, fast, and takes untrusted bytes. LLVM's libFuzzer guidance recommends focused targets, a small varied seed corpus, bounded input sizes, and crash artifacts that can be replayed. Google's Atheris supports Python 3.11–3.14 and builds on libFuzzer; its current PyPI release 3.1.0 has a CPython 3.14 manylinux x86_64 wheel. Atheris is Apache-2.0, already accepted by this repository's license policy. It remains a dev-tool opt-in, not a runtime dependency.

The selected targets are deliberately dissimilar enough to explore different failure paths, but both are pure and bounded:

| Target | Production boundary | Input cap | What is treated as expected rejection |
|---|---|---:|---|
| `cron-parser` | `waxprep.scheduling.recurrence.parse_cron` | 128 bytes | `ScheduleDefinitionError` |
| `contract-validation` | `validate_contract(OperationResult, bytes, limits=...)` | 4097 bytes | `ContractValidationError` |

The contract target deliberately accepts one byte beyond the validator's 4096-byte limit, so fuzzed inputs can cross that boundary instead of being truncated by the harness.

Other exceptions are findings, not swallowed. No database, filesystem, network client, app startup, arbitrary import, or live service is called by either target. The contract validator also enforces a 4 KiB payload, depth 16, 256 JSON items, and at most five returned validation errors.

References: [Atheris](https://github.com/google/atheris), [LLVM libFuzzer](https://llvm.org/docs/LibFuzzer.html), [OSS-Fuzz](https://google.github.io/oss-fuzz/), [Hypothesis Quickstart](https://hypothesis.readthedocs.io/en/latest/quickstart.html), and Google's [structure-aware fuzzing notes](https://github.com/google/fuzzing/blob/master/docs/structure-aware-fuzzing.md).

## Pilot command

From a clean, committed Linux x86_64 checkout:

```bash
uv sync --extra dev --extra fuzzing --frozen
uv run --extra dev --extra fuzzing --frozen python scripts/fuzz_pilot.py \
  --target cron-parser --seconds 30 --seed 20261203 \
  --output /tmp/waxprep-cron-fuzz.json
```

Use `--target contract-validation` for the JSON target. Run a saved crash or timeout case against the same clean source commit with:

```bash
uv run --extra dev --extra fuzzing --frozen python scripts/fuzz_pilot.py \
  --target cron-parser --replay /tmp/waxprep-atheris-<run>/artifacts/crash-<hash> \
  --output /tmp/waxprep-replay.json
```

The runner requires Git, Linux, a clean commit, Atheris 3.1.0 and an output path outside the checkout. The `fuzzing` extra remains opt-in for normal developer and runtime installations; dedicated Phase 10 CI exploration jobs explicitly install it and execute bounded reviewed campaigns. Fuzzing is separate from the deterministic pytest matrix, but successful bounded campaign evidence is required by CI acceptance.

## Isolation, resource limits, and corpus policy

`scripts/fuzz_pilot.py` archives the exact clean commit into a temporary checkout and copies only the chosen tracked seed corpus to a separate temporary writable corpus. The child receives a minimal environment with no inherited credentials, proxy variables, or user-site packages. Before fuzzing, a sandbox self-test checks the child's resource limits and verifies that creating a socket fails with `EPERM`.

On Linux, the child receives a seccomp filter denying socket creation and socket I/O, plus hard CPU, address-space (768 MiB), output-file (16 MiB), descriptor (64), and core-dump (0) limits. Atheris also receives a bounded overall campaign duration, 3-second per-input timeout, maximum input size, and 768 MiB RSS limit. The parent enforces a wall-clock timeout and terminates the child process group. Inputs, generated corpus, logs, and crash files are kept in temporary directories and only bounded, hashed evidence is copied to the requested external report location. At most 128 seed files/1 MiB, 64 crash or timeout cases, and 16 MiB of findings are accepted.

**Sandbox limitation:** the execution host does not permit unprivileged mount/network namespaces, so this is not a filesystem/chroot sandbox and must not be used for arbitrary or hostile application code. Safety here rests on the fixed reviewed pure targets, isolated archived source, credential-free environment, denied networking, and kernel resource limits. The run refuses to proceed if Linux seccomp or any resource control fails its self-test. No production traffic or credentials are used.

Seed files under `fuzz/corpus/` are reviewed, tiny, static inputs: valid examples and malformed boundary cases. Generated corpus is never written into the source checkout or committed automatically. The external JSON report binds results to the full source commit and SHA-256 values of the seeds, generated corpus entries, and findings.

Crash/timeout artifacts are replayed through the same target in the same bounded sandbox. Reproducible crashes are minimized with Atheris/libFuzzer's crash minimizer within a bounded follow-up budget, then replayed again before a minimized case is reported as valid. A failure to replay or minimize is recorded as such, never as success. The replay command and raw/minimized hashes are recorded. A human must inspect a finding and its expected behavior; only a reviewed, deterministic regression belongs in the ordinary suite.

## Discovery during the pilot

A bounded initial run against the cron parser, using the malformed seed `- * * * *`, found an uncaught `ValueError` from converting an empty side of a cron range. That violated the parser boundary's typed `ScheduleDefinitionError` contract. The parser now validates range endpoints before conversion and rejects malformed range/step syntax with the typed definition error. Deterministic cases for empty and incomplete range bounds were promoted to `tests/scheduling/test_recurrence.py`. The original 9-byte triggering input is retained in the cron seed corpus so future campaigns exercise the regression path.

### Fixed-code campaign results

The final fixed tree is commit `3f202c1df4840073508d4f624936ebc693e9bfd0` (tree `94c1cd9a1a9cd8b253f741e03392fb87afee6081`). On CPython 3.14.3 / Atheris 3.1.0 / Linux x86_64, each target received a 30-second campaign budget, seed `20261203`, 3-second per-input timeout, 768 MiB RSS/address-space cap, and network-denying seccomp self-test:

| Target | Run ID | Duration | Inputs | Edge events / features | Result |
|---|---|---:|---:|---:|---|
| `cron-parser` | `waxprep-atheris-3f202c1df484-0a36aab6378a` | 32.288 s | 4,305,766 | 48 / 142 | Completed, no findings |
| `contract-validation` | `waxprep-atheris-3f202c1df484-ee71b06ea3b8` | 32.026 s | 1,610,322 | 47 / 157 | Completed, no findings |

The slight overrun beyond 30 seconds is runner/import/teardown time; Atheris's own log reports a 31-second campaign for cron. Each report records 9 seed hashes, the mutated corpus hashes (47 cron entries and 68 contract entries), exact commit, runtime, fuzzer output and sandbox verification `sandbox=verified; network=denied`. There were no crash/timeout artifacts in these fixed-code campaigns. A separate commit-bound replay of the original crash input returned `reproduced: false` on the fixed source, as expected; the case remains a deterministic regression seed.

The initial pre-fix run on the Phase 7 main commit `c24e6f694c79c2a85bdccd654b5f53de6bf3f458` found `ValueError: invalid literal for int() with base 10: ''` from `- * * * *`. The runner's replay/minimization path reproduced it against that pre-fix parser, retained the same 9-byte input as the minimized case, then replayed it against the fix without reproducing the crash. The precise input is covered by parameterized recurrence tests and committed as `fuzz/corpus/cron/regression-empty-bound`.

The run reports were saved outside the checkout for this work; they are not source corpus and are not automatically committed. These bounded campaigns found no additional issues after the parser fix; the counts are evidence for only these two targets and budgets, not a claim of exhaustive input exploration.

## Limits and decision

This historical pilot demonstrates one engine and two targets; it is not exhaustive and does not establish that all repository parsers are fuzz-safe. Phase 9 orchestration and Phase 10 CI integration are now implemented; the dedicated CI lanes run only the reviewed target matrix under bounded budgets. CI acceptance requires valid completion evidence and rejects findings, timeouts, infrastructure failures, unsupported results or missing reports. No result is a claim of exhaustive exploration.

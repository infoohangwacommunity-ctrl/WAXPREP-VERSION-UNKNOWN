# Contributing to WaxPrep

**Status:** Active — contributor workflow
**Role:** Procedural. How to set up, branch, test and submit a change.

This document tells you *how* to work here. It does not restate engineering
rules; those live in one place:

| You need | Read |
|---|---|
| Mandatory engineering rules | [`docs/ENGINEERING-STANDARDS.md`](ENGINEERING-STANDARDS.md) |
| Package boundaries and dependency direction | [`docs/ARCHITECTURE_BOUNDARIES.md`](ARCHITECTURE_BOUNDARIES.md) |
| Documentation rules and truth labels | [`docs/DOCUMENTATION_GOVERNANCE.md`](DOCUMENTATION_GOVERNANCE.md) |
| Repository working agreement (incl. for agents) | [`AGENTS.md`](../AGENTS.md) |
| Test layout and CI categories | [`tests/README.md`](../tests/README.md) |
| Settings catalogue | [`docs/CONFIGURATION_REFERENCE.md`](CONFIGURATION_REFERENCE.md) |

There is no "README is the source of truth for everything" shortcut. Each
subject has one authoritative document; the map is in
`DOCUMENTATION_GOVERNANCE.md`.

---

## 1. Before you start

1. Read the brief or issue that defines your scope.
2. Sync and record your baseline:

   ```bash
   git switch main
   git pull --ff-only
   git rev-parse HEAD          # record this SHA
   git status                  # must be clean before you begin
   ```

3. Read the documents that govern the subsystem you will touch (see the table
   above). Do not read the whole docs tree; read the ones that own your subject.
4. If `main` has moved since your brief was written, check whether the brief is
   still accurate before applying it.

## 2. Development setup

**Prerequisites**

- Python **3.14** — the version CI runs. 3.15+ is not supported until
  dependencies resolve and CI tests it.
- [uv](https://docs.astral.sh/uv/) for dependency management.

```bash
uv sync --extra dev      # dev extra also installs the telemetry extra
```

Optional: `cp .env.example .env`. The defaults work for development.

## 3. Branch and commit

```bash
git switch -c <type>/<short-scope>      # e.g. docs/governance-remediation
```

- Keep one PR coherent. Separate broad documentation restructuring from
  behavioural/implementation changes where practical (see
  `docs/ENGINEERING-STANDARDS.md` §16).
- Commit messages: a short imperative subject, a body that says *what* and
  *why*, and no secrets.
- Do not commit generated artefacts, `.venv/`, caches or `.env`.

## 4. Run the checks

```bash
make check
```

`make check` runs: ruff lint, ruff format check, mypy (strict), Import Linter,
contract check, semgrep, the hardcoding detector, lockfile check, supply-chain
gate, CI workflow audit, local Markdown-link and documentation-index check,
repository inventory, tests,
and one aggregate coverage threshold of `fail_under = 100`, with branch measurement
and the configured omissions.

Individual targets, if you want to iterate faster:

```bash
make lint          # ruff check src/ tests/ migrations/
make format        # ruff format --check
make type          # mypy src/ migrations/
make import-linter # architecture contracts
make contracts     # schema + compatibility
make docs-check    # Markdown links + complete docs index
make test          # full suite
make coverage      # suite with coverage gate
```

`just check` and `make check` include the same blocking checks, including `docs-check`.

**`make check` is not identical to CI.** CI additionally runs a smoke test,
generates evidence artefacts and makes an acceptance decision bound to the exact
commit (§6). A local green run is necessary, not sufficient.

## 5. Change discipline

- Touch only what your task requires. Do not "clean up" adjacent code, reformat
  unrelated files, or modernise syntax in files you are only reading.
- If you find an unrelated defect, record it separately with evidence. Do not
  fix it inside an unrelated change.
- Run `git diff` and review the whole thing before committing — including files
  you did not intend to change. `ruff format` on Markdown, editor reflow and
  line-ending changes are common accidental noise; revert them.
- A change is not complete until you have reviewed the documentation it affects
  (rule 8 in `ENGINEERING-STANDARDS.md`).

## 6. Continuous integration and acceptance

`.github/workflows/quality-gate.yml` runs the quality systems, then decides
acceptance from recorded evidence.

When changing anything CI runs:

1. Keep every action reference pinned to a full 40-character commit SHA.
2. Keep the top-level `permissions: contents: read`. The only exception is
   `dependency-review.yml`, which also needs `pull-requests: read` to read the
   PR dependency diff.
3. A new blocking job needs a positive `timeout-minutes`, an evidence step
   (`--job <id> --class blocking`), an evidence upload (`ci-evidence-<id>` from
   `ci-evidence/`), an entry in `REQUIRED_JOBS`, and a place in
   `ci-acceptance.needs`. The workflow audit checks all five.
4. Never replace `set -euo pipefail` with `|| true`, and never move a blocking
   check to the advisory class to obtain a green run.

Audit before pushing:

```bash
uv run python -m waxprep.ci.cli audit      # workflow integrity
uv run pytest tests/regression -q          # acceptance-enforcement tests
```

Acceptance is not a claim in a pull request. It exists only when the workflow
has executed for that exact commit and the acceptance job has succeeded. See
[`docs/CI_ACCEPTANCE_POLICY.md`](CI_ACCEPTANCE_POLICY.md).

### Branch protection on `main`

The desired state is committed in
[`.github/branch-protection.json`](../.github/branch-protection.json) so changes
are reviewable. It lists `CI Acceptance — Independent Evidence Verification`
as a required check, blocks force-pushes and deletion, requires no reviewer,
and leaves `enforce_admins` off. This is a declaration, not evidence that the
live GitHub settings match; rulesets and bypass privileges also require
independent verification. See
[`docs/CI_OPERATIONS.md`](CI_OPERATIONS.md#9-required-checks-in-branch-protection).

```bash
# Does live GitHub match the committed policy? Exits 1 and prints DRIFT lines.
uv run python -m waxprep.ci.cli protection --repository <owner>/<repo>

# Show the PUT body without sending it:
uv run python -m waxprep.ci.cli protection --repository <owner>/<repo> --apply --dry-run

# Apply it (token needs Administration: write on this repository):
uv run python -m waxprep.ci.cli protection --repository <owner>/<repo> --apply
```

Do not change the declared policy without a recorded reason and owner review.
The check command compares selected live branch-protection fields to the
declaration; `tests/regression/test_ci_protection.py` exercises comparisons
against synthetic settings, not live GitHub. A failed or ambiguous API query
requires investigation rather than an assumption about the live state.

## 7. Configuration changes

When a new integration needs configuration:

1. Add the setting to `Settings` in `src/waxprep/config.py`.
2. Add validation appropriate to the type.
3. Add tests for the default, the override and the validation failure.
4. Update [`docs/CONFIGURATION_REFERENCE.md`](CONFIGURATION_REFERENCE.md) and
   `.env.example`.
5. Do not add settings for components that do not yet exist.

Tests in `tests/configuration/` must be isolated from the developer's real
environment. Use the `isolated_env` fixture to strip `WAXPREP_*` variables, then
`monkeypatch.setenv()` the values the test needs. Never rely on the host
environment.

## 8. Open a pull request

Use the repository template (`.github/pull_request_template.md`). It requires:

- a scope statement;
- a documentation-impact statement — either the documents you updated, or a
  reason none are affected;
- the checks you actually ran and their results;
- the final commit SHA.

Before requesting review, run
[`docs/PR_REVIEW_CHECKLIST.md`](PR_REVIEW_CHECKLIST.md) against your own diff.

## 9. Questions

Open an issue for architecture questions, boundary clarifications and feature
proposals. Before asking, check the document that owns the subject (the table in
§1) and the tests — they show intended behaviour.

## License

By contributing, you agree that your contributions are licensed under the MIT
License. See [`LICENSE`](../LICENSE).

# CI Security

**Status:** Active — authoritative guidance.

The CI workflow is part of the security boundary: whoever can change it can
change what "accepted" means. This document records the controls and the
reasoning behind them.

## 1. Permissions

The workflow declares `permissions: contents: read` at the top level; no job
adds permissions. Nothing in the pipeline pushes, comments, creates releases or
writes to the repository. Artifact upload/download is handled by the runner's
own token and needs no extra scope.

The separate `Dependency Review` workflow needs to read the pull request's
dependency diff. Its least-privilege permission set is therefore
`contents: read` **plus** `pull-requests: read`. Without the latter, the action
fails with `HTTP 403 Forbidden`. It still does not write to the repository, and
it runs on `pull_request` with no secrets.

The action also depends on GitHub's **dependency graph** for the repository. If
the graph is disabled, both the compare API and the SBOM API return 403/404 even
when the workflow permissions are correct. Enable the dependency graph (and
Dependabot alerts) in repository security settings; this is a repository
configuration prerequisite, not a code change.

The workflows use `pull_request` rather than `pull_request_target` for PRs.
Fork token and secret access also depends on repository and organization settings;
review the effective configuration and each job before relying on that boundary.
Do not infer protection for untrusted artifacts or expressions from the trigger alone.

## 2. Action pinning

Every third-party action is pinned to a full 40-character commit SHA:

| Action | Pinned commit |
| --- | --- |
| `actions/checkout` | `3d3c42e5aac5ba805825da76410c181273ba90b1` |
| `actions/setup-python` | `6d4fd22b20465ccc0f7354476588e8df7c9ca0e0` |
| `astral-sh/setup-uv` | `36300bab3f61b84e19f32b6bd26b7897f3c7e951` |
| `actions/cache/restore` | `55cc8345863c7cc4c66a329aec7e433d2d1c52a9` |
| `actions/cache/save` | `55cc8345863c7cc4c66a329aec7e433d2d1c52a9` |
| `actions/upload-artifact` | `cf430e030ddbb5b0abf93d22962f4752f3646cd9` |
| `actions/download-artifact` | `018cc2cf5baa6db3ef3c5f8a56943fffe632ef53` |
| `actions/dependency-review-action` | `bbc44d14a204704ccc493733616cd1e93a0321ec` |

Tags are mutable. The current `uv run python -m waxprep.ci.cli audit` checks
references matching its line-based `uses:` pattern; it does not establish that
all valid workflow syntax was assessed. A full SHA identifies bytes, not the
intended action repository or the safety of those bytes. Dependabot is configured
for the `github-actions` ecosystem; review each proposed update.

### Audit policy and limitations

The current auditor reads workflow paths from the mutable worktree. It does not
bind those reads or other scanners to the same immutable commit snapshot. It
checks presence of top-level permissions, not every effective job permission,
and parses YAML with `safe_load`; this is not a full GitHub Actions grammar or
security analysis. It does not prove safe artifacts or expressions, action
provenance, repository settings, or race-free file reads.

A proposed hardening would conservatively reject duplicate
keys, aliases, unsupported event and permission shapes, and `pull_request_target`,
check job-level permissions and require the primary workflow. Its proposed
Dependency Review read exception is narrowly scoped. These are proposed policy
checks, **not guarantees of the current auditor**. A candidate would still need
immutable, root-confined inputs and scanner binding before it could support an
acceptance-boundary claim.

## 3. Cache integrity

- The uv cache key includes `hashFiles('uv.lock')` and the runner OS. An exact
  lockfile-key miss can still restore a same-OS prefix match through `restore-keys`;
  it is not necessarily a cold cache. Do not put credentials in cache paths.
- The `quality-setup` job uses `uv sync --extra dev` without `--frozen` on a
  cache miss; other job commands and extras vary. Consult the current workflow
  rather than assuming every job performs the same frozen sync. The separate
  lockfile checks described below are not proof of a particular hosted run.
- The cache stores package downloads, never the project's virtual environment
  or build output. Feature-branch pushes and same-repository PRs may populate
  branch-scoped caches; fork PRs cannot write the default-branch cache. Cache
  contents are not themselves acceptance evidence. The pipeline contains frozen
  syncs, lockfile checks and an audit; verify each job and run independently rather
  than assuming universal behavior or cache authenticity. Exploration jobs run
  with no secrets, no write token and `persist-credentials: false`.
- Exploration artifacts and PR-produced inputs are untrusted data. Acceptance
  parses JSON and validates schema, commit/run identity, target, budget, tool
  version, paths, file counts, size bounds and SHA-256; it never executes those
  artifacts. A hash establishes byte identity, not correctness of the engine's
  measurement.
- Atheris's runner proves its seccomp network-syscall denial and resource bounds
  in its isolated child. Mutmut uses its existing reviewed target/test adapter
  and isolated commit checkout; the CI token is read-only and no credentials are
  passed to the child. This does not claim a complete filesystem/network sandbox
  for the mutmut process.
- `uv lock --check` runs in `quality-gate` and `supply-chain-evidence`, so the
  lockfile cannot drift from `pyproject.toml` unnoticed.

## 4. Execution integrity

- Blocking checks run under `set -euo pipefail`; a failure aborts the job instead
  of being masked by a later command.
- Advisory jobs use `continue-on-error: true` on the tool step and record the
  step's **outcome**, so an advisory failure is visible in evidence instead of
  being hidden by `|| true`.
- Every job has `timeout-minutes`; a hung check becomes a failure, not an
  indefinite run.
- `ci-acceptance` runs under `if: always()`, so it still reports when upstream
  jobs fail — it never inherits a green status.
- Required reports are validated by content, not by existence.

## 5. Supply-chain and workflow scanning

The Stage 09 gate (pip-audit, lockfile hashes, source restrictions, licence
policy, OSV malicious-package intelligence) runs inside `quality-gate` as a
blocking control, and `Dependency Review` covers pull-request dependency
changes separately.

### Zizmor and OpenSSF Scorecard — evaluation

Both were evaluated for Stage 10 and **deferred**, not adopted:

- **Zizmor** (GitHub Actions security scanner) would add a deeper static analysis
  of workflow expressions, taint of untrusted inputs and permission scope. It is
  a separate Rust toolchain, which needs its own pinned install and update path.
  Its most immediately relevant checks for this repository — mutable action
  references, missing `permissions`, dangerous `pull_request_target` usage — are
  partially checked by `waxprep.ci.workflows`; its syntax and trust-boundary
  limitations above require further work and adversarial testing.
- **OpenSSF Scorecard** assesses repository-level practices (branch protection,
  review requirements, token permissions, signed releases). Its findings depend
  on live GitHub settings and repository practices; the committed policy file
  alone does not establish those settings. A score describes repository practice
  rather than proving this commit's quality.

Both remain recommended for a later, dedicated security stage, where the
toolchain, pinning strategy and the repository-policy decisions they measure can
be addressed together. Neither is required for Stage 10's acceptance guarantee.

## 6. Reporting a CI security problem

Treat a mutable action reference, an unexpected permission grant, a secret
reference or a workflow expression that interpolates untrusted input into a
`run:` block as a security defect. Fix it in a dedicated change, not as part of
an unrelated pull request, and add a regression test where the workflow audit
can express the rule.

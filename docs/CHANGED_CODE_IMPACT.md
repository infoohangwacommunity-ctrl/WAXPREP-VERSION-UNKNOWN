# Changed-Code Impact Analysis

**Status:** Supported — deterministic local analysis of two committed Git trees
**Role:** Authoritative — changed-file classification, Python import impact, and report semantics
**Scope:** The behavioral-assurance programme’s changed-code impact-analysis phase. This document describes the implemented CLI and its limits; it is not the CI acceptance policy.

## Purpose and safety boundary

`waxprep.ci.cli impact` compares two committed trees, classifies every changed path, and estimates affected Python modules, contracts, and candidate tests. Its output helps reviewers and later exploration orchestration prioritize work. It is **not** a test-selection authority: it never makes changed-line coverage equivalent to behavioural safety, and it never says repository-wide deterministic checks can be skipped.

The local `make check` / full CI suite remains repository-wide. The `exploration-changed-code` CI job now invokes the changed-code lane, which builds an impact report and emits commit-bound exploration evidence. The report remains a prioritization aid; see the CI acceptance policy for current evidence requirements. This document does not establish that hosted branch protection is configured or that the lane passed on a particular commit.

## Run it

Use two full commit object IDs that are available in the local repository. Branch names and abbreviated hashes are deliberately rejected, so a report cannot quietly change when a ref moves.

```bash
make impact BASE=<full-base-sha> HEAD=<full-head-sha>
```

Or write the JSON report to a chosen path:

```bash
uv run python -m waxprep.ci.cli impact \
  --root . \
  --base <full-base-sha> \
  --head <full-head-sha> \
  --output artifacts/impact-report.json
```

The JSON report includes its format, classifier, and inventory-policy versions; both exact commit IDs; file changes and their old/new path classifications; changed and reverse-dependent Python modules; affected contracts; candidate tests; verification methods; unresolved imports; completeness; and the requirement to keep repository-wide deterministic checks. Results are sorted and JSON is written with stable keys.

Exit status is `0` when analysis completed with all changed paths classified and no unresolved project dependencies, `1` for incomplete analysis or invalid/unavailable Git input. If analysis is incomplete and `--output` is set, the report is still written so the reason is inspectable. Missing base history is an error—not an empty diff.

## File classification

Impact analysis shares the `ClassifierRegistry`, verification methods, and `InventoryPolicy` from `waxprep.ci.inventory`; there is no second path-pattern inventory. The inventory report exposes semantic categories as well as verification methods. Its serialized version and inventory-policy version are `2`; the classifier version is `3` after the maintenance-tool rule was extended to nested `scripts/` packages. The impact report has its own version.

Categories include Python production, Python tests, contracts, schemas, configuration, workflows, documentation, and explicit generated/reviewed/unclassified and binary/submodule categories. A rename retains both paths and classifies the old path from the base tree and the new path from the head tree. A deletion is classified using the base tree. Generated paths remain visible. A path without a rule or reviewed disposition is `unclassified` and makes the impact analysis incomplete.

Git status and paths are parsed from NUL-delimited output. Rename detection uses Git's similarity-based rename reporting; if Git does not classify a move as a rename, both the deletion and addition remain visible. Changed paths not present in the tree they claim to belong to receive an explicit unclassified record and make the report incomplete.

## Python dependency analysis

The analyzer reads committed blob objects from the compared trees and parses Python using `ast`; it does not import or execute repository modules. It includes production modules, tests, `conftest.py`, and other parseable repository Python files. Absolute and relative imports and literal dynamic imports are considered, including calls in function decorators, defaults, parameter annotations, return annotations, and bodies. The analyser tracks direct calls, aliases introduced by `import importlib as ...`, and aliases introduced by `from importlib import import_module as ...`. It resolves those aliases against lexical scope bindings, including parameters, local assignments, nested function scopes, `global`/`nonlocal` declarations, and comprehension targets, so a shadowing local name is not mistaken for an imported loader. A literal target adds an import edge; a non-literal target is reported as unresolved and makes analysis incomplete when it occurs in changed or affected code. Reverse dependency closure is calculated against the union of the base and head graphs, so deleted and renamed modules retain their old importers in the impact result. This remains static, scope-level analysis rather than Python execution: runtime namespace mutation, `exec`, arbitrary wrappers, and flow-dependent rebinding cannot be fully resolved.

For a changed contract module or schema, the report includes affected contract paths, tracked schema/baseline/compatibility files, and contract tests. Candidate tests are only likely tests identified by imports and repository path categories; they are not a claim of exhaustive behavioural impact.

## Incompleteness and limitations

All unresolved import and dynamic-import diagnostics from the compared repository trees are kept in the report. A diagnostic makes the *changed-area* analysis incomplete when its source is one of the changed paths or an affected Python module; unrelated pre-existing dynamic-import patterns remain visible but do not make every otherwise unrelated change incomplete. A changed path without a classification, diff/tree disagreement, unmappable changed Python path, parse failure in changed/affected code, unresolved project import in changed/affected code, or dynamic import with a non-literal target there blocks a complete report. Unknown Git statuses also remain visible and block a complete report. Missing or shallow history fails explicitly instead of silently falling back to a partial diff.

Static imports cannot find every runtime dependency: reflection, plugin discovery, environment-selected imports, entry points, and arbitrary computed imports may be invisible. The report states this limitation on every run. A complete report means the supported static analysis found no known gap; it does **not** mean all program behavior has been explored.

## Required checks

- Run the focused candidate tests as an additional investigation, not instead of the complete test suite.
- Keep the repository-wide deterministic checks, including full-source statement and branch coverage, enabled.
- Do not use changed-line coverage as the gate or as proof of behavioural safety.
- Treat unresolved imports, missing history, unclassified files, and malformed reports as incomplete/failing analysis, never as success.

## Implementation files and tests

- `src/waxprep/ci/impact.py` — committed-tree diff, classifications, import graph, reverse impact, report contract.
- `src/waxprep/ci/inventory.py` — shared classification categories and inventory report version.
- `src/waxprep/ci/cli.py` — `impact` command.
- `tests/regression/test_ci_impact.py` — temporary-repository, parser, dependency, CLI, and failure-mode regressions.
- `tests/regression/test_ci_inventory.py` — inventory classification/report regression coverage.

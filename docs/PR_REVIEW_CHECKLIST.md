# PR Review Checklist — WaxPrep

**Status:** Active — operational pre-merge checklist
**Role:** Procedural. Use this against the actual diff before approving or
merging. It does not define the rules it checks; see
[`docs/ENGINEERING-STANDARDS.md`](ENGINEERING-STANDARDS.md) and
[`docs/ARCHITECTURE_BOUNDARIES.md`](ARCHITECTURE_BOUNDARIES.md).

Tick each item against the real diff. If you cannot tick an item, that is a
finding, not a note.

---

## 1. Scope

- [ ] The change implements the assigned stage, issue or task — nothing beyond
      it.
- [ ] No unrequested future capability (dashboard, cost control, hosting
      administration, tutor behaviour, messaging integration, workflow engine,
      APIs) was added.
- [ ] Unrelated defects found while working were recorded separately, not fixed
      here.
- [ ] Unrelated formatting, reflow or line-ending churn is not in the diff.

## 2. Correctness and behaviour

- [ ] Behaviour matches the brief, not merely the author's summary.
- [ ] Failure modes are handled: invalid input, missing dependency, concurrent
      access, cancellation, partial failure.
- [ ] No new swallowing of exceptions, unbounded retry, or silent fallback that
      hides a real failure.
- [ ] Public behaviour changes are reflected in the documents that own them.

## 3. Types and static analysis

- [ ] Public functions and methods are fully annotated.
- [ ] `mypy` (strict) passes.
- [ ] No new `# type: ignore` without a reason comment.
- [ ] No new `Any` where a concrete or `Protocol` type is available.

## 4. Error handling

- [ ] Errors use the typed taxonomy in `src/waxprep/errors/`.
- [ ] Category→HTTP mapping is unchanged, or
      [`docs/ERROR_HANDLING.md`](ERROR_HANDLING.md) and its tests are updated.
- [ ] Cancellation (`CancelledError`) is not swallowed.
- [ ] Broad `except` has a comment explaining why the failure must not escape.

## 5. Documentation

- [ ] The PR contains a documentation-impact statement with a reason, not a
      blank or "N/A".
- [ ] Every affected document under `docs/`, the root `README.md` or
      `tests/README.md` is updated.
- [ ] Source docstrings describe current responsibilities; a stage number is historical context, not the module's current contract.
- [ ] No comment describes removed behaviour or obsolete package ownership.
- [ ] `python scripts/check_documentation.py` passes: local Markdown links, complete docs index, and status metadata against each index role are checked. Commands and config examples match the code.
- [ ] No truth-label violation: a protocol/seam is not described as a shipped
      capability; a bounded guarantee states its scope.

## 6. Boundary rules

**Golden rule:** dependencies flow inward. Inner packages must not import outer
packages. The table below is a summary — `.importlinter` is the authority and
`make import-linter` (11 active contracts; IDs 1 and 3–12) is the executable check. Contract ID 2 is explicitly disabled and is not counted.

| Package | May import | Must not import |
|---|---|---|
| `core/` | standard library | any `waxprep.*` infrastructure, FastAPI, SDKs |
| `registries/` | registry base, typing | concrete adapters, composition, background, scheduling |
| `adapters/` | registry protocols (structural), SDKs | registry internals, composition, background, scheduling |
| `contracts/` | stdlib, Pydantic | composition, lifecycle, background, scheduling |
| `composition/` | most packages, by design | — (must not be imported by inner packages) |
| `lifecycle/` | contracts, errors, observability | composition, background, scheduling |
| `background/` | contracts, lifecycle, errors, registries | scheduling |
| `scheduling/` | contracts, lifecycle, errors, observability, background (handoff) | background internal execution |

Review checks:

- [ ] Does `core/` import from `adapters/`, FastAPI or an SDK? → **REJECT**
- [ ] Does `adapters/` import from `core/`? → **REJECT**
- [ ] Does `contracts/`, `background/` or `scheduling/` import `composition/`? → **REJECT**
- [ ] Does `scheduling/` import the ASGI entrypoint or `config`? → **REJECT**
- [ ] Does `registries/` decide which adapter is used, instead of looking it up? → **REJECT**
- [ ] Does a conceptual diagram (`interfaces/infrastructure/domain`) get presented as the actual layout? → **REJECT**

## 7. Composition and lifecycle

- [ ] Adapter selection and graph assembly are in `composition/`, not in
      `registries/`, a service locator or module-level globals.
- [ ] No second composition root or parallel registry.
- [ ] Lifecycle owns ordered init, rollback, readiness and release; it does not
      select implementations.
- [ ] New resources have exactly one owner that releases them.
- [ ] No unowned background task.

## 8. Contracts

- [ ] Contract changes are typed, immutable, and versioned appropriately.
- [ ] Backwards-incompatible changes have a recorded compatibility decision and
      a boundary test.
- [ ] Generated schemas under `contracts/schemas/` were regenerated by the tool,
      not hand-edited, and the drift check passes.

## 9. Configuration and secrets

- [ ] New settings are in `Settings`, typed, validated, and documented in
      [`docs/CONFIGURATION_REFERENCE.md`](CONFIGURATION_REFERENCE.md) and
      `.env.example`.
- [ ] No setting was added for a component that does not exist.
- [ ] No secret, token, key or real user data in code, tests, fixtures, docs or
      screenshots.
- [ ] Secrets remain `SecretStr` and cannot be logged or serialised.

## 10. Tests

- [ ] New behaviour has tests that prove it, including important failure modes.
- [ ] New guard clauses and branches are covered (`fail_under = 100`, line and
      branch).
- [ ] Defect fixes add a regression test in `tests/regression/` that names the
      bug.
- [ ] No test was deleted, skipped, or had its assertion weakened to pass.
- [ ] No coverage, lint or type threshold was lowered.

## 11. CI acceptance and evidence

- [ ] The PR links a `CI — Quality Gate` run for the **exact HEAD commit**, and
      `CI Acceptance — Independent Evidence Verification` succeeded.
- [ ] Every blocking job's evidence record says `success`; a skipped or
      cancelled check is not claimed as passing.
- [ ] An earlier accepted run was not reused for a newer commit.
- [ ] No blocking check was made advisory. `pyright` and `vulture` remain the
      only advisory jobs.
- [ ] Any workflow change references full commit SHAs, not tags.
- [ ] `uv run python -m waxprep.ci.cli audit` is clean.
- [ ] Advisory reporting is honest: a tool that never executed shows as
      `not-executed` or `infrastructure-failure`, never `passed`.
- [ ] `tests/regression/test_ci_*.py` still prove that skipped, cancelled,
      failed, missing, malformed and stale evidence are rejected.

## 12. Hardcoding detection (protected modules)

When modifying code in protected modules (`waxprep.messaging`,
`waxprep.context`, `waxprep.services`):

- [ ] No fixed-string comparison against input — WHD-001 (HIGH, blocking)
- [ ] No vocabulary membership test — WHD-002 (HIGH, blocking)
- [ ] No fixed if/elif decision tree — WHD-003 (MEDIUM, review)
- [ ] No regex phrase detection — WHD-004 (MEDIUM, review only)
- [ ] No word-to-action dictionary lookup — WHD-005 (MEDIUM, review)
- [ ] No predetermined string response — WHD-007 (MEDIUM, review)
- [ ] No hardcoded vocabulary — WHD-008 (MEDIUM, review)

Specification: [`docs/DETECTOR_SPECIFICATION.md`](DETECTOR_SPECIFICATION.md).

## 13. Review hygiene

- [ ] I reviewed the whole diff, not only the main file.
- [ ] I verified the documentation-impact statement rather than trusting it.
- [ ] I ran the change, or confirmed the author's reported run, rather than
      assuming it works.
- [ ] The completion report is factual: checks actually run, results, known
      limitations, final SHA.

### Smell-test questions

1. Could this be tested without infrastructure? Then it probably belongs in a
   pure module.
2. Does this file know about a concrete adapter it should not?
3. Could I swap this component without editing unrelated code?
4. Is anything hardcoded that should be configuration?
5. Does this introduce a new dependency direction? Is it inward?
6. Is any claim stronger than the mechanism that supports it?

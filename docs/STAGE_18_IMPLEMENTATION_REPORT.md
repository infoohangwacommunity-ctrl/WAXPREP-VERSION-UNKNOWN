# Stage 18 Implementation Report — Dependency Injection and Composition

**Status:** Historical — records an earlier implementation or design; not current authority.

**Base:** `6ef9085` (main).
**Scope:** explicit typed composition, provider graph, lifetimes, typed bundles,
registry implementation selection and Stage 16 integration.
**Not implemented:** product components, transports, infrastructure, IoC framework.

---

## 1. What was implemented

| Area | Result |
|---|---|
| Composition root | `CompositionRoot` is the only production assembly/selection point |
| Typed graph | `ProviderSpec`/`DependencyGraph` with missing/cycle/lifetime checks |
| Injection | Constructor/factory values in declared dependency order |
| Bundles | `AdapterSelection`, immutable `ApplicationDependencies` |
| Lifetimes | PROCESS/APPLICATION/REQUEST/OPERATION policy and compatibility |
| Lifecycle | `configuration -> composition -> registries -> telemetry` via Stage 16 |
| Registries | Production path registers adapters selected by composition |
| Overrides | Explicit per-build values for tests; no global monkey-patching |
| Static enforcement | import-linter, AST boundaries, Semgrep concrete-adapter rule |
| Docs | architecture, testing and this report |

## 2. Decisions and answers

- **Manual composition vs third-party container:** explicit typed composition.
  Dishka/Dependency Injector remain evaluated future options only; no dependency
  is added.
- **What is the composition root?** `waxprep.composition.CompositionRoot`; it
  selects concrete implementations, validates the graph and returns the typed
  bundle. It contains no business logic.
- **How is the graph represented?** Typed `ProviderSpec` nodes keyed by Python
  type, with factories, declared dependencies and lifetimes. Not a string-keyed
  dictionary.
- **Constructor or factory injection?** Both: graph factories construct values;
  components receive dependencies as constructor arguments. Components never
  look up a container.
- **Application vs process lifetime?** Settings are PROCESS; registries,
  selected adapters, lifecycle and supervisor are APPLICATION; request/operation
  are validated future scopes. Longer-lived providers cannot depend on shorter
  ones.
- **Lifecycle ownership?** Stage 16 remains authoritative. Composition runs as a
  mandatory component; registries register selected adapters; telemetry uses the
  assembled settings; release is reverse-order and failure-isolated.
- **Registries and implementation selection?** The composition root selects
  adapters. Registries keep registration/lookup. `register_defaults()` is legacy
  convenience only; production startup is tested to never call it.
- **Test overrides?** `CompositionRoot(..., overrides={Type: value})` and explicit
  `AdapterSelection`; no global container.
- **Cycle detection?** DFS with path diagnostics; missing providers report the
  requiring provider.
- **Static enforcement?** Import-linter contracts 7/8, AST adapter/global checks
  and Semgrep `waxprep-concrete-adapter-import`; each has adversarial tests.
- **FastAPI dependence?** FastAPI remains an HTTP boundary. Docker-independent
  bundles let future workers receive dependencies from the same composition root
  without adopting FastAPI DI.
- **Future workers?** They can call the same composition root and receive a
  purpose-specific typed bundle; no second application architecture is required.

## 3. Added files

```
src/waxprep/composition/__init__.py
src/waxprep/composition/application.py
src/waxprep/composition/bundles.py
src/waxprep/composition/errors.py
src/waxprep/composition/graph.py
src/waxprep/composition/lifetimes.py
src/waxprep/composition/root.py
src/waxprep/composition/state.py
tests/unit/test_composition_graph.py
tests/integration/test_composition_root.py
tests/architecture/test_composition_concrete.py
docs/DEPENDENCY_INJECTION_AND_COMPOSITION.md
docs/COMPOSITION_TESTING.md
docs/STAGE_18_IMPLEMENTATION_REPORT.md
```

**Modified**

```
src/waxprep/main.py                thin entrypoint; delegates assembly to composition
src/waxprep/registries/*.py        legacy default selector documented
.importlinter                      composition isolation contracts 7/8
.semgrep/config.yml                concrete-adapter import rule
tests/architecture/test_boundaries.py  composition boundary rules
tests/integration/test_final_coverage.py  readiness fixture no longer patches register_defaults
tests/lifecycle/test_lifecycle.py  four-component graph expectations
README.md, docs/ARCHITECTURE_BOUNDARIES.md,
docs/ENGINEERING-STANDARDS.md, docs/PR_REVIEW_CHECKLIST.md,
tests/README.md, pyproject.toml
```

## 4. Tests added

- Provider validation: type/factory/duplicate deps/empty name.
- Graph: duplicates, names, missing dependency, self/multi-node cycles,
  lifetime violations, valid lifetimes, dependency order, overrides, unknown
  overrides, scope rejection, factory failure, concurrent builds.
- Composition root: default typed bundle, fresh app-scope instances, explicit
  adapter selection, registry overrides, invalid adapter selection, settings
  property.
- Application: production startup does not call `register_defaults`, composition
  override, two-app isolation, composition failure rollback, state reset,
  four-component registration, missing-dependency error paths.
- Static: concrete adapter imports, global graph/service-locator instances,
  adversarial synthetic cases, import-linter boundaries.

## 5. Local results

| Gate | Result |
|---|---|
| ruff / format | PASS |
| mypy strict | PASS (82 files) |
| import-linter | 7 contracts kept |
| contract drift + compatibility | PASS |
| Semgrep (13 rules) | 0 findings |
| hardcoding detector | 0 blocking |
| supply chain | PASSED |
| workflow audit | PASSED |
| pytest | **1352 passed, 1 skipped, 9 xfailed** |
| coverage | **100.00%** (5,144 statements, 0 missed) |

## 6. Limitations / deferred

- Request/operation lifetimes are policy and validation only; no request-scoped
  product component exists. A real request scope will be added with the first
  such component.
- Factories are synchronous constructors. Asynchronous resource initialization
  remains Stage 16's component lifecycle, avoiding two competing async managers.
- No third-party IoC container; Dishka/Dependency Injector remain future options.
- No dynamic plugin discovery, service locator, transport, database, Redis,
  worker or product component was introduced.
- `register_defaults()` remains as legacy convenience; production code is
  enforced not to call it, but the method is not removed to avoid breaking the
  foundation tests/embedding code in this stage.

## 7. CI evidence

**Implementation commit:** `06e43af027674a423a2e95b29e29e64238e5ad99`.

| Workflow | Result | Run |
|---|---|---|
| CI — Quality Gate | success | https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/actions/runs/46120103931 |
| Dependency Security | success | https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/actions/runs/46120103898 |

The quality-gate run includes the Stage 17 contract drift/compatibility checks,
Stage 18 architecture boundaries, Semgrep concrete-adapter rule, and the full
test/coverage suite. These are commit-bound results, not local claims.


## 8. Correction pass (post-review)

The independent review accepted the architecture and required five focused
corrections.

### 8.1 Architecture boundaries document

`docs/ARCHITECTURE_BOUNDARIES.md` now documents the composition root as the
authoritative production implementation-selection boundary, adds the composition
package and import rules, and marks `register_defaults()` as legacy-only while
preserving its historical explanation.

### 8.2 Entrypoint description

`src/waxprep/main.py` now describes Stages 01–18, the thin ASGI boundary and the
Stage 16/18 assembly/lifecycle split.

### 8.3 Factory/dependency signature validation

`ProviderSpec` validates the factory signature at registration:

- required positional parameters cannot exceed declared dependencies;
- declared dependencies cannot exceed accepted positional parameters unless the
  factory accepts `*args`;
- required keyword-only parameters are rejected because dependencies are supplied
  positionally;
- uninspectable builtins/callables are not rejected early, but construction
  still fails loudly if arguments are incompatible.

`ProviderSignatureError` (WAX-6006) reports the provider and counts.

### 8.4 Future lifetime-scope rule

The selected policy is a separate graph/composition entrypoint per scope. An
application graph rejects any request/operation provider, even an unrelated one.
A future request graph may include application-scoped values. Regression tests
pin both behaviours, and `lifetimes.py`, the architecture docs and testing docs
state the rule.

### 8.5 Shallow bundle immutability

`ApplicationDependencies` documents and tests shallow immutability: fields cannot
be replaced; contained registries/lifecycle/supervisor stay application-owned
and mutable under their own rules.

### 8.6 Correction tests

Signature mismatch branches, varargs/defaults, uninspectable callables,
application/request scope policy, shallow bundle immutability, and the stale
entrypoint/architecture documentation are covered by tests. The final local
suite is 1,352 passed, 1 skipped, 9 xfailed, 100% coverage (5,144 statements).

### 8.7 Correction CI evidence

**Correction commit:** `eba36119fd1e3cc6ba6877c2ebb3e2bd5b92c9cd`.

| Workflow | Result | Run |
|---|---|---|
| CI — Quality Gate | success | https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/actions/runs/46122716253 |
| Dependency Security | success | https://github.com/infoohangwacommunity-ctrl/WAXPREP-VERSION-UNKNOWN/actions/runs/46122716263 |

These runs are bound to the correction commit and include the updated
architecture-boundary checks, factory-signature tests, lifetime-scope policy
tests and the full suite/coverage gate.

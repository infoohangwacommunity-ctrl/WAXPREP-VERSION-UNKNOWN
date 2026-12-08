# Composition Testing (Stage 18)

**Status:** Active — procedural guidance.

---

## 1. Required categories

| Category | What representative tests exercise |
|---|---|
| Construction | Components receive the correct objects |
| Interface | Selected adapters satisfy their Protocols |
| Isolation | Selected separately constructed apps receive separate dependency bundles |
| Override | Tests substitute registries/adapters without globals |
| Lifetime | Longer-lived providers cannot depend on shorter ones |
| Cleanup | Selected lifecycle and registry cleanup paths |
| Circular dependency | Cycles are rejected with a path |
| Missing dependency | Incomplete graphs cannot assemble |
| Concurrency | Selected concurrent graph builds receive distinct instances |
| Failure injection | Selected failed compositions do not return a dependency bundle |
| Static architecture | Inner packages cannot import composition/adapters |

## 2. Graph invariants

Tests assert:

- duplicate provider types and names are rejected;
- factory signature mismatches (too few/many positional arguments, required
  keyword-only arguments) are rejected at registration;
- an application-scope build rejects unrelated request providers, while a
  future request-scope build can include application values;
- missing providers are rejected with the requiring provider;
- self-cycles and multi-node cycles are rejected;
- a process provider cannot depend on application/request;
- an application provider cannot depend on request/operation;
- request/operation providers cannot be built in application scope;
- overrides replace values without calling the factory;
- unknown overrides are rejected;
- builds are dependency-first and one instance per provider per build;
- a factory failure propagates and returns no bundle;
- concurrent builds produce distinct application-scope instances.

## 3. Application composition invariants

- Production startup never calls `register_defaults()`.
- The composition root selects channel/model/tool adapters.
- The registries receive the selected adapter instances.
- The existing integration test constructs two default apps and checks distinct
  dependency bundles; it does not establish isolation for a shared root, overrides,
  every adapter or concurrent lifecycle.
- A selected composition failure leaves no dependencies in app state. Rollback is
  attempted; a cleared reference alone does not prove resource cleanup succeeded.
- `AppState.reset()` clears registries, readiness and dependencies.
- `ApplicationDependencies` is shallowly immutable: fields cannot be replaced,
  but contained registries/lifecycle/supervisor remain application-owned and
  mutable under their own rules.
- The registration list is configuration, composition, model-adapter,
  embedding-adapter, database, registries, background and telemetry. Mandatory
  settings and actual startup outcomes vary; inspect component dependencies and
  the lifecycle report rather than treating the list as proof of active services.

## 4. Static enforcement

- Import-linter contract 7: inner packages cannot import `waxprep.composition`.
- Import-linter contract 8: composition cannot import `waxprep.main`.
- `tests/architecture/test_composition_concrete.py`: concrete adapters may be
  imported only by composition, legacy registries and adapters themselves.
- The same test rejects module-level `DependencyGraph()`/`CompositionRoot()`
  instances (service-locator/global state).
- Semgrep rule `waxprep-concrete-adapter-import` enforces the adapter boundary.
- Each structural check has an adversarial synthetic case proving it fires.

## 5. Running

```bash
# Graph/unit-level composition tests
uv run pytest tests/unit/test_composition_graph.py -v -m unit

# Application composition integration
uv run pytest tests/integration/test_composition_root.py -v -m integration

# Architecture boundaries
uv run pytest tests/architecture -v -m architecture

# Full gate
make check
```

## 6. Coverage is not proof

The configured coverage gate is 100% for the measured `waxprep` source, with
branch measurement and configured omissions. Coverage is not proof that every
resource or failure case was exercised. The tests above provide evidence for
their actual scenarios, not universal isolation or successful cleanup; review
shared-root ownership, simultaneous lifespans, cancellation and cleanup failures
separately. Do not lower the existing gate.

"""Explicit target/engine registry with capability negotiation and stable plans."""

from __future__ import annotations

from collections.abc import Iterable

from .contract import (
    Capability,
    ExplorationEngine,
    ExplorationTarget,
    PlanItem,
    RunRequest,
    RuntimeInfo,
)


class ExplorationRegistry:
    """Own explicit engine and reviewed-target registrations for the pilot CLI."""

    def __init__(self) -> None:
        self._engines: dict[str, ExplorationEngine] = {}
        self._targets: dict[str, ExplorationTarget] = {}

    @property
    def engines(self) -> tuple[ExplorationEngine, ...]:
        """Return registered engines in stable name order."""
        return tuple(self._engines[name] for name in sorted(self._engines))

    @property
    def targets(self) -> tuple[ExplorationTarget, ...]:
        """Return registered reviewed targets in stable name order."""
        return tuple(self._targets[name] for name in sorted(self._targets))

    def register_engine(self, engine: ExplorationEngine) -> None:
        """Register an independent implementation without editing other engines."""
        name = engine.spec.name
        if not name or name.strip() != name:
            raise ValueError("engine names must be non-empty, trimmed identifiers")
        if name in self._engines:
            raise ValueError(f"exploration engine already registered: {name}")
        self._engines[name] = engine

    def register_target(self, target: ExplorationTarget) -> None:
        """Add a reviewed target descriptor with its required capability tags."""
        if target.name in self._targets:
            raise ValueError(f"exploration target already registered: {target.name}")
        self._targets[target.name] = target

    def plan(
        self,
        *,
        target_names: Iterable[str],
        engine_names: Iterable[str],
        runtime: RuntimeInfo,
        request: RunRequest | None = None,
    ) -> tuple[PlanItem, ...]:
        """Produce one explicit plan row for every requested engine-target pair."""
        targets = tuple(dict.fromkeys(target_names))
        engines = tuple(dict.fromkeys(engine_names))
        if not targets or not engines:
            raise ValueError("a plan requires at least one target and one engine")
        items: list[PlanItem] = []
        for engine_name in sorted(engines):
            engine = self._engines.get(engine_name)
            for target_name in sorted(targets):
                target = self._targets.get(target_name)
                if engine is None:
                    capability = Capability(False, (f"unknown engine: {engine_name}",))
                elif target is None:
                    capability = Capability(False, (f"unknown target: {target_name}",))
                else:
                    capability = engine.capability(target, runtime, request)
                items.append(PlanItem(engine_name, target_name, capability))
        return tuple(items)

    def engine(self, name: str) -> ExplorationEngine | None:
        """Resolve a registered engine without importing or constructing plugins."""
        return self._engines.get(name)

    def target(self, name: str) -> ExplorationTarget | None:
        """Resolve a reviewed target descriptor."""
        return self._targets.get(name)

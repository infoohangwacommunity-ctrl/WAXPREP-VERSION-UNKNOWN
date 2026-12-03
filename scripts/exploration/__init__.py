"""Internal, opt-in registry and orchestration for repository exploration pilots."""

from .contract import (
    Capability,
    EngineResult,
    EngineSpec,
    ExplorationEngine,
    ExplorationTarget,
    OrchestrationReport,
    PlanItem,
    RunRequest,
    RunStatus,
    RuntimeInfo,
)
from .registry import ExplorationRegistry

__all__ = [
    "Capability",
    "EngineResult",
    "EngineSpec",
    "ExplorationEngine",
    "ExplorationRegistry",
    "ExplorationTarget",
    "OrchestrationReport",
    "PlanItem",
    "RunRequest",
    "RunStatus",
    "RuntimeInfo",
]

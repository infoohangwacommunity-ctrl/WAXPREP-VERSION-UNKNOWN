"""Stable internal data contract shared by opt-in exploration engines."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

_IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}\Z")

JSONValue = str | int | float | bool | None | list["JSONValue"] | dict[str, "JSONValue"]


class RunStatus(StrEnum):
    """Conservative, engine-independent run outcome vocabulary."""

    COMPLETED = "completed"
    FINDINGS = "findings"
    FAILED = "failed"
    TIMED_OUT = "timed_out"
    UNSUPPORTED = "unsupported"
    PARTIAL = "partial"


@dataclass(frozen=True, slots=True)
class RuntimeInfo:
    """Facts used during capability matching; probing never imports optional tools."""

    python_version: str
    operating_system: str
    machine: str
    executables: frozenset[str]
    distributions: dict[str, str]

    @classmethod
    def detect(cls) -> RuntimeInfo:
        """Capture interpreter, platform, executable and installed distribution facts."""
        import importlib.metadata
        import platform
        import shutil
        import sys

        distribution_names = ("atheris", "mutmut")
        installed: dict[str, str] = {}
        for name in distribution_names:
            try:
                installed[name] = importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError:
                continue
        executable_names = {"python"}
        for name in ("uv", "git"):
            if shutil.which(name):
                executable_names.add(name)
        return cls(
            python_version=f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
            operating_system=platform.system().lower(),
            machine=platform.machine().lower(),
            executables=frozenset(executable_names),
            distributions=installed,
        )


@dataclass(frozen=True, slots=True)
class ExplorationTarget:
    """Named, reviewed unit of work with engine-neutral capability tags.

    ``options`` carries the small input contract an engine needs. The registry
    does not interpret engine-specific keys; the matching engine validates them.
    """

    name: str
    description: str
    capability_tags: frozenset[str]
    options: dict[str, JSONValue] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not _IDENTIFIER.fullmatch(self.name):
            raise ValueError(
                "target name must be a lowercase identifier (letters, digits, dot, underscore, hyphen)"
            )
        if not self.description.strip():
            raise ValueError("target description must not be empty")
        if not self.capability_tags or any(not tag.strip() for tag in self.capability_tags):
            raise ValueError("target must declare one or more non-empty capability tags")


@dataclass(frozen=True, slots=True)
class EngineSpec:
    """Stable display identity for one registered engine implementation."""

    name: str
    engine_type: str
    version: str

    def __post_init__(self) -> None:
        for label, value in (("name", self.name), ("engine_type", self.engine_type)):
            if not _IDENTIFIER.fullmatch(value):
                raise ValueError(f"engine {label} must be a lowercase identifier")
        if not self.version or self.version.strip() != self.version:
            raise ValueError("engine version must be a non-empty trimmed string")


@dataclass(frozen=True, slots=True)
class Capability:
    """Whether an engine supports a target on this host, with explicit reasons."""

    supported: bool
    reasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.supported and self.reasons:
            raise ValueError("a supported capability cannot carry rejection reasons")
        if not self.supported and not self.reasons:
            raise ValueError("an unsupported capability must explain why")


@dataclass(frozen=True, slots=True)
class RunRequest:
    """Common, bounded run controls consumed by every engine adapter."""

    repository: Path
    output: Path
    budget_seconds: int = 30
    seed: int = 20261203
    parallelism: int = 1

    def __post_init__(self) -> None:
        if (
            isinstance(self.budget_seconds, bool)
            or not isinstance(self.budget_seconds, int)
            or not 1 <= self.budget_seconds <= 7200
        ):
            raise ValueError("budget_seconds must be between 1 and 7200")
        if (
            isinstance(self.seed, bool)
            or not isinstance(self.seed, int)
            or not 0 <= self.seed <= 0xFFFFFFFF
        ):
            raise ValueError("seed must be an unsigned 32-bit integer")
        if not 1 <= self.parallelism <= 8:
            raise ValueError("parallelism must be between 1 and 8")


class ExplorationEngine(Protocol):
    """Engine plug-in contract: capability, command, bounded execution, normalization."""

    @property
    def spec(self) -> EngineSpec: ...

    def capability(
        self,
        target: ExplorationTarget,
        runtime: RuntimeInfo,
        request: RunRequest | None = None,
    ) -> Capability: ...

    def command(
        self, request: RunRequest, target: ExplorationTarget, raw_report_path: Path
    ) -> list[str]: ...

    def outer_timeout(self, request: RunRequest) -> int: ...

    def normalize(
        self,
        *,
        target: ExplorationTarget,
        expected_commit: str,
        exit_code: int,
        timed_out: bool,
        raw_report: dict[str, Any] | None,
    ) -> tuple[RunStatus, dict[str, JSONValue], str | None]: ...


@dataclass(frozen=True, slots=True)
class PlanItem:
    """One engine/target capability decision; unsupported combinations are retained."""

    engine: str
    target: str
    capability: Capability


@dataclass(frozen=True, slots=True)
class EngineResult:
    """Versioned evidence envelope plus the complete engine-native report."""

    schema_version: int
    run_id: str
    engine: EngineSpec
    target: str
    source_commit: str
    status: RunStatus
    started_at: str
    finished_at: str
    duration_seconds: float
    budget_seconds: int
    process_exit_code: int | None
    summary: dict[str, JSONValue]
    report_path: str | None
    error: str | None
    engine_evidence: dict[str, Any] | None

    @classmethod
    def unsupported(
        cls,
        *,
        run_id: str,
        engine: EngineSpec,
        target: str,
        source_commit: str,
        budget_seconds: int,
        capability: Capability,
        at: str | None = None,
    ) -> EngineResult:
        """Represent unsupported capability as a first-class, non-success outcome."""
        timestamp = at or datetime.now(UTC).isoformat()
        return cls(
            schema_version=1,
            run_id=run_id,
            engine=engine,
            target=target,
            source_commit=source_commit,
            status=RunStatus.UNSUPPORTED,
            started_at=timestamp,
            finished_at=timestamp,
            duration_seconds=0.0,
            budget_seconds=budget_seconds,
            process_exit_code=None,
            summary={"capability_reasons": list(capability.reasons)},
            report_path=None,
            error="; ".join(capability.reasons),
            engine_evidence=None,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize common fields without discarding engine-specific detail."""
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "engine": {
                "name": self.engine.name,
                "engine_type": self.engine.engine_type,
                "version": self.engine.version,
            },
            "target": self.target,
            "source_commit": self.source_commit,
            "status": self.status.value,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_seconds": self.duration_seconds,
            "budget_seconds": self.budget_seconds,
            "process_exit_code": self.process_exit_code,
            "summary": self.summary,
            "report_path": self.report_path,
            "error": self.error,
            "engine_evidence": self.engine_evidence,
        }


@dataclass(frozen=True, slots=True)
class OrchestrationReport:
    """One commit-bound plan and the results for every requested pair."""

    schema_version: int
    run_id: str
    source_commit: str
    started_at: str
    finished_at: str
    targets: tuple[str, ...]
    engines: tuple[str, ...]
    plan: tuple[PlanItem, ...]
    results: tuple[EngineResult, ...]
    status: RunStatus

    def to_dict(self) -> dict[str, Any]:
        """Serialize plan and per-engine reports as one replayable evidence envelope."""
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "source_commit": self.source_commit,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "status": self.status.value,
            "targets": list(self.targets),
            "engines": list(self.engines),
            "plan": [
                {
                    "engine": item.engine,
                    "target": item.target,
                    "supported": item.capability.supported,
                    "reasons": list(item.capability.reasons),
                }
                for item in self.plan
            ],
            "results": [result.to_dict() for result in self.results],
            "summary": {
                "completed": sum(result.status is RunStatus.COMPLETED for result in self.results),
                "findings": sum(result.status is RunStatus.FINDINGS for result in self.results),
                "failed": sum(result.status is RunStatus.FAILED for result in self.results),
                "timed_out": sum(result.status is RunStatus.TIMED_OUT for result in self.results),
                "unsupported": sum(
                    result.status is RunStatus.UNSUPPORTED for result in self.results
                ),
                "partial": sum(result.status is RunStatus.PARTIAL for result in self.results),
            },
        }

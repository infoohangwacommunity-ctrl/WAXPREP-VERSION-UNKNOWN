"""Typed dependency bundles for the application, worker and scheduler entrypoints.

Bundles are small, purpose-specific and use concrete Python types — never a
string-keyed dictionary or one enormous global container. The application bundle
is the set of dependencies the application boundary (HTTP today, a worker later)
receives from the composition root.
"""

from __future__ import annotations

from dataclasses import dataclass

from waxprep.background.registry import JobRegistry
from waxprep.background.runtime import BackgroundRuntime, WorkerBackgroundRuntime
from waxprep.config import Settings
from waxprep.context.intelligence import InvestigationController
from waxprep.database.runtime import DatabaseRuntime
from waxprep.embeddings import EmbeddingProvider, NotebookEmbeddingIndexer
from waxprep.lifecycle import ApplicationLifecycle, BackgroundTaskSupervisor
from waxprep.notebook import NotebookCurator
from waxprep.notebook_knowledge import NotebookKnowledgeCurator
from waxprep.registries.channel import ChannelAdapter, ChannelRegistry
from waxprep.registries.model import ModelAdapter, ModelRegistry
from waxprep.registries.tool import Tool, ToolRegistry
from waxprep.scheduling.registry import ScheduleManager
from waxprep.scheduling.runtime import SchedulingRuntime
from waxprep.scheduling.store import ScheduleStore
from waxprep.teacher import TutoringTurnCoordinator


@dataclass(frozen=True, slots=True)
class AdapterSelection:
    """Concrete adapter implementations selected by the composition root.

    Registries register and look up adapters; they do not decide which concrete
    implementation the application uses.
    """

    channel: ChannelAdapter
    model: ModelAdapter
    tool: Tool
    embedding: EmbeddingProvider | None = None

    def __post_init__(self) -> None:
        for label, adapter in (
            ("channel", self.channel),
            ("model", self.model),
            ("tool", self.tool),
        ):
            name = getattr(adapter, "name", None)
            if not isinstance(name, str) or not name.strip():
                raise ValueError(f"{label} adapter must expose a non-empty name")
        if self.embedding is not None:
            name = getattr(self.embedding, "name", None)
            if not isinstance(name, str) or not name.strip():
                raise ValueError("embedding adapter must expose a non-empty name")
            if not callable(getattr(self.embedding, "embed", None)):
                raise ValueError("embedding adapter must expose an embed operation")


@dataclass(frozen=True, slots=True)
class ApplicationDependencies:
    """Application-scope dependencies assembled once per lifecycle execution.

    Immutability is shallow: frozen prevents replacing a field, but contained
    objects (registries, lifecycle, supervisor, adapters) are application-owned
    and retain their own mutability/lifetime rules. The bundle is a reference
    list, not a deep copy or a second ownership system.
    """

    settings: Settings
    channel_registry: ChannelRegistry
    model_registry: ModelRegistry
    tool_registry: ToolRegistry
    adapters: AdapterSelection
    database: DatabaseRuntime | None
    context_intelligence: InvestigationController | None
    tutoring_turn: TutoringTurnCoordinator
    notebook_curator: NotebookCurator | None
    notebook_knowledge_curator: NotebookKnowledgeCurator | None
    notebook_embedding_indexer: NotebookEmbeddingIndexer | None
    lifecycle: ApplicationLifecycle
    supervisor: BackgroundTaskSupervisor
    background: BackgroundRuntime


@dataclass(frozen=True, slots=True)
class WorkerDependencies:
    """Worker-scope dependencies assembled by the composition root.

    The worker receives only what it needs; it does not inherit the HTTP
    application, FastAPI, middleware or request handlers.
    """

    settings: Settings
    job_registry: JobRegistry
    background: WorkerBackgroundRuntime
    database: DatabaseRuntime | None
    adapters: AdapterSelection
    lifecycle: ApplicationLifecycle
    supervisor: BackgroundTaskSupervisor


@dataclass(frozen=True, slots=True)
class SchedulerDependencies:
    """Scheduler-scope dependencies assembled by the composition root.

    The scheduler process receives only what it needs to decide *when* work is
    due and hand it to background execution. It does not inherit the HTTP application, the
    worker's job registry, FastAPI, middleware or request handlers, and it does
    not own a second lifecycle or composition mechanism.
    """

    settings: Settings
    store: ScheduleStore
    manager: ScheduleManager
    runtime: SchedulingRuntime
    background: BackgroundRuntime
    lifecycle: ApplicationLifecycle
    supervisor: BackgroundTaskSupervisor

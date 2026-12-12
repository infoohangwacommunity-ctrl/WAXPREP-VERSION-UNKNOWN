"""The authoritative application composition root.

``CompositionRoot`` is the only production location that selects concrete
infrastructure implementations and builds the application dependency graph. It
returns a typed, immutable ``ApplicationDependencies`` bundle; it does not expose
a service locator, process messages or contain business logic.

Construction is synchronous and in-memory. Asynchronous resource initialization
and release are delegated to the lifecycle manager, which owns the component
order, rollback and reverse cleanup.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, cast

from waxprep.adapters.fake_channel import FakeChannelAdapter
from waxprep.adapters.fake_model import FakeModelAdapter
from waxprep.adapters.fake_tool import FakeTool
from waxprep.adapters.gateway_embedding import GatewayEmbeddingAdapter
from waxprep.adapters.gateway_model import GatewayModelAdapter
from waxprep.background.registration import JobContributor
from waxprep.background.registry import JobRegistry
from waxprep.background.runtime import (
    BackgroundRuntime,
    UnavailableBackgroundRuntime,
    WorkerBackgroundRuntime,
)
from waxprep.composition.bundles import (
    AdapterSelection,
    ApplicationDependencies,
    SchedulerDependencies,
    WorkerDependencies,
)
from waxprep.composition.graph import DependencyGraph, ProviderSpec
from waxprep.composition.lifetimes import Lifetime
from waxprep.config import Settings
from waxprep.context.intelligence import (
    InvestigationController,
    ModelInvestigationPlanner,
    ReadCapability,
    TextGenerator,
)
from waxprep.context.notebook_sources import (
    CompositeNotebookKnowledgeVerifier,
    ConversationHistoryNotebookVerifier,
    RelationshipDiscoveryNotebookVerifier,
)
from waxprep.context.source_capabilities import (
    AssertionResolutionCapability,
    ConversationDiscoveryCapability,
    ConversationRecordResolutionCapability,
    CrossSourceLinksCapability,
    KnowledgeClaimResolutionCapability,
    LexicalSearchCapability,
    NotebookEntriesCapability,
    NotebookEntryReadCapability,
    NotebookKnowledgeCapability,
    NotebookRevisionResolutionCapability,
    RecentConversationCapability,
    RelevantAssertionsCapability,
)
from waxprep.conversation_history import ConversationHistoryRepository
from waxprep.database.errors import DatabaseConfigurationError
from waxprep.database.runtime import DatabaseRuntime
from waxprep.embeddings import EmbeddingProfile, EmbeddingProvider, NotebookEmbeddingIndexer
from waxprep.lifecycle import ApplicationLifecycle, BackgroundTaskSupervisor
from waxprep.notebook import NotebookCurator
from waxprep.notebook_knowledge import NotebookKnowledgeCurator
from waxprep.observability.metrics import metrics
from waxprep.registries.channel import ChannelRegistry
from waxprep.registries.model import ModelAdapter, ModelRegistry
from waxprep.registries.tool import ToolRegistry
from waxprep.relationship_discovery import RelationshipDiscoveryService, RelationshipExtractor
from waxprep.scheduling.dispatch import DueOccurrenceDispatcher
from waxprep.scheduling.errors import UnsafeSchedulingConfigurationError
from waxprep.scheduling.memory import InMemoryScheduleStore
from waxprep.scheduling.registry import (
    ScheduleBuilder,
    ScheduleContributor,
    ScheduleManager,
    ScheduleSpec,
)
from waxprep.scheduling.runtime import SchedulingRuntime
from waxprep.scheduling.store import ScheduleStore
from waxprep.teacher import TeacherEngine, TutoringTurnCoordinator


class _LifecycleDatabaseHandle:
    """Hide provider-only methods from the application dependency bundle.

    Composition selects the concrete runtime. The application receives this
    lifecycle-only façade, never the provider object that owns SQLAlchemy's
    engine and session factory.
    """

    __slots__ = ("__runtime",)

    def __init__(self, runtime: DatabaseRuntime) -> None:
        self.__runtime = runtime

    @property
    def active(self) -> bool:
        return self.__runtime.active

    async def start(self) -> None:
        await self.__runtime.start()

    async def stop(self) -> None:
        await self.__runtime.stop()


class CompositionRoot:
    """Assemble one application dependency bundle."""

    def __init__(
        self,
        app_settings: Settings,
        *,
        adapters: AdapterSelection | None = None,
        overrides: Mapping[type[Any], Any] | None = None,
        job_contributors: Sequence[JobContributor] = (),
        background_middlewares: Sequence[Any] = (),
        background_factory: Callable[[JobRegistry, bool], WorkerBackgroundRuntime] | None = None,
        database_factory: Callable[[Settings], DatabaseRuntime] | None = None,
        schedule_contributors: Sequence[ScheduleContributor] = (),
        schedule_store_factory: Callable[[], ScheduleStore] | None = None,
        embedding_provider_factories: Mapping[
            str, Callable[[Settings, EmbeddingProfile], EmbeddingProvider]
        ]
        | None = None,
    ) -> None:
        self._settings = app_settings
        self._adapters = adapters
        self._overrides = dict(overrides or {})
        self._job_contributors = tuple(job_contributors)
        self._background_middlewares = tuple(background_middlewares)
        self._background_factory = background_factory
        self._database_factory = database_factory
        self._schedule_contributors = tuple(schedule_contributors)
        self._schedule_store_factory = schedule_store_factory
        self._embedding_provider_factories = dict(embedding_provider_factories or {})
        self._database_resource: DatabaseRuntime | None = None
        self._selected_adapters: AdapterSelection | None = adapters

    @property
    def settings(self) -> Settings:
        return self._settings

    def build(
        self,
        *,
        lifecycle: ApplicationLifecycle,
        supervisor: BackgroundTaskSupervisor,
    ) -> ApplicationDependencies:
        graph = DependencyGraph()
        graph.register(
            ProviderSpec(
                Settings,
                lambda: self._settings,
                lifetime=Lifetime.PROCESS,
                name="settings",
            )
        )
        graph.register(
            ProviderSpec(
                DatabaseRuntime,
                self._select_database,
                lifetime=Lifetime.APPLICATION,
                name="database-runtime",
            )
        )
        for registry_type, name in (
            (ChannelRegistry, "channel-registry"),
            (ModelRegistry, "model-registry"),
            (ToolRegistry, "tool-registry"),
        ):
            graph.register(ProviderSpec(registry_type, registry_type, name=name))
        graph.register(
            ProviderSpec(
                AdapterSelection,
                self._select_adapters,
                lifetime=Lifetime.APPLICATION,
                name="adapter-selection",
            )
        )
        graph.register(
            ProviderSpec(
                InvestigationController,
                self._build_context_intelligence,
                dependencies=(DatabaseRuntime, AdapterSelection),
                lifetime=Lifetime.APPLICATION,
                name="context-intelligence",
            )
        )
        graph.register(
            ProviderSpec(
                TeacherEngine,
                lambda selection: TeacherEngine(selection.model),
                dependencies=(AdapterSelection,),
                lifetime=Lifetime.APPLICATION,
                name="teacher-engine",
            )
        )
        graph.register(
            ProviderSpec(
                ConversationHistoryRepository,
                self._build_conversation_history,
                dependencies=(DatabaseRuntime,),
                lifetime=Lifetime.APPLICATION,
                name="conversation-history",
            )
        )
        graph.register(
            ProviderSpec(
                TutoringTurnCoordinator,
                TutoringTurnCoordinator,
                dependencies=(
                    InvestigationController,
                    TeacherEngine,
                    ConversationHistoryRepository,
                ),
                lifetime=Lifetime.APPLICATION,
                name="tutoring-turn-coordinator",
            )
        )
        graph.register(
            ProviderSpec(
                NotebookCurator,
                self._build_notebook_curator,
                dependencies=(DatabaseRuntime, AdapterSelection, BackgroundRuntime),
                lifetime=Lifetime.APPLICATION,
                name="student-notebook-curator",
            )
        )
        graph.register(
            ProviderSpec(
                NotebookKnowledgeCurator,
                self._build_notebook_knowledge_curator,
                dependencies=(DatabaseRuntime,),
                lifetime=Lifetime.APPLICATION,
                name="student-notebook-knowledge-curator",
            )
        )
        graph.register(
            ProviderSpec(
                NotebookEmbeddingIndexer,
                self._build_notebook_embedding_indexer,
                dependencies=(DatabaseRuntime, AdapterSelection),
                lifetime=Lifetime.APPLICATION,
                name="student-notebook-embedding-indexer",
            )
        )
        graph.register(
            ProviderSpec(
                JobRegistry,
                self._new_job_registry,
                lifetime=Lifetime.APPLICATION,
                name="job-registry",
            )
        )
        graph.register(
            ProviderSpec(
                BackgroundRuntime,
                self._select_background,
                dependencies=(JobRegistry,),
                lifetime=Lifetime.APPLICATION,
                name="background-runtime",
            )
        )
        graph.register(
            ProviderSpec(
                ApplicationLifecycle,
                lambda: lifecycle,
                lifetime=Lifetime.APPLICATION,
                name="lifecycle",
            )
        )
        graph.register(
            ProviderSpec(
                BackgroundTaskSupervisor,
                lambda: supervisor,
                lifetime=Lifetime.APPLICATION,
                name="background-supervisor",
            )
        )
        graph.register(
            ProviderSpec(
                ApplicationDependencies,
                ApplicationDependencies,
                dependencies=(
                    Settings,
                    ChannelRegistry,
                    ModelRegistry,
                    ToolRegistry,
                    AdapterSelection,
                    DatabaseRuntime,
                    InvestigationController,
                    TutoringTurnCoordinator,
                    NotebookCurator,
                    NotebookKnowledgeCurator,
                    NotebookEmbeddingIndexer,
                    ApplicationLifecycle,
                    BackgroundTaskSupervisor,
                    BackgroundRuntime,
                ),
                lifetime=Lifetime.APPLICATION,
                name="application-dependencies",
            )
        )
        resolved = graph.build(overrides=self._overrides)
        return cast(ApplicationDependencies, resolved[ApplicationDependencies])

    def build_worker(
        self,
        *,
        lifecycle: ApplicationLifecycle,
        supervisor: BackgroundTaskSupervisor,
        registry: JobRegistry | None = None,
        background: WorkerBackgroundRuntime | None = None,
    ) -> WorkerDependencies:
        """Assemble a worker bundle without FastAPI or HTTP dependencies."""
        database_handle = self._select_database()
        adapters = self._select_adapters()
        job_registry = registry or self._new_job_registry()
        if registry is not None:
            self._register_notebook_embedding_job(registry, database_handle, adapters)
        graph = DependencyGraph()
        graph.register(ProviderSpec(Settings, lambda: self._settings, lifetime=Lifetime.PROCESS))
        graph.register(ProviderSpec(JobRegistry, lambda: job_registry))
        graph.register(ProviderSpec(DatabaseRuntime, lambda: database_handle))
        graph.register(ProviderSpec(AdapterSelection, lambda: adapters))
        graph.register(
            ProviderSpec(
                WorkerBackgroundRuntime,
                lambda _job_registry: (
                    background or self._default_background(job_registry, worker_process=True)
                ),
                dependencies=(JobRegistry,),
                name="background-runtime",
            )
        )
        graph.register(ProviderSpec(ApplicationLifecycle, lambda: lifecycle, name="lifecycle"))
        graph.register(
            ProviderSpec(
                BackgroundTaskSupervisor,
                lambda: supervisor,
                name="background-supervisor",
            )
        )
        graph.register(
            ProviderSpec(
                WorkerDependencies,
                WorkerDependencies,
                dependencies=(
                    Settings,
                    JobRegistry,
                    WorkerBackgroundRuntime,
                    DatabaseRuntime,
                    AdapterSelection,
                    ApplicationLifecycle,
                    BackgroundTaskSupervisor,
                ),
                name="worker-dependencies",
            )
        )
        resolved = graph.build(overrides=self._overrides)
        return cast(WorkerDependencies, resolved[WorkerDependencies])

    def build_scheduler(
        self,
        *,
        lifecycle: ApplicationLifecycle,
        supervisor: BackgroundTaskSupervisor,
        store: ScheduleStore | None = None,
        background: BackgroundRuntime | None = None,
    ) -> SchedulerDependencies:
        """Assemble a scheduler bundle without FastAPI, HTTP or worker dependencies.

        The scheduler process is a third composition target alongside the
        application and the worker. It reuses the same composition root and the
        same lifecycle manager; it does not introduce a second DI container or
        lifecycle manager.
        """
        schedule_store = store or self._select_schedule_store()
        runtime_background = background or self._select_background(self._new_job_registry())
        graph = DependencyGraph()
        graph.register(ProviderSpec(Settings, lambda: self._settings, lifetime=Lifetime.PROCESS))
        graph.register(ProviderSpec(ScheduleStore, lambda: schedule_store, name="schedule-store"))
        graph.register(
            ProviderSpec(
                ScheduleManager,
                lambda _store: ScheduleManager(store=schedule_store),
                dependencies=(ScheduleStore,),
                name="schedule-manager",
            )
        )
        graph.register(
            ProviderSpec(
                BackgroundRuntime,
                lambda: runtime_background,
                name="background-runtime",
            )
        )
        graph.register(
            ProviderSpec(
                SchedulingRuntime,
                lambda _store, _background: SchedulingRuntime(
                    store=schedule_store,
                    dispatcher=DueOccurrenceDispatcher(runtime_background),
                ),
                dependencies=(ScheduleStore, BackgroundRuntime),
                name="scheduling-runtime",
            )
        )
        graph.register(ProviderSpec(ApplicationLifecycle, lambda: lifecycle, name="lifecycle"))
        graph.register(
            ProviderSpec(
                BackgroundTaskSupervisor,
                lambda: supervisor,
                name="background-supervisor",
            )
        )
        graph.register(
            ProviderSpec(
                SchedulerDependencies,
                SchedulerDependencies,
                dependencies=(
                    Settings,
                    ScheduleStore,
                    ScheduleManager,
                    SchedulingRuntime,
                    BackgroundRuntime,
                    ApplicationLifecycle,
                    BackgroundTaskSupervisor,
                ),
                name="scheduler-dependencies",
            )
        )
        resolved = graph.build(overrides=self._overrides)
        return cast(SchedulerDependencies, resolved[SchedulerDependencies])

    def schedule_specs(self) -> tuple[ScheduleSpec, ...]:
        """Collect contributed schedules from every configured contributor."""
        builder = ScheduleBuilder()
        for contributor in self._schedule_contributors:
            contributor.register_schedules(builder)
        return builder.specs

    def _select_schedule_store(self) -> ScheduleStore:
        """Select the scheduling store, refusing volatile storage when durability is required.

        The durability requirement is enforced on *the store that was actually
        selected*, not on how it was selected. A supplied
        ``schedule_store_factory`` therefore cannot smuggle a volatile store into a
        durable environment: any store declaring ``durable = False`` is rejected
        outside development/testing regardless of its origin.
        """
        durable_environment = self._settings.environment.value not in {"development", "test"}
        if self._schedule_store_factory is not None:
            store = self._schedule_store_factory()
            if durable_environment and not store.durable:
                raise UnsafeSchedulingConfigurationError(
                    "The supplied schedule store factory returned a volatile store; "
                    "a durable environment requires durable storage",
                    context={
                        "environment": self._settings.environment.value,
                        "store": type(store).__name__,
                    },
                )
            return store
        if not durable_environment:
            return InMemoryScheduleStore()
        raise UnsafeSchedulingConfigurationError(
            "Durable scheduling requires an explicit schedule_store_factory; "
            "the in-memory store is development/test only",
            context={"environment": self._settings.environment.value},
        )

    def _select_database(self) -> DatabaseRuntime | None:
        """Select the optional SQL runtime at the composition boundary."""
        if self._database_resource is not None:
            return _LifecycleDatabaseHandle(self._database_resource)
        if not self._settings.database_enabled:
            self._database_resource = None
            return None
        if self._database_factory is not None:
            database = self._database_factory(self._settings)
        else:
            # The adapter module itself has no optional-driver imports or side
            # effects; the driver is checked lazily by its lifecycle start().
            from waxprep.database.postgres import PostgresDatabase

            database = PostgresDatabase(self._settings)
        if database is None:
            raise DatabaseConfigurationError(
                "database_factory returned no runtime while database support is enabled"
            )
        self._database_resource = database
        return _LifecycleDatabaseHandle(database)

    def _build_notebook_curator(
        self,
        _database: DatabaseRuntime | None,
        selection: AdapterSelection,
        background: BackgroundRuntime,
    ) -> NotebookCurator | None:
        """Compose Notebook writes with an atomic index handoff only if embeddings are selected."""
        from waxprep.database.postgres import PostgresDatabase

        database = self._database_resource
        if not isinstance(database, PostgresDatabase):
            return None
        from waxprep.database.conversation_history import PostgresConversationHistoryRepository
        from waxprep.database.notebook import PostgresNotebookRepository

        history = PostgresConversationHistoryRepository(database)
        repository = PostgresNotebookRepository(
            database, embedding_work_enabled=selection.embedding is not None
        )
        after_revision_commit = None
        if selection.embedding is not None:
            from waxprep.notebook_embedding_jobs import (
                NotebookEmbeddingOutboxDispatcher,
                PostgresNotebookEmbeddingWorkStore,
            )

            dispatcher = NotebookEmbeddingOutboxDispatcher(
                PostgresNotebookEmbeddingWorkStore(database), background
            )
            after_revision_commit = dispatcher.dispatch
        return NotebookCurator(
            repository,
            ConversationHistoryNotebookVerifier(history),
            after_revision_commit=after_revision_commit,
        )

    def _build_notebook_embedding_indexer(
        self,
        _database: DatabaseRuntime | None,
        selection: AdapterSelection,
    ) -> Any:
        """Expose the shared Stage 38 indexing service for explicitly authorized work."""
        from waxprep.database.postgres import PostgresDatabase

        database = self._database_resource
        provider = selection.embedding
        if not isinstance(database, PostgresDatabase) or provider is None:
            return None
        from waxprep.database.embeddings import PostgresEmbeddingRepository
        from waxprep.database.notebook import PostgresNotebookRepository
        from waxprep.embeddings import NotebookEmbeddingIndexer

        return NotebookEmbeddingIndexer(
            PostgresNotebookRepository(database),
            PostgresEmbeddingRepository(database),
            provider,
            self._embedding_profile(),
        )

    def _build_notebook_knowledge_curator(
        self, _database: DatabaseRuntime | None
    ) -> NotebookKnowledgeCurator | None:
        """Compose the separate Stage 36 curation boundary and source verifiers."""
        from waxprep.database.postgres import PostgresDatabase

        database = self._database_resource
        if not isinstance(database, PostgresDatabase):
            return None
        from waxprep.database.conversation_history import PostgresConversationHistoryRepository
        from waxprep.database.notebook_knowledge import PostgresNotebookKnowledgeRepository
        from waxprep.database.relationship_discovery import (
            PostgresRelationshipDiscoveryRepository,
        )

        history = PostgresConversationHistoryRepository(database)
        relationships = PostgresRelationshipDiscoveryRepository(database)
        verifier = CompositeNotebookKnowledgeVerifier((
            ConversationHistoryNotebookVerifier(history),
            RelationshipDiscoveryNotebookVerifier(relationships),
        ))
        return NotebookKnowledgeCurator(PostgresNotebookKnowledgeRepository(database), verifier)

    def _build_conversation_history(
        self, _database: DatabaseRuntime | None
    ) -> ConversationHistoryRepository | None:
        """Expose the source-owned writer only for a composed PostgreSQL runtime."""
        from waxprep.database.postgres import PostgresDatabase

        database = self._database_resource
        if not isinstance(database, PostgresDatabase):
            return None
        from waxprep.database.conversation_history import PostgresConversationHistoryRepository

        return PostgresConversationHistoryRepository(database)

    def _build_context_intelligence(
        self,
        _database: DatabaseRuntime | None,
        selection: AdapterSelection,
    ) -> InvestigationController | None:
        """Compose CI only when its real PostgreSQL and planner dependencies exist."""
        from waxprep.database.postgres import PostgresDatabase

        database = self._database_resource
        generator = selection.model
        if not isinstance(database, PostgresDatabase):
            return None
        if not callable(getattr(generator, "generate_text", None)):
            return None
        from waxprep.database.conversation_history import PostgresConversationHistoryRepository
        from waxprep.database.embeddings import PostgresEmbeddingRepository
        from waxprep.database.notebook import PostgresNotebookRepository
        from waxprep.database.notebook_knowledge import PostgresNotebookKnowledgeRepository
        from waxprep.database.relationship_discovery import (
            PostgresRelationshipDiscoveryRepository,
        )
        from waxprep.database.retrieval import (
            PostgresConversationRetrievalSource,
            postgres_notebook_knowledge_source,
            postgres_notebook_revision_source,
            postgres_relationship_assertion_source,
        )
        from waxprep.embeddings import SemanticNotebookRetrieval
        from waxprep.retrieval.federation import RetrievalFederator
        from waxprep.retrieval.stage38 import Stage38SearchCoordinator

        history = PostgresConversationHistoryRepository(database)
        retrieval = RetrievalFederator(
            (
                PostgresConversationRetrievalSource(database),
                postgres_relationship_assertion_source(database),
                postgres_notebook_revision_source(database),
                postgres_notebook_knowledge_source(database),
            ),
            observer=metrics.record_retrieval,
        )
        notebook = PostgresNotebookRepository(database)
        semantic: SemanticNotebookRetrieval | None = None
        if selection.embedding is not None:
            semantic = SemanticNotebookRetrieval(
                PostgresEmbeddingRepository(database),
                selection.embedding,
                self._embedding_profile(),
            )
        # Always route Stage 38 modes through the coordinator. With embeddings
        # disabled it degrades SEMANTIC/HYBRID requests to explicitly labelled
        # Stage 37 lexical results instead of passing those modes to lexical SQL.
        search_source = Stage38SearchCoordinator(retrieval, semantic)
        notebook_knowledge = PostgresNotebookKnowledgeRepository(database)
        relationship_repository = PostgresRelationshipDiscoveryRepository(database)
        relationships = RelationshipDiscoveryService(
            cast(RelationshipExtractor, generator), relationship_repository
        )
        capabilities = (
            LexicalSearchCapability(search_source),
            AssertionResolutionCapability(relationship_repository),
            NotebookRevisionResolutionCapability(notebook),
            KnowledgeClaimResolutionCapability(notebook_knowledge),
            ConversationDiscoveryCapability(history),
            ConversationRecordResolutionCapability(history),
            NotebookEntriesCapability(notebook),
            NotebookEntryReadCapability(notebook),
            NotebookKnowledgeCapability(notebook_knowledge),
            RecentConversationCapability(history),
            RelevantAssertionsCapability(relationships),
            CrossSourceLinksCapability(relationships),
        )
        return InvestigationController(
            ModelInvestigationPlanner(cast(TextGenerator, generator)),
            cast(Sequence[ReadCapability], capabilities),
            notebook_reader=notebook,
        )

    def _select_background(self, registry: JobRegistry) -> BackgroundRuntime:
        return self._default_background(registry, worker_process=False)

    def _default_background(
        self,
        registry: JobRegistry,
        *,
        worker_process: bool,
    ) -> WorkerBackgroundRuntime:
        if self._background_factory is not None:
            return self._background_factory(registry, worker_process)
        if self._settings.environment.value not in {"development", "test"}:
            return UnavailableBackgroundRuntime()
        try:
            from waxprep.background.taskiq import TaskiqBackgroundRuntime
        except ImportError:
            return UnavailableBackgroundRuntime()
        return TaskiqBackgroundRuntime(
            registry,
            middlewares=self._background_middlewares,
            worker_process=worker_process,
        )

    def _new_job_registry(self) -> JobRegistry:
        registry = JobRegistry()
        for contributor in self._job_contributors:
            contributor.register_jobs(registry)
        database = self._select_database() if self._settings.database_enabled else None
        self._register_notebook_embedding_job(registry, database, self._select_adapters())
        return registry

    def _register_notebook_embedding_job(
        self,
        registry: JobRegistry,
        _database: DatabaseRuntime | None,
        selection: AdapterSelection,
    ) -> None:
        """Contribute Stage 38 to the existing worker only when all ports exist."""
        from waxprep.database.postgres import PostgresDatabase

        database = self._database_resource
        if not isinstance(database, PostgresDatabase) or selection.embedding is None:
            return
        from waxprep.database.embeddings import PostgresEmbeddingRepository
        from waxprep.database.notebook import PostgresNotebookRepository
        from waxprep.notebook_embedding_jobs import (
            NotebookEmbeddingJobContributor,
            PostgresNotebookEmbeddingWorkStore,
        )

        indexer = NotebookEmbeddingIndexer(
            PostgresNotebookRepository(database),
            PostgresEmbeddingRepository(database),
            selection.embedding,
            self._embedding_profile(),
        )
        NotebookEmbeddingJobContributor(
            indexer, PostgresNotebookEmbeddingWorkStore(database)
        ).register_jobs(registry)

    def build_relationship_discovery_model_pipeline(
        self,
        *,
        additional_candidate_providers: tuple[Any, ...] = (),
        verifier_version: str = "configured-model-verifier-v1",
    ) -> tuple[Any, Any]:
        """Build Stage 33B reasoning with the exact model adapter selected by WaxPrep.

        The returned processor and verifier do not invoke a model until a worker
        handles an approved source event. When the model gateway is enabled, the
        selected adapter is ``GatewayModelAdapter`` and the calls use its
        configured API route. This method does not invent a source producer or
        auto-register student-data ingestion.
        """
        from waxprep.database.postgres import PostgresDatabase
        from waxprep.database.relationship_discovery import (
            PostgresRelationshipDiscoveryRepository,
        )
        from waxprep.database.retrieval import (
            PostgresConversationRetrievalSource,
            postgres_notebook_knowledge_source,
            postgres_notebook_revision_source,
            postgres_relationship_assertion_source,
        )
        from waxprep.relationship_discovery_infrastructure import (
            TextGenerationModelAdapter,
            build_model_backed_discovery_processor,
        )
        from waxprep.retrieval.federation import RetrievalFederator

        database = self._database_resource
        if not isinstance(database, PostgresDatabase):
            raise DatabaseConfigurationError(
                "Stage 33B model processing requires the composed PostgreSQL database"
            )
        adapter = self._select_adapters().model
        if not callable(getattr(adapter, "generate_text", None)):
            raise TypeError(
                "the selected WaxPrep model adapter must implement the generic text-generation port"
            )
        retrieval = RetrievalFederator(
            (
                PostgresConversationRetrievalSource(database),
                postgres_relationship_assertion_source(database),
                postgres_notebook_revision_source(database),
                postgres_notebook_knowledge_source(database),
            ),
            observer=metrics.record_retrieval,
        )
        repository = PostgresRelationshipDiscoveryRepository(database)
        return build_model_backed_discovery_processor(
            cast(TextGenerationModelAdapter, adapter),
            retrieval,
            repository,
            additional_candidate_providers=additional_candidate_providers,
            verifier_version=verifier_version,
        )

    def _select_adapters(self) -> AdapterSelection:
        if self._selected_adapters is not None:
            return self._selected_adapters
        if self._adapters is not None:
            self._selected_adapters = self._adapters
            return self._adapters
        model: ModelAdapter
        if self._settings.model_gateway_enabled:
            # Settings validation guarantees these values are present when enabled.
            assert self._settings.model_gateway_base_url is not None
            assert self._settings.model_gateway_route is not None
            assert self._settings.model_gateway_api_key is not None
            model = GatewayModelAdapter(
                base_url=self._settings.model_gateway_base_url,
                model=self._settings.model_gateway_route,
                api_key=self._settings.model_gateway_api_key,
                timeout_seconds=self._settings.model_gateway_timeout_seconds,
            )
        else:
            model = FakeModelAdapter()
        embedding = None
        if self._settings.embedding_gateway_enabled:
            assert self._settings.embedding_gateway_base_url is not None
            assert self._settings.embedding_gateway_route is not None
            assert self._settings.embedding_gateway_api_key is not None
            embedding = self._create_embedding_provider(self._embedding_profile())
        selection = AdapterSelection(
            channel=FakeChannelAdapter(),
            model=model,
            tool=FakeTool(),
            embedding=embedding,
        )
        self._selected_adapters = selection
        return selection

    def _embedding_profile(self) -> EmbeddingProfile:
        """Build the explicit operator-selected embedding-space identity."""
        if not self._settings.embedding_gateway_enabled:
            raise DatabaseConfigurationError("Stage 38 embedding gateway is not enabled")
        assert self._settings.embedding_gateway_route is not None
        return EmbeddingProfile(
            profile_id=self._settings.embedding_profile_id,
            provider=self._settings.embedding_provider,
            model=self._settings.embedding_gateway_route,
            model_version=self._settings.embedding_model_version,
            dimensions=self._settings.embedding_dimensions,
            max_input_characters=self._settings.embedding_max_input_characters,
            chunk_overlap_characters=self._settings.embedding_chunk_overlap_characters,
            batch_size=self._settings.embedding_batch_size,
            query_prefix=self._settings.embedding_query_prefix,
            passage_prefix=self._settings.embedding_passage_prefix,
            output_dimensions_parameter=self._settings.embedding_output_dimensions_parameter,
        )

    def _create_embedding_provider(self, profile: EmbeddingProfile) -> EmbeddingProvider:
        """Resolve one provider-specific transport through the open composition seam.

        New API formats are added by registering an adapter factory; retrieval,
        indexing, database storage, CI and the model profile contract stay unchanged.
        """
        provider = self._settings.embedding_provider
        factory = self._embedding_provider_factories.get(provider)
        if factory is None and provider == "openai_compatible":
            factory = self._build_openai_compatible_embedding_provider
        if factory is None:
            raise DatabaseConfigurationError(
                f"No embedding provider adapter is registered for '{provider}'"
            )
        adapter = factory(self._settings, profile)
        if not callable(getattr(adapter, "embed", None)):
            raise TypeError("embedding provider factory must return an EmbeddingProvider")
        return adapter

    @staticmethod
    def _build_openai_compatible_embedding_provider(
        settings: Settings, profile: EmbeddingProfile
    ) -> EmbeddingProvider:
        """Default format adapter; unrelated provider formats register separately."""
        if (
            settings.embedding_gateway_base_url is None
            or settings.embedding_gateway_route is None
            or settings.embedding_gateway_api_key is None
        ):
            raise DatabaseConfigurationError("Embedding provider settings are incomplete")
        return GatewayEmbeddingAdapter(
            base_url=settings.embedding_gateway_base_url,
            model=settings.embedding_gateway_route,
            api_key=settings.embedding_gateway_api_key,
            profile=profile,
            timeout_seconds=settings.embedding_gateway_timeout_seconds,
        )

"""Stage 18 — composition root, application bundle and lifecycle integration."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from waxprep.adapters.fake_channel import FakeChannelAdapter
from waxprep.adapters.fake_model import FakeModelAdapter
from waxprep.adapters.fake_tool import FakeTool
from waxprep.composition import (
    AdapterSelection,
    ApplicationDependencies,
    AppState,
    CompositionRoot,
    register_application_components,
)
from waxprep.composition.application import _initialize_registries, _initialize_telemetry
from waxprep.composition.errors import CompositionError
from waxprep.config import Settings, settings
from waxprep.context.intelligence import InvestigationController
from waxprep.lifecycle import ApplicationLifecycle, BackgroundTaskSupervisor
from waxprep.main import create_app
from waxprep.notebook_knowledge import NotebookKnowledgeCurator
from waxprep.registries.channel import ChannelRegistry
from waxprep.registries.model import ModelRegistry
from waxprep.registries.tool import ToolRegistry

pytestmark = pytest.mark.integration


def build_dependencies(root: CompositionRoot | None = None) -> ApplicationDependencies:
    lifecycle = ApplicationLifecycle()
    supervisor = BackgroundTaskSupervisor()
    return (root or CompositionRoot(settings)).build(
        lifecycle=lifecycle,
        supervisor=supervisor,
    )


class TestCompositionRoot:
    def test_default_bundle_has_typed_dependencies(self):
        dependencies = build_dependencies()
        assert dependencies.settings is settings
        assert isinstance(dependencies.channel_registry, ChannelRegistry)
        assert isinstance(dependencies.model_registry, ModelRegistry)
        assert isinstance(dependencies.tool_registry, ToolRegistry)
        assert isinstance(dependencies.adapters.channel, FakeChannelAdapter)
        assert isinstance(dependencies.adapters.model, FakeModelAdapter)
        assert isinstance(dependencies.adapters.tool, FakeTool)
        assert dependencies.context_intelligence is None
        assert dependencies.notebook_knowledge_curator is None
        assert isinstance(dependencies.lifecycle, ApplicationLifecycle)
        assert isinstance(dependencies.supervisor, BackgroundTaskSupervisor)
        assert dependencies.channel_registry.list_all() == []

    def test_context_intelligence_is_composed_from_live_database_and_registered_reads(self):
        app_settings = Settings(
            database_enabled=True,
            database_url=SecretStr("postgresql://waxprep:password@localhost/waxprep"),
            database_tls_mode="disable",
        )
        dependencies = build_dependencies(CompositionRoot(app_settings))
        service = dependencies.context_intelligence
        assert isinstance(service, InvestigationController)
        assert isinstance(dependencies.notebook_knowledge_curator, NotebookKnowledgeCurator)
        assert {item.name for item in service.capabilities} == {
            "retrieval.search",
            "relationship.resolve_assertion",
            "notebook.resolve_revision",
            "notebook_knowledge.resolve_claim",
            "conversation.list_metadata",
            "conversation.resolve_record",
            "student_notebook.list_entries",
            "student_notebook.read_entry",
            "student_notebook.find_knowledge_neighborhood",
            "conversation.read_recent",
            "relationship_discovery.find_relevant",
            "relationship_discovery.find_cross_source_links",
        }
        assert all(item.read_only for item in service.capabilities)

    def test_context_intelligence_is_absent_when_model_has_no_text_generation(self):
        class InteractionOnlyModel:
            name = "interaction-only"

            async def generate(self, request):
                return await FakeModelAdapter().generate(request)

        app_settings = Settings(
            database_enabled=True,
            database_url=SecretStr("postgresql://waxprep:password@localhost/waxprep"),
            database_tls_mode="disable",
        )
        selection = AdapterSelection(
            channel=FakeChannelAdapter(),
            model=InteractionOnlyModel(),  # type: ignore[arg-type]
            tool=FakeTool(),
        )
        dependencies = build_dependencies(CompositionRoot(app_settings, adapters=selection))
        assert dependencies.context_intelligence is None

    def test_context_intelligence_is_absent_for_non_postgres_database_factory(self):
        class LifecycleOnlyDatabase:
            active = False

            async def start(self):
                return None

            async def stop(self):
                return None

        app_settings = Settings(
            database_enabled=True,
            database_url=SecretStr("postgresql://waxprep:password@localhost/waxprep"),
            database_tls_mode="disable",
        )
        root = CompositionRoot(
            app_settings, database_factory=lambda _settings: LifecycleOnlyDatabase()
        )
        assert build_dependencies(root).context_intelligence is None

    def test_each_build_creates_new_application_scope_instances(self):
        root = CompositionRoot(settings)
        first = build_dependencies(root)
        second = build_dependencies(root)
        assert first.channel_registry is not second.channel_registry
        assert first.settings is second.settings

    def test_explicit_adapter_selection_is_used(self):
        selection = AdapterSelection(
            channel=FakeChannelAdapter(),
            model=FakeModelAdapter(),
            tool=FakeTool(),
        )
        dependencies = build_dependencies(CompositionRoot(settings, adapters=selection))
        assert dependencies.adapters is selection

    def test_overrides_replace_registries(self):
        registry = ChannelRegistry()
        dependencies = build_dependencies(
            CompositionRoot(settings, overrides={ChannelRegistry: registry})
        )
        assert dependencies.channel_registry is registry

    def test_root_exposes_settings(self):
        assert CompositionRoot(settings).settings is settings

    def test_invalid_adapter_selection_is_rejected(self):
        with pytest.raises(ValueError, match="non-empty name"):
            AdapterSelection(channel=object(), model=FakeModelAdapter(), tool=FakeTool())

    def test_selected_adapters_satisfy_registry_protocols(self):
        from waxprep.registries.channel import ChannelAdapter
        from waxprep.registries.model import ModelAdapter
        from waxprep.registries.tool import Tool

        selection = build_dependencies().adapters
        assert isinstance(selection.channel, ChannelAdapter)
        assert isinstance(selection.model, ModelAdapter)
        assert isinstance(selection.tool, Tool)

    def test_composition_is_deferred_until_lifespan(self):
        app = create_app()
        assert app.state.app_state.dependencies is None
        assert app.state.app_state.registries_ready is False
        with TestClient(app):
            assert app.state.app_state.dependencies is not None
        assert app.state.app_state.dependencies is None
        assert app.state.app_state.registries_ready is False

    def test_application_bundle_is_shallowly_immutable(self):
        from dataclasses import FrozenInstanceError

        dependencies = build_dependencies()
        with pytest.raises(FrozenInstanceError):
            dependencies.channel_registry = ChannelRegistry()  # type: ignore[misc]
        # Contained application-owned objects remain usable/mutable under their
        # own ownership rules.
        dependencies.channel_registry.register("probe", FakeChannelAdapter())
        assert dependencies.channel_registry.is_registered("probe")

    def test_background_initialization_requires_composition(self):
        import asyncio

        from waxprep.composition.application import _start_background

        with pytest.raises(CompositionError, match="without composed"):
            asyncio.run(_start_background(AppState()))

    def test_background_start_failure_is_cleaned_up(self):
        import asyncio

        from waxprep.composition.application import _start_background

        class FailingBackground:
            def __init__(self):
                self.stopped = False

            @property
            def active(self):
                return False

            async def start(self):
                raise RuntimeError("broker failed")

            async def stop(self):
                self.stopped = True

        class FakeDependencies:
            background = FailingBackground()

        state = AppState()
        state.dependencies = FakeDependencies()  # type: ignore[assignment]
        with pytest.raises(RuntimeError, match="broker failed"):
            asyncio.run(_start_background(state))
        assert FakeDependencies.background.stopped is True

    def test_registry_initialization_requires_composition(self):
        with pytest.raises(CompositionError, match="without composed"):
            _initialize_registries(AppState())

    def test_telemetry_initialization_requires_composition(self):
        with pytest.raises(CompositionError, match="without composed"):
            _initialize_telemetry(AppState())


class TestApplicationComposition:
    def test_production_startup_does_not_call_registry_register_defaults(self, monkeypatch):
        def forbidden(_self) -> None:
            raise AssertionError("production must select adapters through composition")

        monkeypatch.setattr(ChannelRegistry, "register_defaults", forbidden)
        monkeypatch.setattr(ModelRegistry, "register_defaults", forbidden)
        monkeypatch.setattr(ToolRegistry, "register_defaults", forbidden)

        app = create_app()
        with TestClient(app) as client:
            assert client.get("/health/readiness").status_code == 200
            assert app.state.app_state.dependencies is not None
            assert app.state.app_state.channel_registry.is_registered("fake")
            assert app.state.app_state.model_registry.is_registered("fake")
            assert app.state.app_state.tool_registry.is_registered("fake_tool")

    def test_application_uses_composition_override(self):
        custom = ChannelRegistry()
        app = create_app(CompositionRoot(settings, overrides={ChannelRegistry: custom}))
        with TestClient(app):
            assert app.state.app_state.channel_registry is custom
            assert custom.is_registered("fake")

    def test_application_instances_have_separate_dependencies(self):
        first = create_app()
        second = create_app()
        with TestClient(first) as first_client, TestClient(second) as second_client:
            assert first.state.app_state.dependencies is not second.state.app_state.dependencies
            assert first_client.get("/health/readiness").status_code == 200
            assert second_client.get("/health/readiness").status_code == 200

    def test_composition_failure_rolls_back_startup(self):
        root = CompositionRoot(settings, overrides={ApplicationDependencies: object()})
        app = create_app(root)
        with pytest.raises(AttributeError):
            with TestClient(app):
                pass
        assert app.state.lifecycle.state.value == "failed"
        assert app.state.app_state.dependencies is None

    def test_app_state_reset_clears_dependencies(self):
        state = AppState()
        registry = ChannelRegistry()
        state.channel_registry = registry
        state.registries_ready = True
        state.shutting_down = True
        state.dependencies = build_dependencies()
        state.reset()
        assert state.channel_registry is None
        assert state.model_registry is None
        assert state.tool_registry is None
        assert state.dependencies is None
        assert state.registries_ready is False
        assert state.shutting_down is False

    def test_component_registration_is_one_authoritative_set(self):
        lifecycle = ApplicationLifecycle()
        supervisor = BackgroundTaskSupervisor()
        state = AppState()
        register_application_components(lifecycle, state, supervisor, CompositionRoot(settings))
        assert [component.name for component in lifecycle.components] == [
            "configuration",
            "composition",
            "model-adapter",
            "embedding-adapter",
            "database",
            "registries",
            "background",
            "telemetry",
        ]


def test_background_start_and_cleanup_failure_preserve_original_exception():
    import asyncio
    from types import SimpleNamespace

    from waxprep.composition.application import _start_background

    class Broken:
        async def start(self):
            raise RuntimeError("startup failed")

        async def stop(self):
            raise RuntimeError("cleanup failed")

    state = AppState()
    state.dependencies = SimpleNamespace(background=Broken())
    with pytest.raises(RuntimeError, match="startup failed") as exc:
        asyncio.run(_start_background(state))
    assert any("cleanup failed" in note for note in exc.value.__notes__)

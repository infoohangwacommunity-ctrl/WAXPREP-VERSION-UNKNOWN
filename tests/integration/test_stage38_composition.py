from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from waxprep.adapters.fake_channel import FakeChannelAdapter
from waxprep.adapters.fake_model import FakeModelAdapter
from waxprep.adapters.fake_tool import FakeTool
from waxprep.adapters.gateway_embedding import GatewayEmbeddingAdapter
from waxprep.composition import AdapterSelection, AppState, CompositionRoot
from waxprep.composition.application import (
    _start_embedding_adapter,
    _stop_embedding_adapter,
)
from waxprep.composition.errors import CompositionError
from waxprep.config import Environment, Settings
from waxprep.database.errors import DatabaseConfigurationError
from waxprep.database.postgres import PostgresDatabase
from waxprep.embeddings import EmbeddingPurpose, NotebookEmbeddingIndexer
from waxprep.main import create_app
from waxprep.retrieval.stage38 import Stage38SearchCoordinator


class _Provider:
    name = "custom-test-embedding"

    async def embed(self, texts, *, purpose: EmbeddingPurpose):
        return ()


class _NoLifecycleProvider:
    name = "provider-without-lifecycle"

    async def embed(self, texts, *, purpose: EmbeddingPurpose):
        return ()


def settings(*, database: bool = False, provider: str = "vendor_api") -> Settings:
    return Settings(
        _env_file=None,
        environment=Environment.TEST,
        database_enabled=database,
        database_url=SecretStr("postgresql+asyncpg://waxprep:pw@127.0.0.1/waxprep")
        if database
        else None,
        database_tls_mode="disable",
        embedding_gateway_enabled=True,
        embedding_gateway_base_url="https://embeddings.example.test",
        embedding_gateway_route="embed-route",
        embedding_gateway_api_key=SecretStr("dummy-secret"),
        embedding_provider=provider,
        embedding_dimensions=3,
    )


def test_selected_adapter_factory_composes_notebook_indexer_and_ci_semantic_source() -> None:
    root = CompositionRoot(
        settings(database=True),
        embedding_provider_factories={"vendor_api": lambda _settings, _profile: _Provider()},
    )
    dependencies = root.build(lifecycle=None, supervisor=None)
    assert isinstance(dependencies.notebook_embedding_indexer, NotebookEmbeddingIndexer)
    assert dependencies.context_intelligence is not None
    search_descriptor = next(
        item
        for item in dependencies.context_intelligence.capabilities
        if item.name == "retrieval.search"
    )
    assert "semantic" in search_descriptor.purpose
    assert "hybrid" in search_descriptor.purpose


def test_notebook_curator_enqueues_only_when_embedding_is_selected() -> None:
    selected_root = CompositionRoot(
        settings(database=True),
        database_factory=PostgresDatabase,
        embedding_provider_factories={"vendor_api": lambda _settings, _profile: _Provider()},
    )
    selected = selected_root.build(lifecycle=None, supervisor=None)
    assert selected.notebook_curator is not None
    assert selected.notebook_curator._repository._embedding_work_enabled is True

    disabled_settings = Settings(
        _env_file=None,
        environment=Environment.TEST,
        database_enabled=True,
        database_url=SecretStr("postgresql+asyncpg://waxprep:pw@127.0.0.1/waxprep"),
        database_tls_mode="disable",
    )
    disabled_root = CompositionRoot(disabled_settings, database_factory=PostgresDatabase)
    disabled = disabled_root.build(lifecycle=None, supervisor=None)
    assert disabled.notebook_curator is not None
    assert disabled.notebook_curator._repository._embedding_work_enabled is False


def test_worker_composes_notebook_embedding_job_for_selected_postgres_adapter() -> None:
    root = CompositionRoot(
        settings(database=True),
        database_factory=lambda configured: PostgresDatabase(configured),
        embedding_provider_factories={"vendor_api": lambda _settings, _profile: _Provider()},
    )
    dependencies = root.build_worker(lifecycle=None, supervisor=None)
    assert dependencies.database is not None
    assert dependencies.adapters.embedding is not None
    assert "notebook.embedding.revision.index" in dependencies.job_registry.task_names


def test_default_openai_compatible_factory_and_unavailable_profiles_fail_closed() -> None:
    selected = CompositionRoot(settings(provider="openai_compatible"))._select_adapters()
    assert isinstance(selected.embedding, GatewayEmbeddingAdapter)
    with pytest.raises(DatabaseConfigurationError, match="not enabled"):
        CompositionRoot(Settings(_env_file=None))._embedding_profile()
    with pytest.raises(DatabaseConfigurationError, match="incomplete"):
        CompositionRoot._build_openai_compatible_embedding_provider(
            Settings(_env_file=None),
            root_profile(),
        )


def root_profile():
    from waxprep.embeddings import EmbeddingProfile

    return EmbeddingProfile("id", "provider", "model", "version", 3)


def test_missing_or_invalid_provider_factory_fails_closed() -> None:
    with pytest.raises(
        DatabaseConfigurationError, match="No embedding provider adapter is registered"
    ):
        CompositionRoot(settings(provider="unknown_format"))._select_adapters()
    root = CompositionRoot(
        settings(),
        embedding_provider_factories={"vendor_api": lambda _settings, _profile: object()},
    )
    with pytest.raises(TypeError, match="must return an EmbeddingProvider"):
        root._select_adapters()


def test_adapter_selection_validates_embedding_name_and_operation() -> None:
    with pytest.raises(ValueError, match="non-empty name"):
        AdapterSelection(
            channel=FakeChannelAdapter(),
            model=FakeModelAdapter(),
            tool=FakeTool(),
            embedding=type("Unnamed", (), {"name": "", "embed": lambda *_args: None})(),
        )
    with pytest.raises(ValueError, match="embed operation"):
        AdapterSelection(
            channel=FakeChannelAdapter(),
            model=FakeModelAdapter(),
            tool=FakeTool(),
            embedding=type("NoEmbed", (), {"name": "named"})(),
        )


def test_embedding_lifecycle_missing_dependencies_and_non_managed_adapter() -> None:
    with pytest.raises(CompositionError, match="without composed dependencies"):
        asyncio.run(_start_embedding_adapter(AppState()))
    asyncio.run(_stop_embedding_adapter(AppState()))

    selection = AdapterSelection(
        channel=FakeChannelAdapter(),
        model=FakeModelAdapter(),
        tool=FakeTool(),
        embedding=_NoLifecycleProvider(),
    )
    dependencies = CompositionRoot(Settings(_env_file=None), adapters=selection).build(
        lifecycle=None,
        supervisor=None,
    )
    state = AppState()
    state.dependencies = dependencies
    asyncio.run(_start_embedding_adapter(state))
    asyncio.run(_stop_embedding_adapter(state))
    asyncio.run(_stop_embedding_adapter(AppState()))


def test_non_postgres_or_missing_provider_does_not_compose_indexer() -> None:
    non_database = CompositionRoot(
        settings(database=True),
        database_factory=lambda _settings: type(
            "LifecycleOnly",
            (),
            {"active": False, "start": lambda self: None, "stop": lambda self: None},
        )(),
        embedding_provider_factories={"vendor_api": lambda _settings, _profile: _Provider()},
    )
    dependencies = non_database.build(lifecycle=None, supervisor=None)
    assert dependencies.notebook_embedding_indexer is None
    no_provider_settings = Settings(
        _env_file=None,
        environment=Environment.TEST,
        database_enabled=True,
        database_url=SecretStr("postgresql+asyncpg://waxprep:pw@127.0.0.1/waxprep"),
        database_tls_mode="disable",
    )
    no_provider = CompositionRoot(no_provider_settings).build(lifecycle=None, supervisor=None)
    assert no_provider.notebook_embedding_indexer is None
    assert no_provider.context_intelligence is not None
    search_capability = no_provider.context_intelligence._executor._capabilities["retrieval.search"]
    assert isinstance(search_capability._source, Stage38SearchCoordinator)
    assert search_capability._source._semantic is None


def test_lifecycle_starts_and_stops_custom_embedding_adapter_through_app() -> None:
    provider = _Provider()
    selection = AdapterSelection(
        channel=FakeChannelAdapter(), model=FakeModelAdapter(), tool=FakeTool(), embedding=provider
    )
    app = create_app(CompositionRoot(Settings(_env_file=None), adapters=selection))
    with TestClient(app):
        assert app.state.app_state.dependencies.adapters.embedding is provider

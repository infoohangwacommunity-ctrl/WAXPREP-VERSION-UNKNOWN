"""Composition and lifecycle ownership for the optional gateway adapter."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from waxprep.adapters.fake_model import FakeModelAdapter
from waxprep.adapters.gateway_model import GatewayModelAdapter
from waxprep.composition import AppState, CompositionRoot
from waxprep.composition.application import _start_model_adapter, _stop_model_adapter
from waxprep.composition.errors import CompositionError
from waxprep.config import Environment, Settings
from waxprep.main import create_app


def gateway_settings() -> Settings:
    return Settings(
        _env_file=None,
        environment=Environment.TEST,
        model_gateway_enabled=True,
        model_gateway_base_url="https://gateway.invalid",
        model_gateway_route="teacher-route",
        model_gateway_api_key=SecretStr("not-a-real-key"),
    )


def test_default_composition_keeps_deterministic_fake():
    app = create_app(CompositionRoot(Settings(_env_file=None)))
    with TestClient(app):
        adapter = app.state.app_state.dependencies.adapters.model
        assert isinstance(adapter, FakeModelAdapter)


def test_explicit_gateway_selection_starts_and_releases_client_without_network_call():
    app = create_app(CompositionRoot(gateway_settings()))
    with TestClient(app) as client:
        adapter = app.state.app_state.dependencies.adapters.model
        assert isinstance(adapter, GatewayModelAdapter)
        assert adapter._client is not None
        assert client.get("/health/readiness").status_code == 200
    assert adapter._client is None


def test_model_adapter_lifecycle_rejects_missing_dependencies_and_stops_idempotently():
    state = AppState()
    with pytest.raises(CompositionError, match="cannot start without composed dependencies"):
        asyncio.run(_start_model_adapter(state))
    asyncio.run(_stop_model_adapter(state))


def test_explicit_adapter_override_wins_over_gateway_settings():
    from waxprep.adapters.fake_channel import FakeChannelAdapter
    from waxprep.adapters.fake_tool import FakeTool
    from waxprep.composition import AdapterSelection

    chosen = FakeModelAdapter()
    selection = AdapterSelection(
        channel=FakeChannelAdapter(),
        model=chosen,
        tool=FakeTool(),
    )
    app = create_app(CompositionRoot(gateway_settings(), adapters=selection))
    with TestClient(app):
        assert app.state.app_state.dependencies.adapters.model is chosen

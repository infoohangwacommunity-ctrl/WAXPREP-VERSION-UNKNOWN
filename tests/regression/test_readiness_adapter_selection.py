"""Regression: readiness must check the *selected* adapters, not hardcoded names.

Bug guarded against
-------------------
``_readiness_failure_reason`` in ``src/waxprep/main.py`` asked the registries
whether ``"fake"`` / ``"fake_tool"`` were registered. That was only correct
while the fake adapters were the only ones the composition root could select.

Since Stage 18 the composition root accepts an arbitrary ``AdapterSelection``,
and ``_initialize_registries`` registers each adapter under its own ``name``.
A deployment that selects adapters under different names therefore registers
``whatsapp`` / ``alternate-model-adapter`` / ``calculator`` while readiness keeps looking for
``fake`` and returns ``503 channel_registry_not_initialized`` forever, even
though the application is fully initialised and ``lifecycle.state is READY``.

Readiness is a check over what was selected. The authority for "what was
selected" is ``app_state.dependencies.adapters``.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from waxprep.adapters.fake_channel import FakeChannelAdapter
from waxprep.adapters.fake_model import FakeModelAdapter
from waxprep.adapters.fake_tool import FakeTool
from waxprep.composition import AdapterSelection, CompositionRoot
from waxprep.config import settings
from waxprep.main import create_app
from waxprep.registries.channel import ChannelRegistry

pytestmark = pytest.mark.regression


class _RenamedChannel(FakeChannelAdapter):
    name = "whatsapp"


class _AlternateModelAdapter(FakeModelAdapter):
    # This is an internal adapter key, not an external model/deployment name.
    name = "alternate-model-adapter"


class _RenamedTool(FakeTool):
    name = "calculator"


def _app_with_alternate_adapters() -> object:
    selection = AdapterSelection(
        channel=_RenamedChannel(),
        model=_AlternateModelAdapter(),
        tool=_RenamedTool(),
    )
    return create_app(CompositionRoot(settings, adapters=selection))


def test_readiness_is_ready_when_custom_named_adapters_are_registered() -> None:
    """The reported bug: ready lifecycle + registered custom adapters → 200."""
    app = _app_with_alternate_adapters()
    with TestClient(app) as client:
        app_state = app.state.app_state
        assert app_state.channel_registry.list_all() == ["whatsapp"]
        assert app_state.model_registry.list_all() == ["alternate-model-adapter"]
        assert app_state.tool_registry.list_all() == ["calculator"]

        response = client.get("/health/readiness")

        assert response.status_code == 200, response.json()
        assert response.json()["status"] == "ready"


def test_readiness_still_reports_missing_selected_channel() -> None:
    """A selected adapter that is not registered must still fail readiness."""
    app = _app_with_alternate_adapters()
    with TestClient(app) as client:
        app_state = app.state.app_state
        app_state.channel_registry = None

        response = client.get("/health/readiness")

        assert response.status_code == 503
        assert response.json()["reason"] == "channel_registry_not_initialized"


def test_readiness_reports_missing_selected_model() -> None:
    app = _app_with_alternate_adapters()
    with TestClient(app) as client:
        app.state.app_state.model_registry = None

        response = client.get("/health/readiness")

        assert response.status_code == 503
        assert response.json()["reason"] == "model_registry_not_initialized"


def test_readiness_reports_missing_selected_tool() -> None:
    app = _app_with_alternate_adapters()
    with TestClient(app) as client:
        app.state.app_state.tool_registry = None

        response = client.get("/health/readiness")

        assert response.status_code == 503
        assert response.json()["reason"] == "tool_registry_not_initialized"


def test_readiness_checks_the_selected_name_not_any_registered_name() -> None:
    """An unrelated adapter under a different name must not satisfy readiness."""
    app = _app_with_alternate_adapters()
    with TestClient(app) as client:
        app_state = app.state.app_state

        wrong = ChannelRegistry()
        wrong.register("something_else", _RenamedChannel())
        app_state.channel_registry = wrong

        response = client.get("/health/readiness")

        assert response.status_code == 503
        assert response.json()["reason"] == "channel_registry_not_initialized"

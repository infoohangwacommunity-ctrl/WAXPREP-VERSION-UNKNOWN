"""ASGI logging follows the selected root without claiming per-app isolation."""

import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import waxprep.main as main
from waxprep.composition import CompositionRoot
from waxprep.config import Settings
from waxprep.lifecycle import ApplicationLifecycle, LifecycleComponent, LifecycleState


@pytest.mark.integration
def test_asgi_uses_selected_root_settings_for_logging(monkeypatch):
    calls = []
    monkeypatch.setattr(main, "configure_logging", lambda **kwargs: calls.append(kwargs))
    selected = Settings(environment="test", log_level="ERROR", log_json=False)
    app = main.create_app(CompositionRoot(selected))
    with TestClient(app) as client:
        assert calls == [
            {
                "level": "ERROR",
                "json_output": False,
                "service_version": "0.1.0",
                "environment": "test",
            }
        ]
        assert app.state.app_state.dependencies.settings is selected
        assert client.get("/health/readiness").status_code == 200
        assert app.state.lifecycle.state is LifecycleState.READY
    assert app.state.lifecycle.state is LifecycleState.STOPPED
    assert app.state.app_state.dependencies is None


@pytest.mark.integration
def test_embedded_lifespan_with_custom_lifecycle_and_no_root_uses_defaults(monkeypatch):
    events = []
    monkeypatch.setattr(
        main, "configure_logging", lambda **kwargs: events.append(("logging", kwargs))
    )
    lifecycle = ApplicationLifecycle()
    lifecycle.register(
        LifecycleComponent(
            name="embedded",
            initialize=lambda: events.append(("start", None)),
            release=lambda: events.append(("stop", None)),
        )
    )
    app = FastAPI(lifespan=main.lifespan)
    app.state.lifecycle = lifecycle
    with TestClient(app):
        assert events == [
            (
                "logging",
                {
                    "level": main.settings.log_level.value,
                    "json_output": main.settings.log_json,
                    "service_version": "0.1.0",
                    "environment": main.settings.environment.value,
                },
            ),
            ("start", None),
        ]
        assert lifecycle.state is LifecycleState.READY
    assert events[-1] == ("stop", None)
    assert lifecycle.state is LifecycleState.STOPPED


@pytest.mark.integration
def test_selected_root_logging_precedes_failure_and_rollback(monkeypatch):
    events = []
    monkeypatch.setattr(
        main, "configure_logging", lambda **kwargs: events.append(("logging", kwargs))
    )
    lifecycle = ApplicationLifecycle()
    lifecycle.register(
        LifecycleComponent(
            name="acquired",
            initialize=lambda: events.append(("start", None)),
            release=lambda: events.append(("rollback", None)),
        )
    )

    def fail():
        raise RuntimeError("startup failure")

    lifecycle.register(LifecycleComponent(name="broken", initialize=fail))
    app = FastAPI(lifespan=main.lifespan)
    app.state.lifecycle = lifecycle
    app.state.composition_root = CompositionRoot(
        Settings(environment="test", log_level="ERROR", log_json=False)
    )
    with pytest.raises(RuntimeError, match="startup failure"), TestClient(app):
        pytest.fail("startup should not succeed")
    assert events == [
        (
            "logging",
            {
                "level": "ERROR",
                "json_output": False,
                "service_version": "0.1.0",
                "environment": "test",
            },
        ),
        ("start", None),
        ("rollback", None),
    ]
    assert lifecycle.state is LifecycleState.FAILED
    assert app.state.app_state.dependencies is None


@pytest.mark.integration
def test_actual_logging_is_reconfigured_process_wide_at_each_startup():
    # A subprocess contains the intentional changes to the process root logger.
    script = """
import io, json, logging
from contextlib import redirect_stdout
import structlog
from fastapi.testclient import TestClient
from waxprep.composition import CompositionRoot
from waxprep.config import Settings
from waxprep.main import create_app

out = io.StringIO()
with redirect_stdout(out):
    first = create_app(CompositionRoot(Settings(environment="test", log_level="ERROR", log_json=True)))
    with TestClient(first):
        assert logging.getLogger().level == logging.ERROR
        structlog.get_logger().warning("first_filtered")
        structlog.get_logger().error("first_record")
    second = create_app(CompositionRoot(Settings(environment="development", log_level="WARNING", log_json=True)))
    with TestClient(second):
        assert logging.getLogger().level == logging.WARNING
        structlog.get_logger().warning("second_record")
    # Shutdown does not restore the first application's process-wide settings.
    assert logging.getLogger().level == logging.WARNING
records = [json.loads(line) for line in out.getvalue().splitlines()]
assert not any(record["event"] == "first_filtered" for record in records)
first_record = next(record for record in records if record["event"] == "first_record")
second_record = next(record for record in records if record["event"] == "second_record")
assert first_record["deployment.environment"] == "test"
assert second_record["deployment.environment"] == "development"
"""
    subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[2],
        check=True,
        capture_output=True,
        text=True,
    )

"""Regression tests for explicit process-wide logging configuration."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import waxprep.main as main
import waxprep.scheduler as scheduler
import waxprep.worker as worker
from waxprep.config import settings


@pytest.mark.integration
def test_importing_asgi_entrypoint_does_not_reconfigure_root_logging() -> None:
    script = (
        "import logging; "
        "before=(logging.root.level, tuple(logging.root.handlers)); "
        "import waxprep.main; "
        "after=(logging.root.level, tuple(logging.root.handlers)); "
        "assert after == before"
    )
    subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[2],
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.mark.integration
@pytest.mark.parametrize("module", (worker, scheduler))
def test_worker_and_scheduler_configuration_initialize_logging(module) -> None:
    calls = []
    with patch.object(
        module, "configure_logging", side_effect=lambda **kwargs: calls.append(kwargs)
    ):
        if module is worker:
            module._initialize_configuration(settings)
        else:
            module._initialize_configuration()

    assert calls == [
        {
            "level": settings.log_level.value,
            "json_output": settings.log_json,
            "service_version": "0.1.0",
            "environment": settings.environment.value,
        }
    ]


@pytest.mark.integration
def test_asgi_lifespan_configures_logging_before_startup(monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(main, "configure_logging", lambda **kwargs: calls.append(kwargs))
    with TestClient(main.create_app()):
        assert calls == [
            {
                "level": settings.log_level.value,
                "json_output": settings.log_json,
                "service_version": "0.1.0",
                "environment": settings.environment.value,
            }
        ]

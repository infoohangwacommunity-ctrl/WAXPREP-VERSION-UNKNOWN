"""Entrypoints must configure logging from their own composition roots."""

from __future__ import annotations

import asyncio

import pytest

import waxprep.worker as worker
from waxprep.background.registry import JobHandler, JobRegistry
from waxprep.background.runtime import WorkerBackgroundRuntime
from waxprep.composition import CompositionRoot
from waxprep.config import Settings
from waxprep.contracts.models.result import OperationResult, OperationStatus, OperationSuccess


class _WorkerRuntime:
    active = False

    async def start(self) -> None:
        self.active = True

    async def stop(self) -> None:
        self.active = False

    async def submit(self, envelope) -> str:
        raise AssertionError("worker does not submit")

    async def consume(self, stop_event: asyncio.Event) -> None:
        await stop_event.wait()


@pytest.mark.integration
def test_worker_uses_injected_root_settings_for_logging(monkeypatch) -> None:
    config = Settings(environment="test", log_level="ERROR", log_json=False, _env_file=None)
    calls = []
    monkeypatch.setattr(worker, "configure_logging", lambda **kw: calls.append(kw))
    fake = _WorkerRuntime()
    root = CompositionRoot(config, overrides={WorkerBackgroundRuntime: fake})

    async def handler(_envelope) -> OperationResult:  # noqa: RUF029
        return OperationResult(OperationSuccess(status=OperationStatus.SUCCESS))

    registry = JobRegistry()
    registry.register(JobHandler("waxprep.test.logging", OperationSuccess, handler))
    process = worker.BackgroundWorker(composition_root=root, registry=registry)

    async def scenario() -> None:
        stop = asyncio.Event()
        stop.set()
        await asyncio.wait_for(process.run(stop), timeout=3)

    asyncio.run(scenario())
    assert calls == [
        {"level": "ERROR", "json_output": False, "service_version": "0.1.0", "environment": "test"}
    ]

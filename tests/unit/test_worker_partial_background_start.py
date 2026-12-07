"""Worker cleanup after a custom runtime partially starts then fails."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from waxprep.background.registry import JobRegistry
from waxprep.background.runtime import WorkerBackgroundRuntime
from waxprep.composition import CompositionRoot
from waxprep.config import settings
from waxprep.worker import (
    BackgroundWorker,
    _start_background,
    _start_database,
    _start_embedding_adapter,
    _stop_background,
    _WorkerState,
)


class _PartialRuntime:
    active = False

    def __init__(self, startup_error: BaseException, cleanup_error: BaseException | None = None):
        self.startup_error = startup_error
        self.cleanup_error = cleanup_error
        self.acquired = False
        self.stops = 0

    async def start(self):
        self.acquired = True
        raise self.startup_error

    async def stop(self):
        self.stops += 1
        self.acquired = False
        if self.cleanup_error is not None:
            raise self.cleanup_error

    async def embed(self, _texts, *, purpose):
        raise AssertionError("unexpected embedding request")

    async def submit(self, _envelope):
        raise AssertionError("unexpected submission")

    async def consume(self, _stop_event):
        raise AssertionError("unexpected consumption")


def test_stop_without_composed_worker_is_safe() -> None:
    asyncio.run(_stop_background(_WorkerState()))


def test_worker_rolls_back_custom_runtime_whose_start_fails() -> None:
    original = RuntimeError("startup failed")
    runtime = _PartialRuntime(original)
    root = CompositionRoot(settings, overrides={WorkerBackgroundRuntime: runtime})
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(
            BackgroundWorker(composition_root=root, registry=JobRegistry()).run(asyncio.Event())
        )
    assert caught.value is original
    assert runtime.stops == 1
    assert not runtime.acquired


@pytest.mark.parametrize("resource", ["database", "embedding"])
def test_worker_cleans_up_other_partially_started_resources(resource: str) -> None:
    original = RuntimeError("startup failed")
    runtime = _PartialRuntime(original)
    state = _WorkerState(
        SimpleNamespace(database=runtime, adapters=SimpleNamespace(embedding=runtime))
    )
    start = _start_database if resource == "database" else _start_embedding_adapter
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(start(state))
    assert caught.value is original
    assert runtime.stops == 1
    assert not runtime.acquired


def test_worker_partial_start_preserves_failure_and_redacts_cleanup_detail() -> None:
    original = RuntimeError("startup failed")
    runtime = _PartialRuntime(original, RuntimeError("synthetic-secret"))
    with pytest.raises(RuntimeError) as caught:
        asyncio.run(_start_background(_WorkerState(SimpleNamespace(background=runtime))))
    assert caught.value is original
    assert runtime.stops == 1
    assert not runtime.acquired
    assert "RuntimeError" in original.__notes__[0]
    assert "synthetic-secret" not in original.__notes__[0]


def test_worker_partial_start_cleanup_preserves_cancellation() -> None:
    original = asyncio.CancelledError()
    runtime = _PartialRuntime(original, RuntimeError("cleanup failure"))
    with pytest.raises(asyncio.CancelledError) as caught:
        asyncio.run(_start_background(_WorkerState(SimpleNamespace(background=runtime))))
    assert caught.value is original
    assert runtime.stops == 1
    assert not runtime.acquired

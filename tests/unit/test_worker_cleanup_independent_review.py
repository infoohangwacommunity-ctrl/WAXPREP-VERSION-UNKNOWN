"""Independent regression: cancellation during failed-start cleanup."""

import asyncio
from types import SimpleNamespace

import pytest

from waxprep.worker import _start_background, _WorkerState


def test_cancel_during_cleanup_is_not_converted_to_an_ordinary_failure():
    async def scenario():
        cleanup_started = asyncio.Event()

        class Runtime:
            async def start(self):
                raise RuntimeError("original startup failure")

            async def stop(self):
                cleanup_started.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(
            _start_background(_WorkerState(SimpleNamespace(background=Runtime())))
        )
        await cleanup_started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())


def test_cleanup_timeout_is_bounded_and_original_error_survives(monkeypatch):
    import waxprep.worker as worker

    async def scenario():
        original = RuntimeError("failure")

        class Runtime:
            async def start(self):
                raise original

            async def stop(self):
                await asyncio.Event().wait()

        monkeypatch.setattr(worker, "_FAILED_START_CLEANUP_SECONDS", 0.02)
        with pytest.raises(RuntimeError) as caught:
            await asyncio.wait_for(
                worker._start_background(_WorkerState(SimpleNamespace(background=Runtime()))), 1
            )
        assert caught.value is original
        assert "TimeoutError" in original.__notes__[0]

    asyncio.run(scenario())


def test_repeated_cancel_keeps_original_cancellation(monkeypatch):
    import waxprep.worker as worker

    async def scenario():
        cleanup_started = asyncio.Event()

        class Runtime:
            async def start(self):
                await asyncio.Event().wait()

            async def stop(self):
                cleanup_started.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(
            worker._start_background(_WorkerState(SimpleNamespace(background=Runtime())))
        )
        await asyncio.sleep(0)
        task.cancel()
        await cleanup_started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError) as caught:
            await task
        assert "cleanup was cancelled" in caught.value.__notes__[0]

    asyncio.run(scenario())


def test_actual_task_cancel_during_start_cleans_before_propagation():
    async def scenario():
        startup_started = asyncio.Event()
        events = []

        class Runtime:
            async def start(self):
                events.append("acquired")
                startup_started.set()
                await asyncio.Event().wait()

            async def stop(self):
                events.append("released")

        task = asyncio.create_task(
            _start_background(_WorkerState(SimpleNamespace(background=Runtime())))
        )
        await startup_started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert events == ["acquired", "released"]

    asyncio.run(scenario())


@pytest.mark.parametrize("fail", ["database", "embedding", "background", None])
def test_real_worker_resource_order_and_graceful_shutdown(fail):
    from waxprep.config import Settings
    from waxprep.worker import BackgroundWorker

    events = []
    original = RuntimeError("startup failure")

    class Runtime:
        def __init__(self, name):
            self.name = name

        async def start(self):
            events.append("start:" + self.name)
            if self.name == fail:
                raise original

        async def stop(self):
            events.append("stop:" + self.name)

        async def embed(self, texts, *, purpose):
            raise AssertionError

        async def consume(self, stop_event):
            events.append("consume")
            await stop_event.wait()

    class Root:
        settings = Settings(_env_file=None).model_copy(
            update={"database_enabled": True, "embedding_gateway_enabled": True}
        )

        def build_worker(self, **kwargs):
            return SimpleNamespace(
                database=Runtime("database"),
                adapters=SimpleNamespace(embedding=Runtime("embedding")),
                background=Runtime("background"),
                job_registry=SimpleNamespace(task_names=("test.job",)),
            )

    async def scenario():
        stop = asyncio.Event()
        stop.set()
        if fail is None:
            await BackgroundWorker(composition_root=Root()).run(stop)
        else:
            with pytest.raises(RuntimeError) as caught:
                await BackgroundWorker(composition_root=Root()).run(stop)
            assert caught.value is original

    asyncio.run(scenario())
    if fail == "database":
        assert events == ["start:database", "stop:database"]
    elif fail == "embedding":
        assert events == ["start:database", "start:embedding", "stop:embedding", "stop:database"]
    elif fail == "background":
        assert events == [
            "start:database",
            "start:embedding",
            "start:background",
            "stop:background",
            "stop:embedding",
            "stop:database",
        ]
    else:
        assert events == [
            "start:database",
            "start:embedding",
            "start:background",
            "consume",
            "stop:background",
            "stop:embedding",
            "stop:database",
        ]


def test_lifecycle_timeout_during_failed_start_cleanup_rolls_back():
    from waxprep.lifecycle import ApplicationLifecycle, LifecycleComponent, LifecycleTimeouts

    async def scenario():
        events = []
        startup_error = RuntimeError("startup failure")

        class Runtime:
            async def start(self):
                raise startup_error

            async def stop(self):
                events.append("stop-enter")
                try:
                    await asyncio.Event().wait()
                finally:
                    events.append("stop-interrupted")

        lifecycle = ApplicationLifecycle(timeouts=LifecycleTimeouts(component_seconds=0.02))
        lifecycle.register(
            LifecycleComponent(
                name="prior",
                initialize=lambda: events.append("acquired"),
                release=lambda: events.append("released"),
            )
        )
        state = _WorkerState(SimpleNamespace(background=Runtime()))
        lifecycle.register(
            LifecycleComponent(
                name="background",
                initialize=lambda: _start_background(state),
                depends_on=("prior",),
            )
        )
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(lifecycle.start(), 1)
        assert events == ["acquired", "stop-enter", "stop-interrupted", "released"]

    asyncio.run(scenario())

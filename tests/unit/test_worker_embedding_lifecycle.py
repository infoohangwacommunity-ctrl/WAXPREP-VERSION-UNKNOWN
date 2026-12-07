from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from waxprep.embeddings import EmbeddingPurpose, EmbeddingVector
from waxprep.worker import (
    _start_database,
    _start_embedding_adapter,
    _stop_database,
    _stop_embedding_adapter,
    _WorkerState,
)


class _Resource:
    def __init__(self):
        self.started = 0
        self.stopped = 0

    async def start(self):
        self.started += 1

    async def stop(self):
        self.stopped += 1


class _Provider:
    def __init__(self):
        self.started = 0
        self.stopped = 0

    async def embed(
        self, _texts: tuple[str, ...], *, purpose: EmbeddingPurpose
    ) -> tuple[EmbeddingVector, ...]:
        _ = purpose
        return ()

    async def start(self):
        self.started += 1

    async def stop(self):
        self.stopped += 1


def test_worker_starts_and_stops_database_and_embedding_transport() -> None:
    database = _Resource()
    provider = _Provider()
    state = _WorkerState(
        SimpleNamespace(database=database, adapters=SimpleNamespace(embedding=provider))
    )
    asyncio.run(_start_database(state))
    asyncio.run(_start_embedding_adapter(state))
    asyncio.run(_stop_embedding_adapter(state))
    asyncio.run(_stop_database(state))
    assert (database.started, database.stopped) == (1, 1)
    assert (provider.started, provider.stopped) == (1, 1)


def test_worker_adapter_start_requires_composition_and_cleanup_is_safe() -> None:
    state = _WorkerState()
    with pytest.raises(RuntimeError, match="not composed"):
        asyncio.run(_start_embedding_adapter(state))
    asyncio.run(_start_database(state))
    asyncio.run(_stop_database(state))
    asyncio.run(_stop_embedding_adapter(state))

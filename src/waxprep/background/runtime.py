"""Application-facing background submission boundary.

Components submit work through ``BackgroundRuntime.submit`` without importing
Taskiq, a broker package or a worker implementation. The runtime adapter owns
the framework integration; the composition root selects it.
"""

from __future__ import annotations

import asyncio
from typing import Any, Protocol

from waxprep.background.errors import BackgroundUnavailableError
from waxprep.contracts.envelopes import MessageEnvelope


class BackgroundRuntime(Protocol):
    """Capability required by application code that submits background work."""

    @property
    def active(self) -> bool: ...

    async def start(self) -> None: ...

    async def stop(self) -> None:
        """Release resources safely after success, partial start, or repeated calls."""
        ...

    async def submit(self, envelope: MessageEnvelope[Any]) -> str:
        """Submit a validated envelope and return the framework job id."""
        ...


class WorkerBackgroundRuntime(BackgroundRuntime, Protocol):
    """Worker-side capability: consume pending jobs until shutdown."""

    async def consume(self, stop_event: asyncio.Event) -> None: ...


class UnavailableBackgroundRuntime:
    """Inactive adapter used when the optional Taskiq extra is absent.

    Startup and shutdown are harmless no-ops so optional background support does
    not prevent the application from starting. Submission and worker consumption
    fail explicitly with ``BackgroundUnavailableError``; work is never silently
    accepted or discarded by this stand-in.
    """

    @property
    def active(self) -> bool:
        return False

    async def start(self) -> None:  # noqa: RUF029
        return None

    async def stop(self) -> None:  # noqa: RUF029
        return None

    async def submit(self, envelope: MessageEnvelope[Any]) -> str:  # noqa: RUF029
        del envelope
        raise BackgroundUnavailableError(
            "Background execution is unavailable; install the background extra"
        )

    async def consume(self, stop_event: asyncio.Event) -> None:  # noqa: RUF029
        del stop_event
        raise BackgroundUnavailableError(
            "Background execution is unavailable; install the background extra"
        )

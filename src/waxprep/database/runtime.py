"""Lifecycle-only database runtime contract used by composition.

The concrete PostgreSQL adapter owns its engine and session factory internally.
This protocol intentionally exposes only lifecycle state and start/stop methods;
application intelligence receives no SQLAlchemy engine, session or query API.
Future data-access adapters may use infrastructure-owned capabilities, while
application/domain consumers depend on their own narrow persistence contracts.
"""

from __future__ import annotations

from typing import Protocol


class DatabaseRuntime(Protocol):
    """Lifecycle-owned database capability supplied by composition."""

    @property
    def active(self) -> bool: ...

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

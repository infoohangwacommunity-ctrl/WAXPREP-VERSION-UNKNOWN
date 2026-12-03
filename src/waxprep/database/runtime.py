"""Application-facing database connection and session boundary.

The runtime owns one SQLAlchemy async engine and its session factory for one
application lifecycle. It deliberately does not define tables, repositories,
transactions for business operations, migrations, tenancy or student data; those
are later-stage responsibilities. The Protocol lets composition inject a
compatible runtime without making application code construct engines itself.
"""

from __future__ import annotations

from typing import Any, Protocol


class DatabaseRuntime(Protocol):
    """Lifecycle-owned database capability supplied by composition."""

    @property
    def active(self) -> bool: ...

    @property
    def engine(self) -> Any: ...

    @property
    def sessions(self) -> Any: ...

    async def start(self) -> None: ...

    async def stop(self) -> None: ...

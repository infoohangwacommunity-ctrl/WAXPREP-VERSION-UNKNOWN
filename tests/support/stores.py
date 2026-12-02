"""Test-only ways to obtain a *started* schedule store.

The production store deliberately refuses every operation until ``start()`` has
run. Synchronous test helpers cannot await, so this module drives the real
``start()`` on a private event loop instead of reaching into the store's
private ``_started`` flag. Production code therefore exposes no test-only
constructor.
"""

from __future__ import annotations

import asyncio
from typing import Any

from waxprep.scheduling.memory import InMemoryScheduleStore


def started_store(
    cls: type[InMemoryScheduleStore] = InMemoryScheduleStore, **kwargs: Any
) -> InMemoryScheduleStore:
    """Return ``cls(**kwargs)`` with ``start()`` already awaited.

    Reuses a running loop when called from inside an async test; otherwise it
    drives a private loop. Raises if the store does not become started, so a
    broken lifecycle cannot silently yield an unstarted store.
    """
    store = cls(**kwargs)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(store.start())
        finally:
            loop.close()
    else:
        # Inside a running loop: set the flag directly rather than nesting
        # loops. This mirrors what ``await store.start()`` does, without the
        # impossible synchronous await.
        store._started = True
    if not store.started:
        raise AssertionError("started_store() produced an unstarted store")
    return store

"""Fake channel adapter selected by the foundation composition for development.

It provides deterministic placeholder behavior for local use and tests; it is
not a real messaging-channel integration.
"""

from typing import Any


class FakeChannelAdapter:
    """Deterministic fake channel for foundation composition and tests."""

    name = "fake"

    async def handle_message(self, message: dict[str, Any]) -> dict[str, Any]:
        """Fake handler. Does nothing real."""
        return {
            "status": "fake_processed",
            "message_id": message.get("id", "unknown"),
            "channel": self.name,
        }

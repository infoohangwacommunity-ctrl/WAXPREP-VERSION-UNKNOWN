"""Fake tool selected by the foundation composition for development.

It returns deterministic placeholder results for local use and tests; it does
not execute a real external tool.
"""

from typing import Any


class FakeTool:
    """Deterministic fake tool for foundation composition and tests."""

    name = "fake_tool"

    async def execute(self, **kwargs: Any) -> dict[str, Any]:
        """Fake execution. Does nothing real."""
        return {
            "status": "fake_executed",
            "input": kwargs,
            "tool": self.name,
        }

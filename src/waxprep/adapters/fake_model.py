"""Fake model adapter selected by foundation composition for development.

It returns deterministic placeholder text for local use and tests; it is not a
model-provider integration or an AI inference capability.
"""


class FakeModelAdapter:
    """Deterministic placeholder model adapter for foundation use and tests."""

    name = "fake"

    async def generate(self, prompt: str) -> str:
        """Fake generator. Returns fake response."""
        return f"Fake response to: {prompt[:50]}..."

"""Fake model implementation for local composition and contract conformance.

It returns deterministic placeholder text; it is not a model integration or an
AI inference capability.
"""

from waxprep.contracts.models.model_interaction import (
    ModelCompletion,
    ModelInteractionRequest,
    ModelInteractionResponse,
)


class FakeModelAdapter:
    """Deterministic placeholder that satisfies the model invocation port."""

    name = "fake"

    async def generate(
        self, request: ModelInteractionRequest
    ) -> ModelInteractionResponse:
        """Return a deterministic completed placeholder response."""
        return ModelInteractionResponse(
            text=f"Fake response to: {request.text[:50]}...",
            completion=ModelCompletion.COMPLETED,
        )

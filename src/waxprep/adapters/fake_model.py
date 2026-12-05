"""Fake model implementation for local composition and contract conformance.

It returns deterministic placeholder text; it is not a model integration or an
AI inference capability.
"""

import json

from waxprep.contracts.models.model_interaction import (
    ModelCompletion,
    ModelInteractionRequest,
    ModelInteractionResponse,
)
from waxprep.contracts.models.text_generation import (
    ModelTextGenerationRequest,
    ModelTextGenerationResponse,
)


class FakeModelAdapter:
    """Deterministic placeholder that satisfies the model invocation port."""

    name = "fake"

    async def generate(self, request: ModelInteractionRequest) -> ModelInteractionResponse:
        """Return a deterministic completed placeholder response."""
        return ModelInteractionResponse(
            text=f"Fake response to: {request.student_message[:50]}...",
            completion=ModelCompletion.COMPLETED,
        )

    async def generate_text(
        self, request: ModelTextGenerationRequest
    ) -> ModelTextGenerationResponse:
        """Return a no-retrieval plan in test/development composition only."""
        del request
        return ModelTextGenerationResponse(
            text=json.dumps({
                "calls": [],
                "sufficient": True,
                "selected_evidence_ids": [],
                "unresolved_questions": [],
            }),
            completion=ModelCompletion.COMPLETED,
        )

"""Stage 29 — local model invocation request/response contract."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from waxprep.contracts.models.model_interaction import (
    ModelCompletion,
    ModelInteractionRequest,
    ModelInteractionResponse,
)

pytestmark = pytest.mark.contract


class TestModelInteractionRequest:
    def test_accepts_nonempty_utf8_text(self):
        request = ModelInteractionRequest(text="  hello 🌍  ")

        assert request.text == "  hello 🌍  "

    def test_rejects_empty_text(self):
        with pytest.raises(ValidationError):
            ModelInteractionRequest(text="")

    def test_accepts_whitespace_only_text_without_trimming(self):
        assert ModelInteractionRequest(text="  ").text == "  "

    def test_rejects_missing_text(self):
        with pytest.raises(ValidationError):
            ModelInteractionRequest()  # type: ignore[call-arg]

    def test_rejects_non_string_text_in_strict_mode(self):
        with pytest.raises(ValidationError):
            ModelInteractionRequest(text=123)  # type: ignore[arg-type]

    def test_rejects_unpaired_surrogate(self):
        with pytest.raises(ValidationError, match="UTF-8 encodable"):
            ModelInteractionRequest(text="invalid \ud800 text")

    def test_rejects_unknown_fields(self):
        with pytest.raises(ValidationError):
            ModelInteractionRequest(text="hello", model="not-a-contract-field")  # type: ignore[call-arg]

    def test_is_immutable(self):
        request = ModelInteractionRequest(text="hello")

        with pytest.raises(ValidationError):
            request.text = "changed"  # type: ignore[misc]


class TestModelInteractionResponse:
    @pytest.mark.parametrize("completion", list(ModelCompletion))
    def test_accepts_each_explicit_completion_outcome(self, completion):
        response = ModelInteractionResponse(text="partial or complete", completion=completion)

        assert response.completion is completion

    def test_rejects_empty_output(self):
        with pytest.raises(ValidationError):
            ModelInteractionResponse(text="", completion=ModelCompletion.COMPLETED)

    def test_rejects_missing_completion(self):
        with pytest.raises(ValidationError):
            ModelInteractionResponse(text="answer")  # type: ignore[call-arg]

    def test_rejects_unknown_completion_value(self):
        with pytest.raises(ValidationError):
            ModelInteractionResponse(text="answer", completion="finished")  # type: ignore[arg-type]

    def test_rejects_non_string_output_in_strict_mode(self):
        with pytest.raises(ValidationError):
            ModelInteractionResponse(
                text=42,
                completion=ModelCompletion.COMPLETED,  # type: ignore[arg-type]
            )

    def test_rejects_unpaired_surrogate(self):
        with pytest.raises(ValidationError, match="UTF-8 encodable"):
            ModelInteractionResponse(
                text="invalid \ud800 output", completion=ModelCompletion.INCOMPLETE
            )

    def test_rejects_unknown_fields(self):
        with pytest.raises(ValidationError):
            ModelInteractionResponse(
                text="answer",
                completion=ModelCompletion.COMPLETED,
                raw_response={"provider": "opaque"},  # type: ignore[call-arg]
            )

    def test_completion_has_exactly_the_approved_values(self):
        assert {value.value for value in ModelCompletion} == {"completed", "incomplete"}

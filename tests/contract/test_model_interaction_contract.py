"""Stage 29/31 — local model invocation request/response contract."""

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
    def test_accepts_distinct_utf8_teacher_inputs(self):
        request = ModelInteractionRequest(
            teacher_instructions="Explain simply 🌱",
            student_message="I don't understand neurons",
            ci_context="Understands cells; terminology is difficult",
        )
        assert request.teacher_instructions == "Explain simply 🌱"
        assert request.student_message == "I don't understand neurons"
        assert request.ci_context == "Understands cells; terminology is difficult"

    def test_context_may_be_absent_or_empty(self):
        assert (
            ModelInteractionRequest(
                teacher_instructions="Explain simply", student_message="Question"
            ).ci_context
            is None
        )
        assert (
            ModelInteractionRequest(
                teacher_instructions="Explain simply", student_message="Question", ci_context=""
            ).ci_context
            == ""
        )

    @pytest.mark.parametrize(
        "field_name",
        ("teacher_instructions", "student_message"),
    )
    def test_rejects_empty_required_input(self, field_name):
        values = {"teacher_instructions": "Explain simply", "student_message": "Question"}
        values[field_name] = ""
        with pytest.raises(ValidationError):
            ModelInteractionRequest(**values)

    @pytest.mark.parametrize("field_name", ("teacher_instructions", "student_message"))
    def test_rejects_unpaired_surrogate_in_required_input(self, field_name):
        values = {"teacher_instructions": "Explain simply", "student_message": "Question"}
        values[field_name] = "invalid \ud800 text"
        with pytest.raises(ValidationError, match="UTF-8 encodable"):
            ModelInteractionRequest(**values)

    def test_rejects_unpaired_surrogate_in_optional_context(self):
        with pytest.raises(ValidationError, match="UTF-8 encodable"):
            ModelInteractionRequest(
                teacher_instructions="Explain simply",
                student_message="Question",
                ci_context="invalid \ud800 text",
            )

    def test_rejects_missing_required_inputs(self):
        with pytest.raises(ValidationError):
            ModelInteractionRequest()  # type: ignore[call-arg]

    def test_rejects_non_string_input_in_strict_mode(self):
        with pytest.raises(ValidationError):
            ModelInteractionRequest(
                teacher_instructions="Explain simply",
                student_message=123,  # type: ignore[arg-type]
            )

    def test_rejects_unknown_fields(self):
        with pytest.raises(ValidationError):
            ModelInteractionRequest(
                teacher_instructions="Explain simply",
                student_message="Question",
                model="not-a-contract-field",  # type: ignore[call-arg]
            )

    def test_is_immutable(self):
        request = ModelInteractionRequest(
            teacher_instructions="Explain simply", student_message="Question"
        )
        with pytest.raises(ValidationError):
            request.student_message = "changed"  # type: ignore[misc]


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
            ModelInteractionResponse(text=42, completion=ModelCompletion.COMPLETED)  # type: ignore[arg-type]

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

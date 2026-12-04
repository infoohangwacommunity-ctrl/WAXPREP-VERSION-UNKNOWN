"""Typed local request and response values for one model interaction.

These immutable contracts describe WaxPrep-owned one-shot text semantics. They
keep Teacher instructions, the student message, and CI-selected context distinct
without exposing an external API payload or provider identity.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import field_validator

from waxprep.contracts.models.base import ContractModel


class ModelCompletion(StrEnum):
    """Whether the returned text represents a completed interaction."""

    COMPLETED = "completed"
    INCOMPLETE = "incomplete"


def _require_utf8(value: str, *, field_name: str, nonempty: bool) -> str:
    """Reject forbidden empty values and text that cannot be represented as UTF-8."""
    if nonempty and not value:
        raise ValueError(f"{field_name} must not be empty")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError(f"{field_name} must be UTF-8 encodable") from error
    return value


def _require_nonempty_utf8(value: str) -> str:
    return _require_utf8(value, field_name="text", nonempty=True)


class ModelInteractionRequest(ContractModel):
    """One organized Teacher request with distinct instructions and student data."""

    teacher_instructions: str
    student_message: str
    ci_context: str | None = None

    @field_validator("teacher_instructions", "student_message")
    @classmethod
    def required_text_must_be_utf8(cls, value: str) -> str:
        return _require_utf8(value, field_name="text", nonempty=True)

    @field_validator("ci_context")
    @classmethod
    def optional_context_must_be_utf8(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _require_utf8(value, field_name="ci_context", nonempty=False)


class ModelInteractionResponse(ContractModel):
    """One non-empty text result with an explicit completion outcome."""

    text: str
    completion: ModelCompletion

    @field_validator("text")
    @classmethod
    def text_must_be_utf8(cls, value: str) -> str:
        return _require_nonempty_utf8(value)

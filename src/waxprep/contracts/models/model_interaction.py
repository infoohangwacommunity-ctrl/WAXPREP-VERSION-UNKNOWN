"""Typed local request and response values for one model interaction.

These immutable contracts describe only WaxPrep-owned one-shot text semantics.
They do not identify an external service, model, route, tool, modality, token
budget, or serialized schema boundary.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import field_validator

from waxprep.contracts.models.base import ContractModel


class ModelCompletion(StrEnum):
    """Whether the returned text represents a completed interaction."""

    COMPLETED = "completed"
    INCOMPLETE = "incomplete"


def _require_nonempty_utf8(value: str) -> str:
    """Reject empty text and strings that cannot be represented as UTF-8."""
    if not value:
        raise ValueError("text must not be empty")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as error:
        raise ValueError("text must be UTF-8 encodable") from error
    return value


class ModelInteractionRequest(ContractModel):
    """One opaque, non-empty text input to the model invocation port."""

    text: str

    @field_validator("text")
    @classmethod
    def text_must_be_utf8(cls, value: str) -> str:
        return _require_nonempty_utf8(value)


class ModelInteractionResponse(ContractModel):
    """One non-empty text result with an explicit completion outcome."""

    text: str
    completion: ModelCompletion

    @field_validator("text")
    @classmethod
    def text_must_be_utf8(cls, value: str) -> str:
        return _require_nonempty_utf8(value)

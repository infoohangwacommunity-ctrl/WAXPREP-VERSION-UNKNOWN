"""Generic non-streaming text-generation messages for non-Teacher workloads.

These immutable local contracts keep system instructions separate from source
content. They are provider-neutral and are not provider wire-format schemas.
"""

from __future__ import annotations

from pydantic import field_validator

from waxprep.contracts.models.base import ContractModel
from waxprep.contracts.models.model_interaction import ModelCompletion


class ModelTextGenerationRequest(ContractModel):
    """One bounded text-generation request with distinct instructions and input."""

    system_instructions: str
    input_text: str

    @field_validator("system_instructions", "input_text")
    @classmethod
    def values_must_be_nonempty_utf8(cls, value: str) -> str:
        if not value:
            raise ValueError("text must not be empty")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as error:
            raise ValueError("text must be UTF-8 encodable") from error
        return value


class ModelTextGenerationResponse(ContractModel):
    """One text result with explicit completion status."""

    text: str
    completion: ModelCompletion

    @field_validator("text")
    @classmethod
    def text_must_be_nonempty_utf8(cls, value: str) -> str:
        if not value:
            raise ValueError("text must not be empty")
        try:
            value.encode("utf-8")
        except UnicodeEncodeError as error:
            raise ValueError("text must be UTF-8 encodable") from error
        return value

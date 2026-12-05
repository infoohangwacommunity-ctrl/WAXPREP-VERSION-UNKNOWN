"""Typed, immutable communication data models."""

from waxprep.contracts.models.base import ContractModel, FrozenDict, FrozenJSON
from waxprep.contracts.models.model_interaction import (
    ModelCompletion,
    ModelInteractionRequest,
    ModelInteractionResponse,
)
from waxprep.contracts.models.result import (
    ErrorDetail,
    OperationDeferred,
    OperationFailure,
    OperationRejected,
    OperationResult,
    OperationStatus,
    OperationSuccess,
)
from waxprep.contracts.models.schedule import ScheduledInvocation
from waxprep.contracts.models.text_generation import (
    ModelTextGenerationRequest,
    ModelTextGenerationResponse,
)

__all__ = [
    "ContractModel",
    "FrozenDict",
    "FrozenJSON",
    "ErrorDetail",
    "OperationDeferred",
    "OperationFailure",
    "OperationRejected",
    "OperationResult",
    "OperationStatus",
    "OperationSuccess",
    "ScheduledInvocation",
    "ModelCompletion",
    "ModelInteractionRequest",
    "ModelInteractionResponse",
    "ModelTextGenerationRequest",
    "ModelTextGenerationResponse",
]

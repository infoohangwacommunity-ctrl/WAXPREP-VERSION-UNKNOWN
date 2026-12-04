"""Runtime conformance checks for the typed model invocation port."""

from __future__ import annotations

import asyncio

import pytest

import waxprep.registries.model as model_registry_module
from waxprep.contracts.models.model_interaction import (
    ModelCompletion,
    ModelInteractionRequest,
    ModelInteractionResponse,
)
from waxprep.errors.taxonomy import ProviderRejectedError
from waxprep.registries.model import ModelRegistry


class ValidAdapter:
    name = "valid"

    async def generate(self, request: ModelInteractionRequest) -> ModelInteractionResponse:
        return ModelInteractionResponse(
            text=request.student_message, completion=ModelCompletion.COMPLETED
        )


def test_registers_typed_async_single_request_port():
    registry = ModelRegistry()
    adapter = ValidAdapter()

    registry.register("valid", adapter)

    assert registry.get("valid") is adapter


def test_rejects_synchronous_generate_without_partial_registration():
    class SyncAdapter:
        name = "sync"

        def generate(self, request: ModelInteractionRequest) -> ModelInteractionResponse:
            return ModelInteractionResponse(
                text=request.student_message, completion=ModelCompletion.COMPLETED
            )

    registry = ModelRegistry()
    with pytest.raises(ValueError, match="must be async"):
        registry.register("sync", SyncAdapter())

    assert registry.list_all() == []


def test_rejects_wrong_generate_arity_without_partial_registration():
    class WrongArityAdapter:
        name = "wrong-arity"

        async def generate(
            self, request: ModelInteractionRequest, extra: str
        ) -> ModelInteractionResponse:
            return ModelInteractionResponse(
                text=request.student_message + extra, completion=ModelCompletion.COMPLETED
            )

    registry = ModelRegistry()
    with pytest.raises(ValueError, match="one required request argument"):
        registry.register("wrong-arity", WrongArityAdapter())

    assert registry.list_all() == []


def test_rejects_uninspectable_generate_signature_without_registration(monkeypatch):
    class UninspectableAdapter:
        name = "uninspectable"

        async def generate(self, request: ModelInteractionRequest) -> ModelInteractionResponse:
            return ModelInteractionResponse(
                text=request.student_message, completion=ModelCompletion.COMPLETED
            )

    def fail_signature(_method):
        raise ValueError("signature unavailable")

    monkeypatch.setattr(model_registry_module, "signature", fail_signature)
    registry = ModelRegistry()

    with pytest.raises(ValueError, match="signature must be inspectable"):
        registry.register("uninspectable", UninspectableAdapter())

    assert registry.list_all() == []


def test_rejects_keyword_only_request_argument():
    class KeywordOnlyAdapter:
        name = "keyword-only"

        async def generate(self, *, request: ModelInteractionRequest) -> ModelInteractionResponse:
            return ModelInteractionResponse(
                text=request.student_message, completion=ModelCompletion.COMPLETED
            )

    with pytest.raises(ValueError, match="one required request argument"):
        ModelRegistry().register("keyword-only", KeywordOnlyAdapter())


def test_rejects_generate_with_optional_request_argument():
    class OptionalArgumentAdapter:
        name = "optional"

        async def generate(
            self, request: ModelInteractionRequest | None = None
        ) -> ModelInteractionResponse:
            return ModelInteractionResponse(text="result", completion=ModelCompletion.COMPLETED)

    with pytest.raises(ValueError, match="one required request argument"):
        ModelRegistry().register("optional", OptionalArgumentAdapter())


def test_registered_adapter_cancellation_propagates_unchanged():
    class CancelledAdapter:
        name = "cancelled"

        async def generate(self, request: ModelInteractionRequest) -> ModelInteractionResponse:
            del request
            raise asyncio.CancelledError

    registry = ModelRegistry()
    registry.register("cancelled", CancelledAdapter())
    adapter = registry.get("cancelled")

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(
            adapter.generate(
                ModelInteractionRequest(
                    teacher_instructions="Explain simply.", student_message="cancel me"
                )
            )
        )


def test_registration_does_not_wrap_adapter_errors():
    failure = ProviderRejectedError()

    class FailingAdapter:
        name = "failing"

        async def generate(self, request: ModelInteractionRequest) -> ModelInteractionResponse:
            del request
            raise failure

    registry = ModelRegistry()
    registry.register("failing", FailingAdapter())

    with pytest.raises(ProviderRejectedError) as captured:
        asyncio.run(
            registry.get("failing").generate(
                ModelInteractionRequest(
                    teacher_instructions="Explain simply.", student_message="hello"
                )
            )
        )

    assert captured.value is failure

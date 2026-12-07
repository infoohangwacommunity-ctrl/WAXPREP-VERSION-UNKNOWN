"""
Model registry
Registry for model adapters. NO import-time side effects.

Fake adapter implementation: ``waxprep.adapters.fake_model``. Registration
is explicit; importing this module has no side effects.
"""

from inspect import Parameter, signature
from typing import Protocol, runtime_checkable

from waxprep.contracts.models.model_interaction import (
    ModelInteractionRequest,
    ModelInteractionResponse,
)
from waxprep.registries._async_handler import is_async_handler
from waxprep.registries.base import BaseRegistry


@runtime_checkable
class LifecycleManagedModelAdapter(Protocol):
    """Optional resource lifecycle for model adapters that own transport clients."""

    async def start(self) -> None:
        """Acquire application-scoped resources without contacting the model service."""
        ...

    async def stop(self) -> None:
        """Release application-scoped resources."""
        ...


@runtime_checkable
class ModelAdapter(Protocol):
    """Provider-neutral application port for one-shot text interactions."""

    name: str

    async def generate(self, request: ModelInteractionRequest) -> ModelInteractionResponse:
        """Generate one response for a validated request."""
        ...


class ModelRegistry(BaseRegistry):
    """Registry for typed model invocation implementations."""

    def register(self, name: str, item: object) -> None:
        """Register an adapter with an async one-request invocation method."""
        if not hasattr(item, "name"):
            raise ValueError("Model adapter must have a 'name' attribute")
        if not hasattr(item, "generate") or not callable(item.generate):
            raise ValueError("Model adapter must have a callable 'generate' method")

        generate = item.generate
        if not is_async_handler(generate):
            raise ValueError("Model adapter 'generate' method must be async")
        try:
            parameters = tuple(signature(generate).parameters.values())
        except (TypeError, ValueError) as error:
            raise ValueError("Model adapter 'generate' signature must be inspectable") from error
        if (
            len(parameters) != 1
            or parameters[0].kind
            not in (Parameter.POSITIONAL_ONLY, Parameter.POSITIONAL_OR_KEYWORD)
            or parameters[0].default is not Parameter.empty
        ):
            raise ValueError("Model adapter 'generate' must accept one required request argument")

        self._validate_not_duplicate(name)
        self._items[name] = item

    def register_defaults(self) -> None:
        """Legacy convenience for the fake adapter.

        Production composition selects adapters in
        ``waxprep.composition`` and registers them explicitly. This method is
        retained for the foundation tests and older embedding code; new code
        should not use it as an implementation-selection mechanism.
        """
        from waxprep.adapters.fake_model import FakeModelAdapter

        self.register("fake", FakeModelAdapter())


def get_model_registry() -> ModelRegistry:
    """Get a fresh model registry. Call register_defaults() to populate."""
    return ModelRegistry()

"""Async callable registry conformance without invoking handlers at registration."""

import asyncio
from functools import partial, wraps
from inspect import markcoroutinefunction
from types import SimpleNamespace

import pytest

from waxprep.contracts.models.model_interaction import (
    ModelCompletion,
    ModelInteractionRequest,
    ModelInteractionResponse,
)
from waxprep.registries.channel import ChannelRegistry
from waxprep.registries.model import ModelRegistry
from waxprep.registries.tool import ToolRegistry


class ToolHandler:
    def __init__(self, calls):
        self.calls = calls

    async def __call__(self, **kwargs):
        self.calls.append(kwargs)
        return kwargs


class MessageHandler:
    def __init__(self, calls):
        self.calls = calls

    async def __call__(self, request):
        self.calls.append(request)
        return request


class ModelHandler:
    def __init__(self, calls):
        self.calls = calls

    async def __call__(self, request):
        self.calls.append(request)
        return ModelInteractionResponse(
            text=request.student_message, completion=ModelCompletion.COMPLETED
        )


MODEL_REQUEST = ModelInteractionRequest(teacher_instructions="Explain", student_message="hello")
MODEL_RESPONSE = ModelInteractionResponse(text="hello", completion=ModelCompletion.COMPLETED)


@pytest.mark.parametrize(
    ("registry_type", "method", "handler_type", "args", "kwargs", "expected"),
    [
        (ToolRegistry, "execute", ToolHandler, (), {"value": 42}, {"value": 42}),
        (
            ChannelRegistry,
            "handle_message",
            MessageHandler,
            ({"message": "hi"},),
            {},
            {"message": "hi"},
        ),
        (ModelRegistry, "generate", ModelHandler, (MODEL_REQUEST,), {}, MODEL_RESPONSE),
    ],
)
@pytest.mark.parametrize("wrap", [lambda h: h, partial])
def test_async_callable_registered_and_invoked(
    registry_type, method, handler_type, args, kwargs, expected, wrap
):
    calls = []
    handler = wrap(handler_type(calls))
    adapter = SimpleNamespace(name="test", **{method: handler})
    registry = registry_type()
    registry.register("test", adapter)
    assert calls == []
    assert asyncio.run(getattr(registry.get("test"), method)(*args, **kwargs)) == expected
    assert calls == [kwargs if method == "execute" else args[0]]


@pytest.mark.parametrize(
    ("registry_type", "method"),
    [(ToolRegistry, "execute"), (ChannelRegistry, "handle_message"), (ModelRegistry, "generate")],
)
def test_rejects_sync_callable_returning_awaitable_without_execution(registry_type, method):
    calls = []

    class SyncHandler:
        def __call__(self, request=None, **kwargs):
            calls.append((request, kwargs))
            return asyncio.sleep(0)

    registry = registry_type()
    with pytest.raises(ValueError, match="must be async"):
        registry.register("test", SimpleNamespace(name="test", **{method: SyncHandler()}))
    assert calls == []
    assert registry.list_all() == []


def test_decorated_and_explicitly_marked_handlers():
    calls = []

    async def original(request):
        await asyncio.sleep(0)
        calls.append(request)
        return request

    @wraps(original)
    async def decorated(request):
        return await original(request)

    @markcoroutinefunction
    def marked(request):
        return original(request)

    for handler in (decorated, marked):
        registry = ModelRegistry()
        registry.register("test", SimpleNamespace(name="test", generate=handler))
        assert asyncio.run(registry.get("test").generate("input")) == "input"
    assert calls == ["input", "input"]


def test_sync_wrapper_with_async_wrapped_metadata_is_not_trusted():
    async def original(request):
        await asyncio.sleep(0)
        return request

    @wraps(original)
    def wrapper(request):
        return original(request)

    with pytest.raises(ValueError, match="must be async"):
        ModelRegistry().register("test", SimpleNamespace(name="test", generate=wrapper))


def test_class_is_not_mistaken_for_an_async_callable_instance():
    with pytest.raises(ValueError, match="must be async"):
        ModelRegistry().register("test", SimpleNamespace(name="test", generate=MessageHandler))


def test_partial_subclass_override_is_not_mistaken_for_its_async_target():
    async def original(request):
        await asyncio.sleep(0)
        return request

    class SyncPartial(partial):
        def __call__(self, request):
            return "synchronous"

    with pytest.raises(ValueError, match="must be async"):
        ModelRegistry().register(
            "test", SimpleNamespace(name="test", generate=SyncPartial(original))
        )


def test_model_callable_still_requires_exactly_one_required_positional_argument():
    class WrongHandler:
        async def __call__(self, request, extra):
            return request, extra

    class KeywordOnlyHandler:
        async def __call__(self, *, request):
            return request

    class OptionalHandler:
        async def __call__(self, request=None):
            return request

    for handler in (WrongHandler(), KeywordOnlyHandler(), OptionalHandler()):
        registry = ModelRegistry()
        with pytest.raises(ValueError, match="one required request argument"):
            registry.register("test", SimpleNamespace(name="test", generate=handler))
        assert registry.list_all() == []


def test_partial_subclass_with_async_call_operator_is_accepted():
    async def original(request):
        await asyncio.sleep(0)
        return request

    class AsyncPartial(partial):
        async def __call__(self, request):
            return await self.func(request)

    registry = ModelRegistry()
    registry.register("test", SimpleNamespace(name="test", generate=AsyncPartial(original)))
    assert asyncio.run(registry.get("test").generate("input")) == "input"


def test_instance_attribute_cannot_spoof_the_call_operator():
    class SyncHandler:
        def __call__(self, request):
            return request

    async def pretend(request):
        await asyncio.sleep(0)
        return request

    handler = SyncHandler()
    handler.__call__ = pretend
    with pytest.raises(ValueError, match="must be async"):
        ModelRegistry().register("test", SimpleNamespace(name="test", generate=handler))

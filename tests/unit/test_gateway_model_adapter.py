"""Hermetic protocol and failure-mapping tests for the model gateway adapter."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest
from pydantic import SecretStr

from waxprep.adapters.gateway_model import GatewayModelAdapter
from waxprep.contracts.models.model_interaction import (
    ModelCompletion,
    ModelInteractionRequest,
)
from waxprep.contracts.models.text_generation import ModelTextGenerationRequest
from waxprep.errors.taxonomy import (
    AuthenticationError,
    AuthorizationError,
    ConfigurationError,
    DependencyTimeoutError,
    DependencyUnavailableError,
    ProviderRejectedError,
    RateLimitedError,
)


def make_adapter(handler, **overrides):
    transport = httpx.MockTransport(handler)
    values = {
        "base_url": "https://gateway.example.test",
        "model": "teacher-route",
        "api_key": SecretStr("gateway-secret"),
        "transport": transport,
    }
    values.update(overrides)
    return GatewayModelAdapter(**values)


def request():
    return ModelInteractionRequest(
        teacher_instructions="Explain simply and adapt to the student's understanding.",
        student_message="I don't understand the difference between a neuron and a nerve.",
        ci_context="The student understands cells but struggles with biological terminology.",
    )


def completion(text="A neuron is one cell; a nerve is a bundle of axons.", finish_reason="stop"):
    return {"choices": [{"message": {"content": text}, "finish_reason": finish_reason}]}


def test_rejects_invalid_gateway_base_urls():
    for value in (
        "",
        "not a URL",
        "ftp://gateway.example.test",
        "https:///missing-host",
        "https://user:pass@gateway.example.test",
        "https://gateway.example.test/path",
        "https://gateway.example.test?secret=value",
        "https://gateway.example.test/#fragment",
        "https://gateway.example.test:bad",
        "https://gateway.example.test\n.evil.test",
        "http://gateway.example.test",
    ):
        with pytest.raises(ConfigurationError):
            GatewayModelAdapter(
                base_url=value,
                model="route",
                api_key=SecretStr("secret"),
            )


@pytest.mark.parametrize(
    ("url", "expected"),
    (
        ("http://127.0.0.1:4000/", "http://127.0.0.1:4000"),
        ("http://[::1]:4000", "http://[::1]:4000"),
    ),
)
def test_allows_loopback_http_for_local_gateway(url, expected):
    adapter = GatewayModelAdapter(
        base_url=url,
        model="local-route",
        api_key=SecretStr("secret"),
    )
    assert adapter._base_url == expected


def test_rejects_invalid_route_api_key_and_timeout():
    common = {"base_url": "https://gateway.example.test"}
    for model in ("", "  ", "route\nother"):
        with pytest.raises(ConfigurationError):
            GatewayModelAdapter(**common, model=model, api_key=SecretStr("secret"))
    for key in (SecretStr(""), "plain-secret"):
        with pytest.raises(ConfigurationError):
            GatewayModelAdapter(**common, model="route", api_key=key)  # type: ignore[arg-type]
    for timeout in (0, -1, 301, float("inf"), float("nan")):
        with pytest.raises(ConfigurationError):
            GatewayModelAdapter(
                **common,
                model="route",
                api_key=SecretStr("secret"),
                timeout_seconds=timeout,
            )


def test_generate_requires_lifecycle_start():
    adapter = make_adapter(lambda _: httpx.Response(200, json=completion()))
    with pytest.raises(ConfigurationError, match="not started"):
        asyncio.run(adapter.generate(request()))


def test_request_keeps_teacher_fields_distinct_and_maps_completed_response():
    received = {}

    def handler(http_request: httpx.Request) -> httpx.Response:
        received["method"] = http_request.method
        received["url"] = str(http_request.url)
        received["headers"] = dict(http_request.headers)
        received["body"] = json.loads(http_request.content)
        return httpx.Response(200, json=completion())

    adapter = make_adapter(handler)

    async def run():
        await adapter.start()
        try:
            return await adapter.generate(request())
        finally:
            await adapter.stop()

    response = asyncio.run(run())
    assert response.completion is ModelCompletion.COMPLETED
    assert response.text == "A neuron is one cell; a nerve is a bundle of axons."
    assert received["method"] == "POST"
    assert received["url"] == "https://gateway.example.test/v1/chat/completions"
    assert received["headers"]["authorization"] == "Bearer gateway-secret"
    assert received["body"]["model"] == "teacher-route"
    assert received["body"]["stream"] is False
    messages = received["body"]["messages"]
    assert messages[0] == {
        "role": "system",
        "content": "Explain simply and adapt to the student's understanding.",
    }
    assert messages[1]["role"] == "user"
    assert json.loads(messages[1]["content"]) == {
        "student_message": "I don't understand the difference between a neuron and a nerve.",
        "ci_context": "The student understands cells but struggles with biological terminology.",
    }
    assert adapter._client is None


def test_generic_text_generation_keeps_task_instructions_and_source_separate():
    captured = {}

    def handler(http_request):
        captured.update(json.loads(http_request.content))
        return httpx.Response(200, json=completion('{"assertions": []}'))

    adapter = make_adapter(handler)
    request = ModelTextGenerationRequest(
        system_instructions="Extract only sourced relationship candidates.",
        input_text='{"source_text":"The source says hello."}',
    )

    async def run():
        await adapter.start()
        try:
            return await adapter.generate_text(request)
        finally:
            await adapter.stop()

    result = asyncio.run(run())
    assert result.text == '{"assertions": []}'
    assert result.completion is ModelCompletion.COMPLETED
    assert captured["stream"] is False
    assert captured["messages"][0] == {
        "role": "system",
        "content": "Extract only sourced relationship candidates.",
    }
    assert json.loads(captured["messages"][1]["content"]) == {
        "input_text": '{"source_text":"The source says hello."}'
    }


def test_missing_context_is_serialized_as_a_separate_null_field():
    captured = {}

    def handler(http_request):
        captured.update(json.loads(http_request.content))
        return httpx.Response(200, json=completion())

    adapter = make_adapter(handler)
    req = ModelInteractionRequest(
        teacher_instructions="Explain simply", student_message="What is a neuron?"
    )

    async def run():
        await adapter.start()
        try:
            return await adapter.generate(req)
        finally:
            await adapter.stop()

    asyncio.run(run())
    assert json.loads(captured["messages"][1]["content"]) == {
        "student_message": "What is a neuron?",
        "ci_context": None,
    }


def test_maps_length_finish_reason_to_incomplete():
    adapter = make_adapter(lambda _: httpx.Response(200, json=completion("partial", "length")))

    async def run():
        await adapter.start()
        try:
            return await adapter.generate(request())
        finally:
            await adapter.stop()

    response = asyncio.run(run())
    assert response.text == "partial"
    assert response.completion is ModelCompletion.INCOMPLETE


@pytest.mark.parametrize(
    ("status", "error_type"),
    [
        (400, ProviderRejectedError),
        (401, AuthenticationError),
        (403, AuthorizationError),
        (408, DependencyTimeoutError),
        (429, RateLimitedError),
        (500, DependencyUnavailableError),
        (504, DependencyTimeoutError),
        (302, ProviderRejectedError),
    ],
)
def test_maps_gateway_http_status_without_retries(status, error_type):
    calls = 0

    def handler(_):
        nonlocal calls
        calls += 1
        return httpx.Response(status, headers={"location": "https://other.example.test"})

    adapter = make_adapter(handler)

    async def run():
        await adapter.start()
        try:
            with pytest.raises(error_type) as captured:
                await adapter.generate(request())
            assert "gateway-secret" not in str(captured.value)
        finally:
            await adapter.stop()

    asyncio.run(run())
    assert calls == 1


@pytest.mark.parametrize(
    "body",
    [
        b"not-json",
        b"[]",
        b"{}",
        b'{"choices": []}',
        b'{"choices": [null]}',
        b'{"choices": [{"message": null}]}',
        b'{"choices": [{"message": {"content": null}, "finish_reason": "stop"}]}',
        b'{"choices": [{"message": {"content": 4}, "finish_reason": "stop"}]}',
        b'{"choices": [{"message": {"content": ""}, "finish_reason": "stop"}]}',
        b'{"choices": [{"message": {"content": "text"}, "finish_reason": "tool_calls"}]}',
        b'{"choices": [{"message": {"content": "text"}, "finish_reason": "content_filter"}]}',
        b'{"choices": [{"message": {"content": "\\ud800"}, "finish_reason": "stop"}]}',
    ],
)
def test_rejects_unrepresentable_gateway_responses(body):
    adapter = make_adapter(lambda _: httpx.Response(200, content=body))

    async def run():
        await adapter.start()
        try:
            with pytest.raises(ProviderRejectedError):
                await adapter.generate(request())
        finally:
            await adapter.stop()

    asyncio.run(run())


def test_maps_transport_timeouts_and_network_errors_without_exposing_details():
    for transport_error, expected in (
        (httpx.ReadTimeout("sensitive timeout detail"), DependencyTimeoutError),
        (httpx.ConnectError("sensitive connection detail"), DependencyUnavailableError),
    ):
        adapter = make_adapter(lambda _: (_ for _ in ()).throw(transport_error))

        async def run():
            await adapter.start()
            try:
                with pytest.raises(expected) as captured:
                    await adapter.generate(request())
                assert "sensitive" not in str(captured.value)
            finally:
                await adapter.stop()

        asyncio.run(run())


def test_cancellation_is_not_translated_or_retried():
    calls = 0

    def handler(_):
        nonlocal calls
        calls += 1
        raise asyncio.CancelledError

    adapter = make_adapter(handler)

    async def run():
        await adapter.start()
        try:
            with pytest.raises(asyncio.CancelledError):
                await adapter.generate(request())
        finally:
            await adapter.stop()

    asyncio.run(run())
    assert calls == 1


def test_lifecycle_is_idempotent_and_does_not_call_gateway_on_start_or_stop():
    calls = 0
    adapter = make_adapter(lambda _: httpx.Response(200, json=completion()))

    async def run():
        await adapter.start()
        first_client = adapter._client
        await adapter.start()
        assert adapter._client is first_client
        await adapter.stop()
        assert adapter._client is None
        await adapter.stop()

    asyncio.run(run())
    assert calls == 0

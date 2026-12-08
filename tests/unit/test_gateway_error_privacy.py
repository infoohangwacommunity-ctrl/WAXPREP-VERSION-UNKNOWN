"""Provider exception text and payloads must not propagate through safe errors."""

import traceback

import httpx
import pytest
from pydantic import SecretStr

from waxprep.adapters.gateway_embedding import GatewayEmbeddingAdapter
from waxprep.adapters.gateway_model import GatewayModelAdapter
from waxprep.contracts.models.model_interaction import ModelInteractionRequest
from waxprep.embeddings import EmbeddingProfile, EmbeddingPurpose
from waxprep.errors.taxonomy import (
    DependencyTimeoutError,
    DependencyUnavailableError,
    ProviderRejectedError,
)

SENTINEL = "private_provider_payload_SENTINEL"


def assert_safe(error, *, require_no_context=True):
    assert SENTINEL not in "".join(traceback.format_exception(error))
    assert error.__cause__ is None
    if require_no_context:
        assert error.__context__ is None


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["model", "embedding"])
@pytest.mark.parametrize("failure", [httpx.ReadError, httpx.ReadTimeout])
async def test_transport_exception_chain_is_not_exposed(kind, failure):
    def handler(request):
        raise failure(SENTINEL, request=request)

    kwargs = dict(
        base_url="https://gateway.example",
        api_key=SecretStr("key"),
        transport=httpx.MockTransport(handler),
    )
    if kind == "model":
        adapter = GatewayModelAdapter(model="model", **kwargs)
    else:
        profile = EmbeddingProfile(
            profile_id="p",
            provider="openai_compatible",
            model="model",
            model_version="v1",
            dimensions=2,
        )
        adapter = GatewayEmbeddingAdapter(model="model", profile=profile, **kwargs)
    await adapter.start()
    try:
        with pytest.raises(
            DependencyTimeoutError if failure is httpx.ReadTimeout else DependencyUnavailableError
        ) as exc:
            if kind == "model":
                await adapter.generate(
                    ModelInteractionRequest(teacher_instructions="i", student_message="x")
                )
            else:
                await adapter.embed(("x",), purpose=EmbeddingPurpose.QUERY)
        assert_safe(exc.value)
    finally:
        await adapter.stop()


def test_invalid_model_text_is_not_in_the_formatted_traceback_or_context():
    with pytest.raises(ProviderRejectedError) as exc:
        GatewayModelAdapter._translate_response({
            "choices": [{"message": {"content": SENTINEL + "\ud800"}, "finish_reason": "stop"}]
        })
    assert_safe(exc.value)


def test_malformed_json_payload_is_not_in_formatted_public_error():
    profile = EmbeddingProfile(
        profile_id="p",
        provider="openai_compatible",
        model="model",
        model_version="v1",
        dimensions=2,
    )
    with pytest.raises(ProviderRejectedError) as exc:
        GatewayEmbeddingAdapter.decode_json(SENTINEL.encode(), 1, profile)
    assert_safe(exc.value, require_no_context=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["model", "embedding"])
async def test_malformed_http_json_is_not_in_formatted_public_error(kind):
    transport = httpx.MockTransport(lambda _: httpx.Response(200, content=SENTINEL.encode()))
    kwargs = dict(base_url="https://gateway.example", api_key=SecretStr("key"), transport=transport)
    if kind == "model":
        instance = GatewayModelAdapter(model="model", **kwargs)
    else:
        profile = EmbeddingProfile(
            profile_id="p",
            provider="openai_compatible",
            model="model",
            model_version="v1",
            dimensions=2,
        )
        instance = GatewayEmbeddingAdapter(model="model", profile=profile, **kwargs)
    await instance.start()
    try:
        with pytest.raises(ProviderRejectedError) as exc:
            if kind == "model":
                await instance.generate(
                    ModelInteractionRequest(teacher_instructions="i", student_message="x")
                )
            else:
                await instance.embed(("x",), purpose=EmbeddingPurpose.QUERY)
        assert_safe(exc.value, require_no_context=(kind == "model"))
    finally:
        await instance.stop()


def test_invalid_embedding_vector_is_not_in_formatted_public_error():
    profile = EmbeddingProfile(
        profile_id="p",
        provider="openai_compatible",
        model="model",
        model_version="v1",
        dimensions=2,
    )
    with pytest.raises(ProviderRejectedError) as exc:
        GatewayEmbeddingAdapter._decode(
            {"data": [{"index": 0, "embedding": [SENTINEL, 0]}]}, 1, profile
        )
    assert_safe(exc.value, require_no_context=False)


def test_translated_error_suppresses_ambient_caller_exception_in_traceback():
    try:
        raise RuntimeError(SENTINEL)
    except RuntimeError:
        with pytest.raises(ProviderRejectedError) as exc:
            GatewayModelAdapter._translate_response({
                "choices": [{"message": {"content": "\ud800"}, "finish_reason": "stop"}]
            })
    assert SENTINEL not in "".join(traceback.format_exception(exc.value))


def _profile():
    return EmbeddingProfile(
        profile_id="p",
        provider="openai_compatible",
        model="model",
        model_version="v1",
        dimensions=2,
    )


@pytest.mark.parametrize("kind", ["model", "embedding"])
def test_invalid_url_does_not_attach_port_value_error(kind):
    from waxprep.errors.taxonomy import ConfigurationError

    cls = GatewayModelAdapter if kind == "model" else GatewayEmbeddingAdapter
    kwargs = {"profile": _profile()} if kind == "embedding" else {}
    with pytest.raises(ConfigurationError) as exc:
        cls(
            base_url=f"https://example.test:{SENTINEL}",
            model="model",
            api_key=SecretStr("key"),
            **kwargs,
        )
    assert_safe(exc.value)


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["generate", "generate_text", "embed"])
@pytest.mark.parametrize("mode", ["transport", "status", "json"])
async def test_all_entrypoints_logging_status_and_ambient_context(entry, mode):
    import logging

    from waxprep.contracts.models.text_generation import ModelTextGenerationRequest
    from waxprep.observability.logging import _RedactingLogRecordFilter

    def handler(request):
        if mode == "transport":
            raise httpx.ReadError(SENTINEL, request=request)
        return httpx.Response(403 if mode == "status" else 200, content=SENTINEL.encode())

    kwargs = dict(
        base_url="https://gateway.example",
        model="model",
        api_key=SecretStr("key"),
        transport=httpx.MockTransport(handler),
    )
    instance = (
        GatewayEmbeddingAdapter(profile=_profile(), **kwargs)
        if entry == "embed"
        else GatewayModelAdapter(**kwargs)
    )
    await instance.start()
    try:
        try:
            raise RuntimeError(SENTINEL)
        except RuntimeError:
            try:
                if entry == "embed":
                    await instance.embed(("x",), purpose=EmbeddingPurpose.QUERY)
                elif entry == "generate_text":
                    await instance.generate_text(
                        ModelTextGenerationRequest(system_instructions="i", input_text="x")
                    )
                else:
                    await instance.generate(
                        ModelInteractionRequest(teacher_instructions="i", student_message="x")
                    )
            except Exception as exc:
                from waxprep.errors.taxonomy import WaxPrepError

                assert isinstance(exc, WaxPrepError)
                expected = {"transport": "WAX-2001", "status": "WAX-1004", "json": "WAX-2004"}
                assert exc.to_fields()["error.code"] == expected[mode]
                assert exc.is_retryable is (mode == "transport")
                assert SENTINEL not in str(exc)
                if mode != "status":
                    assert SENTINEL not in "".join(traceback.format_exception(exc))
                if mode == "status":
                    assert exc.context == {"status_code": 403}
                record = logging.LogRecord(
                    "test",
                    logging.ERROR,
                    __file__,
                    1,
                    "gateway failure",
                    (),
                    (type(exc), exc, exc.__traceback__),
                )
                assert _RedactingLogRecordFilter().filter(record)
                if mode != "status":
                    assert SENTINEL not in record.getMessage()
            else:
                pytest.fail("expected typed gateway error")
    finally:
        await instance.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("entry", ["generate", "generate_text", "embed"])
async def test_cancellation_is_not_translated(entry):
    import asyncio

    from waxprep.contracts.models.text_generation import ModelTextGenerationRequest

    def handler(request):
        raise asyncio.CancelledError()

    kwargs = dict(
        base_url="https://gateway.example",
        model="model",
        api_key=SecretStr("key"),
        transport=httpx.MockTransport(handler),
    )
    instance = (
        GatewayEmbeddingAdapter(profile=_profile(), **kwargs)
        if entry == "embed"
        else GatewayModelAdapter(**kwargs)
    )
    await instance.start()
    try:
        with pytest.raises(asyncio.CancelledError):
            if entry == "embed":
                await instance.embed(("x",), purpose=EmbeddingPurpose.QUERY)
            elif entry == "generate_text":
                await instance.generate_text(
                    ModelTextGenerationRequest(system_instructions="i", input_text="x")
                )
            else:
                await instance.generate(
                    ModelInteractionRequest(teacher_instructions="i", student_message="x")
                )
    finally:
        await instance.stop()


def test_status_error_preserves_bounded_ambient_cause():
    from waxprep.errors.taxonomy import AuthorizationError, ConfigurationError

    prior = ConfigurationError("Reviewed bounded configuration error")
    try:
        raise prior
    except ConfigurationError:
        with pytest.raises(AuthorizationError) as caught:
            GatewayModelAdapter._raise_for_status(httpx.Response(403))
    assert caught.value.__context__ is prior
    assert "Reviewed bounded configuration error" in "".join(
        traceback.format_exception(caught.value)
    )

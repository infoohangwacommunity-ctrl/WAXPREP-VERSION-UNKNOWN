from __future__ import annotations

import json

import httpx
import pytest
from pydantic import SecretStr

from waxprep.adapters.gateway_embedding import GatewayEmbeddingAdapter
from waxprep.embeddings import (
    EmbeddingContractError,
    EmbeddingProfile,
    EmbeddingPurpose,
    EmbeddingVector,
)
from waxprep.errors.taxonomy import (
    AuthenticationError,
    AuthorizationError,
    ConfigurationError,
    DependencyTimeoutError,
    DependencyUnavailableError,
    ProviderRejectedError,
    RateLimitedError,
)


def profile(**kwargs: object) -> EmbeddingProfile:
    values = {
        "profile_id": "test-v1",
        "provider": "openai_compatible",
        "model": "embed-model",
        "model_version": "revision-1",
        "dimensions": 2,
    }
    values.update(kwargs)
    return EmbeddingProfile(**values)


def response(*vectors: list[float]) -> dict[str, object]:
    return {"data": [{"index": index, "embedding": vector} for index, vector in enumerate(vectors)]}


def adapter(transport: httpx.AsyncBaseTransport | None = None, **kwargs: object):
    return GatewayEmbeddingAdapter(
        base_url="https://embed.example.test",
        model="embed-model",
        api_key=SecretStr("protected-secret"),
        profile=profile(),
        transport=transport,
        **kwargs,
    )


def test_decode_orders_indexes_and_rejects_incompatible_response_shapes() -> None:
    correct = {
        "data": [
            {"index": 1, "embedding": [0.0, 1.0]},
            {"index": 0, "embedding": [1.0, 0.0]},
        ]
    }
    decoded = GatewayEmbeddingAdapter._decode(correct, 2, profile())
    assert (
        GatewayEmbeddingAdapter.decode_json(json.dumps(correct).encode(), 2, profile()) == decoded
    )
    assert decoded == (EmbeddingVector((1.0, 0.0)), EmbeddingVector((0.0, 1.0)))
    for document, count in (
        ([], 1),
        ({"data": []}, 1),
        ({"data": [None]}, 1),
        ({"data": [{"index": True, "embedding": [1.0, 0.0]}]}, 1),
        ({"data": [{"index": 2, "embedding": [1.0, 0.0]}]}, 1),
        ({"data": [{"index": 0, "embedding": [1.0]}]}, 1),
        (
            {
                "data": [
                    {"index": 0, "embedding": [1.0, 0.0]},
                    {"index": 0, "embedding": [0.0, 1.0]},
                ]
            },
            2,
        ),
        ({"data": [{"index": 0, "embedding": [0.0, 0.0]}]}, 1),
    ):
        with pytest.raises(ProviderRejectedError):
            GatewayEmbeddingAdapter._decode(document, count, profile())
    with pytest.raises(ProviderRejectedError):
        GatewayEmbeddingAdapter.decode_json(b"not-json", 1, profile())
    with pytest.raises(ProviderRejectedError):
        GatewayEmbeddingAdapter.decode_json(b"\xff", 1, profile())


def test_constructor_validates_gateway_profile_secret_and_timeout() -> None:
    with pytest.raises(ConfigurationError):
        GatewayEmbeddingAdapter(
            base_url="https://embed.example.test",
            model="another-model",
            api_key=SecretStr("key"),
            profile=profile(),
        )
    with pytest.raises(ConfigurationError):
        GatewayEmbeddingAdapter(
            base_url="https://embed.example.test",
            model="embed-model",
            api_key=SecretStr(" "),
            profile=profile(),
        )
    with pytest.raises(ConfigurationError):
        GatewayEmbeddingAdapter(
            base_url="https://embed.example.test",
            model="embed-model",
            api_key=SecretStr("key"),
            profile=profile(),
            timeout_seconds=0,
        )
    for url in (
        "http://embed.example.test",
        "https://user:pass@embed.example.test",
        "https://host/path",
        "https://host:bad",
        "https://host\nmalformed",
    ):
        with pytest.raises(ConfigurationError):
            GatewayEmbeddingAdapter(
                base_url=url,
                model="embed-model",
                api_key=SecretStr("key"),
                profile=profile(),
            )
    for model in ("", "model\nother"):
        with pytest.raises(ConfigurationError):
            GatewayEmbeddingAdapter(
                base_url="https://embed.example.test",
                model=model,
                api_key=SecretStr("key"),
                profile=profile(),
            )


@pytest.mark.asyncio
async def test_embed_posts_provider_neutral_contract_with_role_and_optional_dimensions() -> None:
    captured: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        values = (
            ([1.0, 0.0], [0.0, 1.0])
            if len(json.loads(request.content)["input"]) == 2
            else ([1.0, 0.0],)
        )
        return httpx.Response(200, json=response(*values))

    instance = GatewayEmbeddingAdapter(
        base_url="https://embed.example.test",
        model="embed-model",
        api_key=SecretStr("protected-secret"),
        profile=profile(
            query_prefix="query: ",
            passage_prefix="passage: ",
            output_dimensions_parameter=True,
        ),
        transport=httpx.MockTransport(handle),
    )
    await instance.start()
    await instance.start()
    query = await instance.embed(("question", "second"), purpose=EmbeddingPurpose.QUERY)
    assert query[0].values == (1.0, 0.0)
    assert captured[0].url.path == "/v1/embeddings"
    assert captured[0].headers["Authorization"] == "Bearer protected-secret"
    body = json.loads(captured[0].content)
    assert body == {
        "model": "embed-model",
        "input": ["query: question", "query: second"],
        "encoding_format": "float",
        "dimensions": 2,
    }
    passages = await instance.embed(("record",), purpose=EmbeddingPurpose.PASSAGE)
    assert passages[0].values == (1.0, 0.0)
    assert json.loads(captured[1].content)["input"] == ["passage: record"]
    await instance.stop()
    await instance.stop()


@pytest.mark.asyncio
async def test_embed_rejects_invalid_inputs_and_unstarted_client() -> None:
    instance = adapter()
    with pytest.raises(ConfigurationError):
        await instance.embed(("question",), purpose=EmbeddingPurpose.QUERY)
    await instance.start()
    invalid = (
        ((), EmbeddingPurpose.QUERY),
        (("",), EmbeddingPurpose.QUERY),
        (("x" * 9000,), EmbeddingPurpose.PASSAGE),
        (("question",), "query"),
        (["question"], EmbeddingPurpose.QUERY),
    )
    for texts, purpose in invalid:
        with pytest.raises((EmbeddingContractError, TypeError)):
            await instance.embed(texts, purpose=purpose)
    await instance.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "error_type"),
    (
        (400, ProviderRejectedError),
        (401, AuthenticationError),
        (403, AuthorizationError),
        (408, DependencyTimeoutError),
        (429, RateLimitedError),
        (500, DependencyUnavailableError),
        (504, DependencyTimeoutError),
        (302, ProviderRejectedError),
    ),
)
async def test_http_statuses_use_safe_gateway_error_mapping(
    status: int, error_type: type[Exception]
) -> None:
    def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(status)

    instance = adapter(httpx.MockTransport(handle))
    await instance.start()
    with pytest.raises(error_type):
        await instance.embed(("x",), purpose=EmbeddingPurpose.QUERY)
    await instance.stop()


@pytest.mark.asyncio
async def test_timeout_and_network_errors_are_translated() -> None:
    def timeout(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout")

    instance = adapter(httpx.MockTransport(timeout))
    await instance.start()
    with pytest.raises(DependencyTimeoutError):
        await instance.embed(("x",), purpose=EmbeddingPurpose.QUERY)
    await instance.stop()

    def network(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection error")

    instance = adapter(httpx.MockTransport(network))
    await instance.start()
    with pytest.raises(DependencyUnavailableError):
        await instance.embed(("x",), purpose=EmbeddingPurpose.QUERY)
    await instance.stop()


@pytest.mark.asyncio
async def test_malformed_and_mismatched_api_responses_fail_closed() -> None:
    def malformed(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"not-json")

    instance = adapter(httpx.MockTransport(malformed))
    await instance.start()
    with pytest.raises(ProviderRejectedError):
        await instance.embed(("x",), purpose=EmbeddingPurpose.QUERY)
    await instance.stop()

    def mismatch(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=response([1.0, 0.0], [0.0, 1.0]))

    instance = adapter(httpx.MockTransport(mismatch))
    await instance.start()
    with pytest.raises(ProviderRejectedError):
        await instance.embed(("x",), purpose=EmbeddingPurpose.QUERY)
    await instance.stop()


def test_gateway_numeric_overflow_and_oversized_json_return_bounded_errors():
    import traceback

    for value in (10**400, 1e200, float("inf"), float("nan")):
        with pytest.raises(ProviderRejectedError) as error:
            GatewayEmbeddingAdapter._decode(
                {"data": [{"index": 0, "embedding": [value, 1.0]}]}, 1, profile()
            )
        assert str(error.value) == "The embedding gateway returned invalid vector values"
        assert str(value) not in "".join(traceback.format_exception(error.value))
    body = b'{"sentinel_secret": "not-for-errors", "value": ' + b"9" * 5000 + b"}"
    with pytest.raises(ProviderRejectedError) as error:
        GatewayEmbeddingAdapter.decode_json(body, 1, profile())
    assert str(error.value) == "The embedding gateway returned malformed JSON"
    assert "not-for-errors" not in "".join(traceback.format_exception(error.value))

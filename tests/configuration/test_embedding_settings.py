from __future__ import annotations

import pytest
from pydantic import SecretStr, ValidationError

from waxprep.config import Environment, Settings


def configured(**overrides):
    values = {
        "environment": Environment.TEST,
        "embedding_gateway_enabled": True,
        "embedding_gateway_base_url": "https://embed.example.test",
        "embedding_gateway_route": "embedding-route",
        "embedding_gateway_api_key": SecretStr("secret-value"),
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def test_embeddings_are_off_by_default_separate_from_chat_and_select_open_provider() -> None:
    settings = Settings(_env_file=None)
    assert settings.embedding_gateway_enabled is False
    assert settings.embedding_gateway_api_key is None
    assert settings.embedding_provider == "openai_compatible"
    assert settings.embedding_dimensions == 768


def test_embedding_secret_is_redacted() -> None:
    settings = configured()
    assert "secret-value" not in repr(settings)
    assert "secret-value" not in str(settings.model_dump())
    assert "**********" in str(settings.model_dump())


@pytest.mark.parametrize(
    "missing",
    ("embedding_gateway_base_url", "embedding_gateway_route", "embedding_gateway_api_key"),
)
def test_enabling_embedding_route_requires_complete_credentials(missing: str) -> None:
    values = {
        "embedding_gateway_enabled": True,
        "embedding_gateway_base_url": "https://embed.example.test",
        "embedding_gateway_route": "model",
        "embedding_gateway_api_key": SecretStr("key"),
    }
    values[missing] = None
    with pytest.raises(ValidationError, match="requires a base URL, model route, and API key"):
        Settings(_env_file=None, **values)


def test_embedding_gateway_cannot_be_configured_while_disabled() -> None:
    with pytest.raises(ValidationError, match="while embedding_gateway_enabled is false"):
        Settings(_env_file=None, embedding_gateway_route="route")


@pytest.mark.parametrize(
    "url",
    (
        "http://embedding.example.test",
        "ftp://embedding.example.test",
        "https:///missing-host",
        "https://user:pass@embedding.example.test",
        "https://embedding.example.test/path",
        "https://embedding.example.test?secret=x",
        "https://embedding.example.test/#frag",
        "https://embedding.example.test:bad",
    ),
)
def test_embedding_provider_requires_secure_origin(url: str) -> None:
    with pytest.raises(ValidationError):
        configured(embedding_gateway_base_url=url)


def test_embedding_provider_allows_local_http_but_not_remote_http_in_staging() -> None:
    assert configured(embedding_gateway_base_url="http://127.0.0.1:8080").embedding_gateway_base_url
    with pytest.raises(ValidationError, match="must use HTTPS"):
        configured(
            environment=Environment.STAGING,
            embedding_gateway_base_url="http://10.0.0.4",
        )


def test_embedding_provider_rejects_bad_secret_input_text_and_unbounded_profile() -> None:
    with pytest.raises(ValidationError, match="must not be empty"):
        configured(embedding_gateway_api_key=SecretStr("  "))
    with pytest.raises(ValidationError):
        configured(embedding_provider=" ")
    with pytest.raises(ValidationError, match="configuration must be text"):
        configured(embedding_gateway_route=123)
    with pytest.raises(ValidationError, match="must be a single line"):
        configured(embedding_gateway_route="model\nextra")
    with pytest.raises(ValidationError, match="chunk overlap must be smaller"):
        configured(embedding_chunk_overlap_characters=8000)
    with pytest.raises(ValidationError):
        configured(embedding_dimensions=2001)


def test_custom_provider_ids_and_dimensions_are_configuration_not_core_vocabulary() -> None:
    settings = configured(
        embedding_provider="local-text-embedding-server", embedding_dimensions=1024
    )
    assert settings.embedding_provider == "local-text-embedding-server"
    assert settings.embedding_dimensions == 1024

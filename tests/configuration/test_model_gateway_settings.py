"""Explicit configuration and secret-safety tests for the optional model gateway."""

from __future__ import annotations

import pytest
from pydantic import SecretStr, ValidationError

from waxprep.config import Environment, Settings


def settings_values(**overrides):
    values = {
        "environment": Environment.TEST,
        "model_gateway_enabled": True,
        "model_gateway_base_url": "https://gateway.example.test",
        "model_gateway_route": "teacher-route",
        "model_gateway_api_key": SecretStr("test-gateway-secret"),
    }
    values.update(overrides)
    return values


def test_gateway_is_disabled_by_default():
    settings = Settings(_env_file=None)
    assert settings.model_gateway_enabled is False
    assert settings.model_gateway_base_url is None
    assert settings.model_gateway_route is None
    assert settings.model_gateway_api_key is None
    assert settings.model_gateway_timeout_seconds == 60.0


@pytest.mark.parametrize(
    "missing",
    ("model_gateway_base_url", "model_gateway_route", "model_gateway_api_key"),
)
def test_enabled_gateway_requires_every_setting(missing):
    values = settings_values()
    values[missing] = None
    with pytest.raises(ValidationError, match="requires a base URL, route, and API key"):
        Settings(_env_file=None, **values)


def test_gateway_settings_cannot_be_ignored_while_disabled():
    with pytest.raises(ValidationError, match="while model_gateway_enabled is false"):
        Settings(_env_file=None, model_gateway_route="route")


def test_gateway_api_key_is_redacted_from_settings_repr_and_dump():
    settings = Settings(_env_file=None, **settings_values())
    assert "test-gateway-secret" not in repr(settings)
    assert "test-gateway-secret" not in str(settings.model_dump())
    assert "**********" in str(settings.model_dump())


@pytest.mark.parametrize(
    "base_url",
    (
        "http://gateway.example.test",
        "ftp://gateway.example.test",
        "https:///missing-host",
        "https://user:pass@gateway.example.test",
        "https://gateway.example.test/path",
        "https://gateway.example.test?key=value",
        "https://gateway.example.test/#fragment",
        "https://gateway.example.test:bad",
    ),
)
def test_rejects_nonsecure_or_non_origin_gateway_urls(base_url):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **settings_values(model_gateway_base_url=base_url))


def test_allows_loopback_http_in_development_and_test():
    for environment, url in (
        (Environment.DEVELOPMENT, "http://localhost:4000"),
        (Environment.TEST, "http://127.0.0.1:4000"),
    ):
        settings = Settings(
            _env_file=None,
            **settings_values(environment=environment, model_gateway_base_url=url),
        )
        assert settings.model_gateway_base_url == url


def test_requires_https_for_non_loopback_gateway_outside_development():
    with pytest.raises(ValidationError, match="must use HTTPS"):
        Settings(
            _env_file=None,
            **settings_values(
                environment=Environment.STAGING, model_gateway_base_url="http://10.0.0.2"
            ),
        )


def test_allows_https_gateway_in_production():
    settings = Settings(
        _env_file=None,
        **settings_values(
            environment=Environment.PRODUCTION,
            host="0.0.0.0",
            port=8000,
            log_level="INFO",
        ),
    )
    assert settings.model_gateway_enabled is True


def test_rejects_nontext_gateway_configuration():
    with pytest.raises(ValidationError, match="configuration must be text"):
        Settings(_env_file=None, **settings_values(model_gateway_route=123))


def test_rejects_newline_gateway_configuration():
    with pytest.raises(ValidationError, match="configuration must be a single line"):
        Settings(_env_file=None, **settings_values(model_gateway_route="route\nother"))


def test_rejects_empty_gateway_credential_and_route():
    with pytest.raises(ValidationError, match="model_gateway_api_key must not be empty"):
        Settings(_env_file=None, **settings_values(model_gateway_api_key=SecretStr("  ")))
    with pytest.raises(ValidationError, match="requires a base URL, route, and API key"):
        Settings(_env_file=None, **settings_values(model_gateway_route="  "))


@pytest.mark.parametrize("timeout", (0, -1, 301))
def test_rejects_unbounded_or_nonpositive_gateway_timeout(timeout):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **settings_values(model_gateway_timeout_seconds=timeout))


def test_accepts_custom_bounded_timeout():
    settings = Settings(_env_file=None, **settings_values(model_gateway_timeout_seconds=20))
    assert settings.model_gateway_timeout_seconds == 20

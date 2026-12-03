"""Stage 21 database configuration secrecy and fail-closed validation."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from waxprep.config import Settings

pytestmark = pytest.mark.configuration


@pytest.fixture(autouse=True)
def isolate_database_settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for key in list(os.environ):
        if key.startswith("WAXPREP_"):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(tmp_path)


def test_database_is_disabled_without_optional_configuration() -> None:
    settings = Settings(_env_file=None)
    assert settings.database_enabled is False
    assert settings.database_url is None


def test_database_url_validator_rejects_non_string_and_multiline_values() -> None:
    with pytest.raises(ValueError, match="PostgreSQL URL string"):
        Settings.validate_database_url(42)
    with pytest.raises(ValueError, match="single-line"):
        Settings.validate_database_url("postgresql://db/app" + chr(10) + "invalid")


def test_asyncpg_url_is_preserved_by_validator() -> None:
    url = "postgresql+asyncpg://user:pass@localhost/app"
    assert Settings.validate_database_url(url) == url


def test_postgres_urls_normalize_to_asyncpg_and_remain_secret() -> None:
    settings = Settings(
        _env_file=None,
        database_enabled=True,
        database_url="postgresql://waxprep:super-secret@db.example.test/waxprep",
    )
    assert settings.database_url == SecretStr(
        "postgresql+asyncpg://waxprep:super-secret@db.example.test/waxprep"
    )
    assert "super-secret" not in repr(settings)
    assert "super-secret" not in repr(settings.model_dump())


def test_legacy_postgres_url_normalizes() -> None:
    settings = Settings(_env_file=None, database_url="postgres://user:pass@localhost/app")
    assert settings.database_url == SecretStr("postgresql+asyncpg://user:pass@localhost/app")


@pytest.mark.parametrize("url", ["sqlite:///waxprep.db", "postgresql+psycopg://db/app", " "])
def test_non_asyncpg_or_empty_url_is_rejected_or_treated_as_unset(url: str) -> None:
    if not url.strip():
        settings = Settings(_env_file=None, database_url=url)
        assert settings.database_url is None
        return
    with pytest.raises(ValidationError, match="asyncpg"):
        Settings(_env_file=None, database_url=url)


def test_database_enable_requires_url() -> None:
    with pytest.raises(ValidationError, match="database_url"):
        Settings(_env_file=None, database_enabled=True)


@pytest.mark.parametrize("tls_mode", ["disable", "verify-full"])
def test_tls_mode_is_validated(tls_mode: str) -> None:
    settings = Settings(_env_file=None, database_tls_mode=tls_mode)
    assert settings.database_tls_mode == tls_mode


def test_unknown_tls_mode_is_rejected() -> None:
    with pytest.raises(ValidationError, match="database_tls_mode"):
        Settings(_env_file=None, database_tls_mode="insecure-ish")


def test_pool_bounds_are_validated() -> None:
    with pytest.raises(ValidationError, match="database_pool_size"):
        Settings(_env_file=None, database_pool_size=0)
    with pytest.raises(ValidationError, match="database_max_overflow"):
        Settings(_env_file=None, database_max_overflow=-1)

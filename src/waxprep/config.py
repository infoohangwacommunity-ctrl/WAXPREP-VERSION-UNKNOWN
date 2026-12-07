"""
Configuration management

Centralised, validated application configuration via Pydantic Settings.
All operational values are configured through WAXPREP_ environment variables.

Configuration sources (in precedence order):
1. Explicit runtime or test overrides (where intentionally supported)
2. Operating-system environment variables
3. Local .env file
4. Validated development defaults

The application must not start with invalid configuration.
Invalid configuration produces a clear validation error without exposing secrets.
"""

from __future__ import annotations

import ipaddress
import os
import sys
from enum import StrEnum
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from dotenv import dotenv_values
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ConfigSource = Literal["environment", "env_file", "default"]

# Fields that production deployments must supply explicitly (not from defaults).
_PRODUCTION_REQUIRED_FIELDS: tuple[str, ...] = ("host", "port", "log_level")


class Environment(StrEnum):
    """Recognised deployment environments."""

    DEVELOPMENT = "development"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class LogLevel(StrEnum):
    """Recognised log levels, normalised to uppercase."""

    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


# Known misspelling targets — environment variables that look like WaxPrep settings
# but do not match any declared field. These are likely typos.
KNOWN_MISSPELLINGS: dict[str, str] = {
    "WAXPREP_PORRT": "WAXPREP_PORT",
    "WAXPREP_ENVIRONMET": "WAXPREP_ENVIRONMENT",
    "WAXPREP_LOG_LEVEl": "WAXPREP_LOG_LEVEL",
    "WAXPREP_HOSTT": "WAXPREP_HOST",
}

# Critical settings: a known misspelling of these must not silently use defaults
# in production (startup fails). In non-production they remain warnings.
_CRITICAL_SETTING_NAMES: frozenset[str] = frozenset({"PORT", "ENVIRONMENT", "HOST", "LOG_LEVEL"})


def _declared_env_names() -> set[str]:
    """Return uppercase env names for all Settings fields (with WAXPREP_ prefix)."""
    return {f"WAXPREP_{name.upper()}" for name in Settings.model_fields}


def _iter_env_file_entries(env_file: Path | None) -> list[tuple[str, str]]:
    """Return (key, value) pairs from a .env file for WAXPREP_ keys only.

    Parsing is delegated to ``python-dotenv`` so the detector and Pydantic
    Settings interpret the same file syntax identically (quotes, ``export``,
    inline comments, duplicate keys, escapes and malformed entries).

    Callers must not log or expose values outside production-intent checks.
    """
    if env_file is None or not env_file.is_file():
        return []
    try:
        parsed = dotenv_values(env_file, encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return []

    entries: list[tuple[str, str]] = []
    for key, value in parsed.items():
        if not key.startswith("WAXPREP_"):
            continue
        entries.append((key, "" if value is None else value))
    return entries


def _as_env_path(env_file: str | Path | None) -> Path | None:
    """Normalise an env_file argument, preserving an explicitly disabled source."""
    if env_file is None:
        return None
    return Path(env_file)


def _parse_env_file_keys(env_file: str | Path | None) -> set[str]:
    """Return WAXPREP_ key names present in a .env file (values are never returned)."""
    return {key for key, _value in _iter_env_file_entries(_as_env_path(env_file))}


def _read_env_file_environment(env_file: Path | None) -> str | None:
    """Return the WAXPREP_ENVIRONMENT value from a .env file, if present."""
    expected = f"WAXPREP_{'environment'.upper()}"
    for key, value in _iter_env_file_entries(env_file):
        if key.upper() == expected:
            return value.strip().lower()
    return None


def _explicit_environment_value(env_file: Path | None) -> str | None:
    """Return the effective explicitly configured environment (OS env wins)."""
    from_process = os.environ.get("WAXPREP_ENVIRONMENT")
    if from_process is not None:
        return from_process.strip().lower()
    return _read_env_file_environment(env_file)


def _detect_production_intent(env_file: Path | None) -> bool:
    """Return True when the effective configuration is intended for production.

    The correctly spelled ``WAXPREP_ENVIRONMENT`` takes precedence. Only when it
    is absent do we honour a misspelled ``WAXPREP_ENVIRONMET=production`` so that
    a typo cannot silently downgrade a production deployment to development.
    """
    explicit = _explicit_environment_value(env_file)
    if explicit is not None:
        return explicit == Environment.PRODUCTION.value

    values = [value for key, value in os.environ.items() if key.upper() == "WAXPREP_ENVIRONMET"]
    values.extend(
        value
        for key, value in _iter_env_file_entries(env_file)
        if key.upper() == "WAXPREP_ENVIRONMET"
    )
    return any(value.strip().lower() == Environment.PRODUCTION.value for value in values)


def _format_unknown_variable_warning(
    env_name: str,
    *,
    source: str,
) -> str:
    """Build a safe warning that never includes variable values."""
    if env_name in KNOWN_MISSPELLINGS:
        suggested = KNOWN_MISSPELLINGS[env_name]
        return (
            f"Unrecognised configuration variable {env_name} "
            f"(from {source}) — did you mean {suggested}?"
        )
    return (
        f"Unrecognised configuration variable {env_name} "
        f"(from {source}) — no matching setting found."
    )


def _canonical_misspelling(env_name: str) -> str | None:
    """Return the KNOWN_MISSPELLINGS key for a typo, if it is one.

    Exact matches are checked first so entries that only differ by casing
    (e.g. ``WAXPREP_LOG_LEVEl``) are not mistaken for the correctly spelled
    variable when uppercased.
    """
    if env_name in KNOWN_MISSPELLINGS:
        return env_name
    canonical = env_name.upper()
    if canonical in KNOWN_MISSPELLINGS:
        return canonical
    return None


def _is_critical_misspelling(env_name: str) -> bool:
    misspelling = _canonical_misspelling(env_name)
    if misspelling is None:
        return False
    suggested = KNOWN_MISSPELLINGS[misspelling]
    suffix = suggested.removeprefix("WAXPREP_")
    return suffix in _CRITICAL_SETTING_NAMES


class Settings(BaseSettings):
    """Validated application settings.

    Configured via WAXPREP_ environment variables.
    Development defaults are provided for convenience.
    Production deployments must supply host, port, and log_level explicitly.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        env_prefix="WAXPREP_",
        # Unknown keys are reported by check_for_unknown_waxprep_variables(),
        # not by Pydantic extras — keep OS env and .env behaviour aligned.
        extra="ignore",
    )

    environment: Environment = Field(
        default=Environment.DEVELOPMENT,
        description="Deployment environment. One of: development, test, staging, production.",
    )
    host: str = Field(
        default="0.0.0.0",
        description="Network host to bind to. Must be non-empty.",
    )
    port: int = Field(
        default=8000,
        description="Network port to bind to. Must be between 1 and 65535.",
    )
    log_level: LogLevel = Field(
        default=LogLevel.INFO,
        description="Application log level. One of: DEBUG, INFO, WARNING, ERROR, CRITICAL.",
    )

    # ── Secret-typed inputs ───────────────────────────────────────────────────
    # SecretStr keeps values out of repr(), model_dump() and logging. There is
    # deliberately no default: a missing credential must fail loudly, not
    # silently fall back. No component requires one yet, so it is optional.
    telemetry_auth_token: SecretStr | None = Field(
        default=None,
        description=(
            "Optional OTLP exporter credential. Never logged or serialized. "
            "Supplied by the hosting platform, never committed."
        ),
    )
    # ── Optional model gateway integration ────────────────────────────────────
    model_gateway_enabled: bool = Field(
        default=False,
        description=(
            "Select the configured OpenAI-compatible model gateway adapter. "
            "Disabled by default; no external model is contacted unless enabled."
        ),
    )
    model_gateway_base_url: str | None = Field(
        default=None,
        description=(
            "Origin-only HTTPS URL for the configured model gateway. HTTP is limited "
            "to IP-literal loopback development/test environments."
        ),
    )
    model_gateway_route: str | None = Field(
        default=None,
        description="Operator-configured gateway route/model alias; not student-controlled.",
    )
    model_gateway_api_key: SecretStr | None = Field(
        default=None,
        description="Gateway credential. Keep in deployment secret storage; never log it.",
    )
    model_gateway_timeout_seconds: float = Field(
        default=60.0,
        gt=0,
        le=300,
        description="Bounded HTTP client timeout for one gateway request, in seconds.",
    )

    # Stage 38 embeddings have their own endpoint and immutable profile identity.
    # The chat model route is never assumed to support vector output.
    embedding_gateway_enabled: bool = Field(
        default=False,
        description="Explicitly enable the separate OpenAI-compatible embeddings endpoint.",
    )
    embedding_gateway_base_url: str | None = Field(
        default=None,
        description="Origin-only HTTPS URL of an embeddings-capable gateway.",
    )
    embedding_gateway_route: str | None = Field(
        default=None,
        description="Operator-selected embedding model route, separate from the chat model.",
    )
    embedding_gateway_api_key: SecretStr | None = Field(
        default=None,
        description="Embeddings endpoint credential; never logged or serialized.",
    )
    embedding_provider: str = Field(default="openai_compatible", min_length=1, max_length=128)
    embedding_profile_id: str = Field(
        default="operator-configured-v1", min_length=1, max_length=128
    )
    embedding_model_version: str = Field(
        default="operator-configured", min_length=1, max_length=128
    )
    embedding_dimensions: int = Field(default=768, ge=1, le=2000)
    embedding_output_dimensions_parameter: bool = False
    embedding_query_prefix: str = Field(default="", max_length=2000)
    embedding_passage_prefix: str = Field(default="", max_length=2000)
    embedding_max_input_characters: int = Field(default=8000, ge=1, le=100000)
    embedding_batch_size: int = Field(default=32, ge=1, le=64)
    embedding_chunk_overlap_characters: int = Field(default=200, ge=0, le=99999)
    embedding_gateway_timeout_seconds: float = Field(default=30.0, gt=0, le=300)

    database_enabled: bool = Field(
        default=False,
        description="Explicitly enable the optional PostgreSQL connection runtime.",
    )
    database_url: SecretStr | None = Field(
        default=None,
        description=(
            "PostgreSQL connection URL. Redacted from repr/model dumps; provide via "
            "the deployment secret manager, never commit it."
        ),
    )
    database_pool_size: int = Field(default=5, ge=1, le=100)
    database_max_overflow: int = Field(default=5, ge=0, le=100)
    database_pool_timeout_seconds: float = Field(default=10.0, gt=0, le=300)
    database_pool_recycle_seconds: int = Field(default=1800, ge=0, le=86400)
    database_connect_timeout_seconds: int = Field(default=5, ge=1, le=120)
    database_tls_mode: Literal["disable", "verify-full"] = Field(
        default="verify-full",
        description=(
            "TLS policy for asyncpg. The secure default verifies CA and hostname; "
            "disable only for an explicitly trusted local development server."
        ),
    )

    @field_validator("database_url", mode="before")
    @classmethod
    def validate_database_url(cls, value: object) -> object:
        """Accept PostgreSQL URLs and select SQLAlchemy's asyncpg dialect."""
        if value is None or isinstance(value, SecretStr):
            return value
        if not isinstance(value, str):
            raise ValueError("database_url must be a PostgreSQL URL string")
        value = value.strip()
        if not value:
            return None
        if "\n" in value or "\r" in value:
            raise ValueError("database_url must be a single-line PostgreSQL URL")
        if value.startswith("postgres://"):
            return "postgresql+asyncpg://" + value.removeprefix("postgres://")
        if value.startswith("postgresql://"):
            return "postgresql+asyncpg://" + value.removeprefix("postgresql://")
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError(
                "database_url must use PostgreSQL with the asyncpg driver "
                "(postgresql:// or postgresql+asyncpg://)"
            )
        return value

    # ── Optional telemetry configuration ─────────────────────────────────────
    telemetry_enabled: bool = Field(
        default=False,
        description="Enable OpenTelemetry export. Disabled by default; no-op when off.",
    )
    telemetry_endpoint: str | None = Field(
        default=None,
        description="OTLP HTTP/protobuf trace endpoint. Required when telemetry is enabled.",
    )
    telemetry_metrics_endpoint: str | None = Field(
        default=None,
        description=(
            "Optional OTLP HTTP/protobuf metrics endpoint. Defaults to the trace "
            "endpoint with its /v1/traces suffix swapped for /v1/metrics."
        ),
    )
    telemetry_sample_ratio: float = Field(
        default=1.0,
        description="Trace sampling ratio between 0.0 and 1.0.",
    )
    log_json: bool = Field(
        default=True,
        description="Render logs as JSON. Disable only for local console debugging.",
    )

    @field_validator("host")
    @classmethod
    def host_must_not_be_empty(cls, value: str) -> str:
        if not value or not value.strip():
            raise ValueError("host must be a non-empty string")
        return value.strip()

    @field_validator("port")
    @classmethod
    def port_must_be_in_range(cls, value: int) -> int:
        if value < 1 or value > 65535:
            raise ValueError(f"port must be between 1 and 65535, got {value}")
        return value

    @field_validator("log_level", mode="before")
    @classmethod
    def normalize_log_level(cls, value: object) -> object:
        """Normalise log level strings to uppercase so 'info' and 'INFO' behave the same."""
        if isinstance(value, str):
            return value.upper()
        return value

    @field_validator("telemetry_sample_ratio")
    @classmethod
    def sample_ratio_in_range(cls, value: float) -> float:
        if not 0.0 <= value <= 1.0:
            raise ValueError(f"telemetry_sample_ratio must be between 0.0 and 1.0, got {value}")
        return value

    @field_validator("model_gateway_base_url", "model_gateway_route", mode="before")
    @classmethod
    def normalize_optional_gateway_text(cls, value: object) -> object:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("model gateway configuration must be text")
        value = value.strip()
        if not value:
            return None
        if "\n" in value or "\r" in value:
            raise ValueError("model gateway configuration must be a single line")
        return value

    @model_validator(mode="after")
    def model_gateway_configuration_is_explicit(self) -> Settings:
        """Require a complete, secure gateway configuration when the adapter is enabled."""
        configured = (
            self.model_gateway_base_url,
            self.model_gateway_route,
            self.model_gateway_api_key,
        )
        if not self.model_gateway_enabled:
            if any(value is not None for value in configured):
                raise ValueError(
                    "Model gateway settings are present while model_gateway_enabled is false"
                )
            return self
        if any(value is None for value in configured):
            raise ValueError("model_gateway_enabled requires a base URL, route, and API key")
        assert self.model_gateway_base_url is not None
        assert self.model_gateway_route is not None
        assert self.model_gateway_api_key is not None
        if not self.model_gateway_api_key.get_secret_value().strip():
            raise ValueError("model_gateway_api_key must not be empty")
        try:
            parts = urlsplit(self.model_gateway_base_url)
            hostname = parts.hostname
            _ = parts.port
        except ValueError as error:
            raise ValueError("model_gateway_base_url is invalid") from error
        if (
            parts.scheme not in {"http", "https"}
            or not hostname
            or parts.username is not None
            or parts.password is not None
            or parts.path not in {"", "/"}
            or parts.query
            or parts.fragment
        ):
            raise ValueError("model_gateway_base_url must be an origin-only HTTP(S) URL")
        try:
            loopback = ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            loopback = False
        if parts.scheme != "https" and not (
            loopback and self.environment in {Environment.DEVELOPMENT, Environment.TEST}
        ):
            raise ValueError("model_gateway_base_url must use HTTPS outside loopback development")
        return self

    @field_validator(
        "embedding_gateway_base_url", "embedding_gateway_route", "embedding_provider", mode="before"
    )
    @classmethod
    def normalize_optional_embedding_text(cls, value: object) -> object:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("embedding gateway configuration must be text")
        value = value.strip()
        if not value:
            return None
        if "\n" in value or "\r" in value:
            raise ValueError("embedding gateway configuration must be a single line")
        return value

    @model_validator(mode="after")
    def embedding_gateway_configuration_is_explicit(self) -> Settings:
        configured = (
            self.embedding_gateway_base_url,
            self.embedding_gateway_route,
            self.embedding_gateway_api_key,
        )
        if not self.embedding_gateway_enabled:
            if any(value is not None for value in configured):
                raise ValueError(
                    "Embedding gateway settings are present while embedding_gateway_enabled is false"
                )
            return self
        if any(value is None for value in configured):
            raise ValueError(
                "embedding_gateway_enabled requires a base URL, model route, and API key"
            )
        assert self.embedding_gateway_api_key is not None
        assert self.embedding_gateway_base_url is not None
        assert self.embedding_gateway_route is not None
        if not self.embedding_gateway_api_key.get_secret_value().strip():
            raise ValueError("embedding_gateway_api_key must not be empty")
        try:
            parts = urlsplit(self.embedding_gateway_base_url)
            hostname = parts.hostname
            _ = parts.port
        except ValueError as error:
            raise ValueError("embedding_gateway_base_url is invalid") from error
        if (
            parts.scheme not in {"http", "https"}
            or not hostname
            or parts.username is not None
            or parts.password is not None
            or parts.path not in {"", "/"}
            or parts.query
            or parts.fragment
        ):
            raise ValueError("embedding_gateway_base_url must be an origin-only HTTP(S) URL")
        try:
            loopback = ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            loopback = False
        if parts.scheme != "https" and not (
            loopback and self.environment in {Environment.DEVELOPMENT, Environment.TEST}
        ):
            raise ValueError(
                "embedding_gateway_base_url must use HTTPS outside loopback development"
            )
        if self.embedding_chunk_overlap_characters >= self.embedding_max_input_characters:
            raise ValueError("embedding chunk overlap must be smaller than the input limit")
        return self

    @model_validator(mode="after")
    def database_url_required_when_enabled(self) -> Settings:
        """Require a connection URL only when this optional runtime is enabled."""
        if self.database_enabled and self.database_url is None:
            raise ValueError(
                "database_enabled is true but database_url is empty. "
                "Supply WAXPREP_DATABASE_URL or disable the database runtime."
            )
        return self

    @model_validator(mode="after")
    def telemetry_endpoint_required_when_enabled(self) -> Settings:
        """An explicitly enabled exporter without an endpoint is a config error."""
        if self.telemetry_enabled and not (self.telemetry_endpoint or "").strip():
            raise ValueError(
                "telemetry_enabled is true but telemetry_endpoint is empty. "
                "Supply WAXPREP_TELEMETRY_ENDPOINT or disable telemetry."
            )
        return self

    @model_validator(mode="after")
    def enforce_production_explicit_settings(self) -> Settings:
        """Reject production configs that silently rely on development defaults."""
        if self.environment != Environment.PRODUCTION:
            return self

        missing = [
            field for field in _PRODUCTION_REQUIRED_FIELDS if field not in self.model_fields_set
        ]
        if missing:
            names = ", ".join(f"WAXPREP_{name.upper()}" for name in missing)
            raise ValueError(
                "Production requires explicitly supplied configuration for: "
                f"{names}. Development defaults must not be used in production."
            )
        return self

    def check_for_unknown_waxprep_variables(
        self,
        *,
        env_file: str | Path | None = ".env",
    ) -> list[str]:
        """Detect likely configuration mistakes from unsupported WAXPREP_ variables.

        Inspects both the process environment and the local .env file.
        Warning messages never include variable values.
        """
        warnings: list[str] = []
        declared = _declared_env_names()
        seen: set[str] = set()

        for env_name in os.environ:
            if not env_name.upper().startswith("WAXPREP_"):
                continue
            misspelling = _canonical_misspelling(env_name)
            if misspelling is None:
                canonical = env_name.upper()
                if canonical in declared:
                    continue
            else:
                canonical = misspelling
            if canonical in seen:
                continue
            seen.add(canonical)
            warnings.append(_format_unknown_variable_warning(canonical, source="environment"))

        for env_name in _parse_env_file_keys(_as_env_path(env_file)):
            misspelling = _canonical_misspelling(env_name)
            if misspelling is None:
                canonical = env_name.upper()
                if canonical in declared:
                    continue
            else:
                canonical = misspelling
            # Already reported from the OS environment (including case variants).
            if canonical in seen:
                continue
            seen.add(canonical)
            warnings.append(_format_unknown_variable_warning(canonical, source="env_file"))

        return warnings

    def collect_critical_misspellings(
        self,
        *,
        env_file: str | Path | None = ".env",
    ) -> list[str]:
        """Return known critical misspellings found in environment or .env."""
        found: list[str] = []
        seen: set[str] = set()
        candidates = list(os.environ.keys()) + list(_parse_env_file_keys(_as_env_path(env_file)))
        for env_name in candidates:
            misspelling = _canonical_misspelling(env_name)
            if misspelling is not None and _is_critical_misspelling(misspelling):
                if misspelling not in seen:
                    seen.add(misspelling)
                    found.append(misspelling)
        return found

    def configuration_sources(
        self,
        *,
        env_file: str | Path | None = ".env",
    ) -> dict[str, ConfigSource]:
        """Return where each setting's effective value originated (never values).

        Precedence: OS environment > .env file > default.
        """
        env_file_keys = {k.upper() for k in _parse_env_file_keys(_as_env_path(env_file))}
        sources: dict[str, ConfigSource] = {}
        for field_name in type(self).model_fields:
            env_name = f"WAXPREP_{field_name.upper()}"
            if any(k.upper() == env_name for k in os.environ):
                sources[field_name] = "environment"
            elif env_name in env_file_keys:
                sources[field_name] = "env_file"
            else:
                sources[field_name] = "default"
        return sources


def _emit_config_warnings(warnings: list[str]) -> None:
    for warning in warnings:
        print(f"WAXPREP_CONFIG_WARNING: {warning}", file=sys.stderr)


def load_settings(*, env_file: str | Path | None = ".env") -> Settings:
    """Load and validate settings once, then report unknown-variable warnings.

    The same ``env_file`` is used for one consistent view of configuration:
    the file Pydantic Settings loads, the file inspected for unknown variables,
    and the file used for production-intent detection. Passing ``None`` disables
    dotenv loading entirely.

    Known critical misspellings fail startup when targeting production
    (via WAXPREP_ENVIRONMENT=production in the process environment or .env),
    including when production is only expressed through the misspelled
    WAXPREP_ENVIRONMET variable.
    """
    selected_file = _as_env_path(env_file)

    # Detect production intent before constructing Settings so a misspelled
    # port cannot silently fall through to the default during validation.
    production_intent = _detect_production_intent(selected_file)

    # Load exactly the selected file — never the implicit working-directory .env.
    # pydantic-settings accepts _env_file at runtime; its generated __init__
    # signature does not expose the keyword to mypy.
    provisional = Settings(_env_file=selected_file)  # type: ignore[call-arg]

    critical = provisional.collect_critical_misspellings(env_file=selected_file)
    if critical and production_intent:
        names = ", ".join(critical)
        raise ValueError(
            "Production startup blocked due to critical configuration misspellings: "
            f"{names}. Correct the variable names and restart. "
            "(Variable values are intentionally omitted.)"
        )

    warnings = provisional.check_for_unknown_waxprep_variables(env_file=selected_file)
    if warnings:
        _emit_config_warnings(warnings)

    return provisional


# Module-level validated settings instance.
# Application code should import and use this rather than reading environment
# variables directly. Constructed once via load_settings() — no duplicate
# Settings() call for detection.
settings = load_settings()

"""OpenAI-compatible embedding endpoint adapter, separate from chat generation."""

from __future__ import annotations

import ipaddress
import json
import math
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from waxprep.embeddings import (
    MAX_EMBEDDING_BATCH_SIZE,
    EmbeddingContractError,
    EmbeddingProfile,
    EmbeddingProvider,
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
    WaxPrepError,
)


class GatewayEmbeddingAdapter(EmbeddingProvider):
    """Translate the OpenAI-compatible embeddings wire format to WaxPrep's port.

    This is one provider adapter, not a universal provider format. Add Cohere,
    Voyage or local-serving adapters by registering another factory at
    CompositionRoot; do not route their distinct payloads through this class.
    """

    name = "gateway-embedding"
    _PATH = "/v1/embeddings"

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: SecretStr,
        profile: EmbeddingProfile,
        timeout_seconds: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = self._validate_base_url(base_url)
        self._model = self._validate_model(model)
        if not isinstance(api_key, SecretStr) or not api_key.get_secret_value().strip():
            raise ConfigurationError("The embedding gateway credential is invalid")
        if not isinstance(profile, EmbeddingProfile) or profile.model != self._model:
            raise ConfigurationError("The embedding gateway model does not match its profile")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, int | float)
            or not math.isfinite(timeout_seconds)
            or not 0 < timeout_seconds <= 300
        ):
            raise ConfigurationError("The embedding gateway timeout is invalid")
        self._api_key = api_key
        self._profile = profile
        self._timeout_seconds = timeout_seconds
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    @staticmethod
    def _validate_base_url(value: str) -> str:
        """Accept an origin-only HTTP(S) URL, with HTTP restricted to loopback."""
        if not isinstance(value, str) or not value.strip() or "\n" in value or "\r" in value:
            raise ConfigurationError("The embedding gateway base URL is invalid")
        try:
            parts = urlsplit(value.strip())
            hostname = parts.hostname
            _ = parts.port
        except ValueError:
            parts = None
            hostname = None
        if parts is None:
            raise ConfigurationError("The embedding gateway base URL is invalid") from None
        try:
            loopback = hostname is not None and ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            loopback = False
        if (
            parts.scheme not in {"http", "https"}
            or not hostname
            or (parts.scheme != "https" and not loopback)
            or parts.username is not None
            or parts.password is not None
            or parts.path not in {"", "/"}
            or parts.query
            or parts.fragment
        ):
            raise ConfigurationError("The embedding gateway base URL is invalid")
        return f"{parts.scheme}://{parts.netloc}".rstrip("/")

    @staticmethod
    def _validate_model(value: str) -> str:
        if not isinstance(value, str) or not value.strip() or "\n" in value or "\r" in value:
            raise ConfigurationError("The embedding gateway model route is invalid")
        return value.strip()

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        """Map provider status without exposing response bodies or credentials."""
        status = response.status_code
        context = {"status_code": status}
        if status < 400:
            if status >= 300:
                raise ProviderRejectedError(
                    "The embedding gateway returned an unsupported redirect"
                )
            return
        if status == 401:
            raise AuthenticationError(
                "The embedding gateway rejected its credential", context=context
            )
        if status == 403:
            raise AuthorizationError(
                "The embedding gateway denied its embedding route", context=context
            )
        if status == 429:
            raise RateLimitedError(
                "The embedding gateway rate-limited the request", context=context
            )
        if status in {408, 504}:
            raise DependencyTimeoutError(context=context)
        if status >= 500:
            raise DependencyUnavailableError(context=context)
        raise ProviderRejectedError("The embedding gateway rejected the request", context=context)

    async def start(self) -> None:
        """Acquire a reusable HTTP client; startup makes no provider call."""
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._timeout_seconds),
                follow_redirects=False,
                transport=self._transport,
            )

    async def stop(self) -> None:
        """Release the embedding transport idempotently."""
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()

    async def embed(
        self, texts: tuple[str, ...], *, purpose: EmbeddingPurpose
    ) -> tuple[EmbeddingVector, ...]:
        """Generate vectors with explicit role prefixes and strict response checks."""
        if not isinstance(purpose, EmbeddingPurpose):
            raise TypeError("purpose must be an EmbeddingPurpose")
        if not isinstance(texts, tuple) or not 1 <= len(texts) <= MAX_EMBEDDING_BATCH_SIZE:
            raise EmbeddingContractError("embedding batch must contain between 1 and 64 texts")
        prefix = (
            self._profile.query_prefix
            if purpose is EmbeddingPurpose.QUERY
            else self._profile.passage_prefix
        )
        if any(
            not isinstance(text, str)
            or not text.strip()
            or len(text) + len(prefix) > self._profile.max_input_characters
            for text in texts
        ):
            raise EmbeddingContractError(
                "embedding inputs must be non-empty and within profile limits"
            )
        client = self._client
        if client is None:
            raise ConfigurationError("The embedding gateway adapter is not started")
        headers = {
            "Authorization": f"Bearer {self._api_key.get_secret_value()}",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": self._model,
            "input": [prefix + text for text in texts],
            "encoding_format": "float",
        }
        if self._profile.output_dimensions_parameter:
            payload["dimensions"] = self._profile.dimensions
        failure: WaxPrepError
        try:
            response = await client.post(self._base_url + self._PATH, headers=headers, json=payload)
        except httpx.TimeoutException:
            failure = DependencyTimeoutError()
        except httpx.RequestError:
            failure = DependencyUnavailableError()
        else:
            self._raise_for_status(response)
            try:
                document = response.json()
            except ValueError:
                raise ProviderRejectedError(
                    "The embedding gateway returned malformed JSON"
                ) from None
            return self._decode(document, len(texts), self._profile)
        # Avoid attaching HTTPX errors that can retain requests and credentials.
        raise failure from None

    @staticmethod
    def _decode(
        document: object, expected_count: int, profile: EmbeddingProfile
    ) -> tuple[EmbeddingVector, ...]:
        if not isinstance(document, Mapping):
            raise ProviderRejectedError("The embedding gateway returned an unsupported response")
        data = document.get("data")
        if not isinstance(data, list) or len(data) != expected_count:
            raise ProviderRejectedError("The embedding gateway returned an invalid result count")
        decoded: list[EmbeddingVector | None] = [None] * expected_count
        for item in data:
            if not isinstance(item, Mapping):
                raise ProviderRejectedError("The embedding gateway returned an invalid vector")
            index = item.get("index")
            values = item.get("embedding")
            if (
                isinstance(index, bool)
                or not isinstance(index, int)
                or not 0 <= index < expected_count
                or decoded[index] is not None
                or not isinstance(values, list)
                or len(values) != profile.dimensions
            ):
                raise ProviderRejectedError(
                    "The embedding gateway returned incompatible dimensions"
                )
            try:
                vector = EmbeddingVector(tuple(values))
                vector.validate_profile(profile)
            except TypeError, ValueError:
                raise ProviderRejectedError(
                    "The embedding gateway returned invalid vector values"
                ) from None
            decoded[index] = vector
        return tuple(vector for vector in decoded if vector is not None)

    @staticmethod
    def decode_json(
        body: bytes, expected_count: int, profile: EmbeddingProfile
    ) -> tuple[EmbeddingVector, ...]:
        """Decode a body in tests without exposing provider payloads."""
        try:
            document = json.loads(body)
        except UnicodeDecodeError, ValueError:
            raise ProviderRejectedError("The embedding gateway returned malformed JSON") from None
        return GatewayEmbeddingAdapter._decode(document, expected_count, profile)

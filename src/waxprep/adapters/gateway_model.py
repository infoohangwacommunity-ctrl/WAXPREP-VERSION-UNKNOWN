"""Provider-neutral adapter for an OpenAI-compatible chat-completions gateway.

The adapter targets a gateway API surface, not an upstream AI company. It does
not retry, route, persist conversations, stream, or capture prompt/response
content in logs. The application lifecycle owns the reusable HTTP client.
"""

from __future__ import annotations

import ipaddress
import json
import math
from collections.abc import Mapping
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr, ValidationError

from waxprep.contracts.models.model_interaction import (
    ModelCompletion,
    ModelInteractionRequest,
    ModelInteractionResponse,
)
from waxprep.contracts.models.text_generation import (
    ModelTextGenerationRequest,
    ModelTextGenerationResponse,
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


class _GatewayFinishReason(StrEnum):
    """Text completion outcomes supported by the bounded response contract."""

    STOP = "stop"
    LENGTH = "length"


class GatewayModelAdapter:
    """Call one configured OpenAI-compatible gateway using Chat Completions."""

    name = "gateway-model"
    _PATH = "/v1/chat/completions"

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: SecretStr,
        timeout_seconds: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = self._validate_base_url(base_url)
        self._model = self._validate_model(model)
        if not isinstance(api_key, SecretStr) or not api_key.get_secret_value().strip():
            raise ConfigurationError("The model gateway credential is invalid")
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, int | float)
            or not math.isfinite(timeout_seconds)
            or not 0 < timeout_seconds <= 300
        ):
            raise ConfigurationError("The model gateway timeout is invalid")
        self._api_key = api_key
        self._timeout_seconds = timeout_seconds
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    @staticmethod
    def _validate_base_url(value: str) -> str:
        """Accept an origin-only HTTP(S) URL with no embedded credentials or query."""
        if (
            not isinstance(value, str)
            or not value
            or not value.strip()
            or "\n" in value
            or "\r" in value
        ):
            raise ConfigurationError("The model gateway base URL is invalid")
        try:
            parts = urlsplit(value.strip())
            hostname = parts.hostname
            _ = parts.port
        except ValueError:
            parts = None
            hostname = None
        if parts is None:
            raise ConfigurationError("The model gateway base URL is invalid") from None
        loopback = hostname is not None and GatewayModelAdapter._is_loopback(hostname)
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
            raise ConfigurationError("The model gateway base URL is invalid")
        return f"{parts.scheme}://{parts.netloc}".rstrip("/")

    @staticmethod
    def _is_loopback(hostname: str) -> bool:
        try:
            return ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            return False

    @staticmethod
    def _validate_model(value: str) -> str:
        if (
            not isinstance(value, str)
            or not value
            or not value.strip()
            or "\n" in value
            or "\r" in value
        ):
            raise ConfigurationError("The model gateway route is invalid")
        return value.strip()

    async def start(self) -> None:
        """Create one reusable client; no network request occurs during startup."""
        if self._client is not None:
            return
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(self._timeout_seconds),
            follow_redirects=False,
            transport=self._transport,
        )

    async def stop(self) -> None:
        """Close the owned client once; safe when called repeatedly."""
        client = self._client
        self._client = None
        if client is not None:
            await client.aclose()

    async def generate(self, request: ModelInteractionRequest) -> ModelInteractionResponse:
        """Send the Teacher-specific organized inputs without flattening them."""
        messages = [
            {"role": "system", "content": request.teacher_instructions},
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "student_message": request.student_message,
                        "ci_context": request.ci_context,
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
            },
        ]
        return self._translate_response(await self._complete(messages))

    async def generate_text(
        self, request: ModelTextGenerationRequest
    ) -> ModelTextGenerationResponse:
        """Send a generic task prompt and distinct source input through the same gateway."""
        messages = [
            {"role": "system", "content": request.system_instructions},
            {
                "role": "user",
                "content": json.dumps({"input_text": request.input_text}, ensure_ascii=False),
            },
        ]
        result = self._translate_response(await self._complete(messages))
        return ModelTextGenerationResponse(text=result.text, completion=result.completion)

    async def _complete(self, messages: list[dict[str, str]]) -> Mapping[str, Any]:
        """Call the configured non-streaming route; prompt and result stay unlogged."""
        client = self._client
        if client is None:
            raise ConfigurationError("The model gateway adapter is not started")
        payload = {"model": self._model, "messages": messages, "stream": False}
        headers = {
            "Authorization": f"Bearer {self._api_key.get_secret_value()}",
            "Content-Type": "application/json",
        }
        failure: WaxPrepError
        try:
            response = await client.post(self._base_url + self._PATH, headers=headers, json=payload)
        except httpx.TimeoutException:
            failure = DependencyTimeoutError()
        except httpx.RequestError:
            failure = DependencyUnavailableError()
        else:
            self._raise_for_status(response)
            return self._decode_response(response)
        # Avoid attaching HTTPX errors that can retain requests and credentials.
        raise failure from None

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        status_code = response.status_code
        context = {"status_code": status_code}
        if status_code < 400:
            if 300 <= status_code < 400:
                raise ProviderRejectedError("The model gateway returned an unsupported redirect")
            return
        if status_code in {401}:
            raise AuthenticationError(
                "The model gateway rejected its configured credential", context=context
            )
        if status_code == 403:
            raise AuthorizationError(
                "The model gateway denied the configured route", context=context
            )
        if status_code == 429:
            raise RateLimitedError("The model gateway rate-limited the request", context=context)
        if status_code in {408, 504}:
            raise DependencyTimeoutError(context=context)
        if status_code >= 500:
            raise DependencyUnavailableError(context=context)
        raise ProviderRejectedError("The model gateway rejected the request", context=context)

    @staticmethod
    def _decode_response(response: httpx.Response) -> Mapping[str, Any]:
        try:
            document = response.json()
        except ValueError:
            pass
        else:
            if not isinstance(document, Mapping):
                raise ProviderRejectedError("The model gateway returned an unsupported response")
            return document
        raise ProviderRejectedError("The model gateway returned malformed JSON") from None

    @staticmethod
    def _translate_response(document: Mapping[str, Any]) -> ModelInteractionResponse:
        choices = document.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], Mapping):
            raise ProviderRejectedError("The model gateway returned no text choice")
        choice = choices[0]
        message = choice.get("message")
        if not isinstance(message, Mapping):
            raise ProviderRejectedError("The model gateway returned an unsupported message")
        text = message.get("content")
        if not isinstance(text, str) or not text:
            raise ProviderRejectedError("The model gateway returned empty or non-text content")
        finish_reason = choice.get("finish_reason")
        if finish_reason == _GatewayFinishReason.STOP:
            completion = ModelCompletion.COMPLETED
        elif finish_reason == _GatewayFinishReason.LENGTH:
            completion = ModelCompletion.INCOMPLETE
        else:
            raise ProviderRejectedError(
                "The model gateway returned an unsupported completion reason"
            )
        try:
            return ModelInteractionResponse(text=text, completion=completion)
        except ValidationError:
            pass
        # Pydantic validation errors can contain provider text.
        raise ProviderRejectedError("The model gateway returned invalid text") from None

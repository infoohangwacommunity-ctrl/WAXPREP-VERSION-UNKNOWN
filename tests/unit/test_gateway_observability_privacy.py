"""Exercise a real configured log sink and HTTP error handler with synthetic data."""

import httpx
import pytest
from pydantic import SecretStr
from starlette.requests import Request

from waxprep.adapters.gateway_embedding import GatewayEmbeddingAdapter
from waxprep.adapters.gateway_model import GatewayModelAdapter
from waxprep.contracts.models.text_generation import ModelTextGenerationRequest
from waxprep.embeddings import EmbeddingProfile, EmbeddingPurpose
from waxprep.errors.taxonomy import WaxPrepError
from waxprep.main import general_exception_handler
from waxprep.observability.logging import configure_logging

SENTINEL = "syntheticConfidentialMessageNoPattern481"


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["model", "embedding"])
async def test_wrapped_gateway_failure_at_application_log_sink(kind, capsys, monkeypatch):
    import logging
    import sys

    import structlog

    import waxprep.observability.logging as logging_config

    root = logging.getLogger()
    original_handlers, original_level = root.handlers[:], root.level
    original_structlog = structlog.get_config()
    original_configured = logging_config._configured
    noisy_levels = {name: logging.getLogger(name).level for name in logging_config._NOISY_LOGGERS}

    def isolated_basic_config(**_kwargs):
        root.handlers = [logging.StreamHandler(sys.stdout)]
        root.setLevel(logging.INFO)

    # Keep pytest/root handlers open while exercising the production setup.
    monkeypatch.setattr(logging, "basicConfig", isolated_basic_config)

    def handler(request):
        raise httpx.ReadError(SENTINEL, request=request)

    kwargs = dict(
        base_url="https://gateway.example",
        model="model",
        api_key=SecretStr("synthetic-key"),
        transport=httpx.MockTransport(handler),
    )
    profile = EmbeddingProfile(
        profile_id="p",
        provider="openai_compatible",
        model="model",
        model_version="v1",
        dimensions=2,
    )
    adapter = (
        GatewayModelAdapter(**kwargs)
        if kind == "model"
        else GatewayEmbeddingAdapter(profile=profile, **kwargs)
    )
    configure_logging(json_output=True)
    await adapter.start()
    try:
        try:
            try:
                if kind == "model":
                    await adapter.generate_text(
                        ModelTextGenerationRequest(system_instructions="i", input_text="x")
                    )
                else:
                    await adapter.embed(("x",), purpose=EmbeddingPurpose.QUERY)
            except WaxPrepError as error:
                # Synthetic unexpected caller failure reaching the real HTTP boundary.
                raise RuntimeError("synthetic downstream failure") from error
        except RuntimeError as error:
            response = await general_exception_handler(
                Request({"type": "http", "method": "GET", "path": "/", "headers": []}), error
            )
    finally:
        await adapter.stop()
        root.handlers = original_handlers
        root.setLevel(original_level)
        for name, level in noisy_levels.items():
            logging.getLogger(name).setLevel(level)
        structlog.configure(**original_structlog)
        logging_config._configured = original_configured
    output = capsys.readouterr().out
    assert response.status_code == 500
    assert SENTINEL not in response.body.decode()
    assert "Unhandled exception" in output
    assert SENTINEL not in output


@pytest.mark.asyncio
async def test_managed_span_does_not_export_gateway_exception():
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    from opentelemetry.trace import StatusCode

    from waxprep.errors.taxonomy import DependencyUnavailableError
    from waxprep.observability.telemetry import Telemetry

    def handler(request):
        raise httpx.ReadError(SENTINEL, request=request)

    adapter = GatewayModelAdapter(
        base_url="https://gateway.example",
        model="model",
        api_key=SecretStr("synthetic-key"),
        transport=httpx.MockTransport(handler),
    )
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    telemetry = Telemetry()
    telemetry.state.active = True
    telemetry.state.tracer_provider = provider
    await adapter.start()
    try:
        with pytest.raises(DependencyUnavailableError):
            with telemetry.span("gateway"):
                await adapter.generate_text(
                    ModelTextGenerationRequest(system_instructions="i", input_text="x")
                )
        span = exporter.get_finished_spans()[0]
        assert span.status.status_code is StatusCode.ERROR
        assert span.status.description is None
        assert not span.events
    finally:
        await adapter.stop()
        provider.shutdown()

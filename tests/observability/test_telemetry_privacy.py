"""Regression: managed spans do not automatically export exception details."""

import asyncio
from typing import ClassVar

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from waxprep.middleware.observability import ObservabilityMiddleware
from waxprep.observability.telemetry import Telemetry

pytestmark = pytest.mark.unit
SENTINEL = "SYNTHETIC_PRIVATE_TELEMETRY_SENTINEL"


def _telemetry_and_exporter():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    telemetry = Telemetry()
    telemetry.state.active = True
    telemetry.state.tracer_provider = provider
    return telemetry, exporter, provider


def _assert_safe_error_span(exporter):
    spans = exporter.get_finished_spans()
    assert len(spans) == 1
    span = spans[0]
    assert span.status.status_code is StatusCode.ERROR
    assert span.status.description is None
    assert SENTINEL not in str([dict(event.attributes or {}) for event in span.events])
    assert not any(event.name == "exception" for event in span.events)


def test_exporter_never_receives_exception_detail():
    telemetry, exporter, provider = _telemetry_and_exporter()
    try:
        with pytest.raises(RuntimeError, match=SENTINEL):
            with telemetry.span("private.failure"):
                raise RuntimeError(SENTINEL)
        _assert_safe_error_span(exporter)
    finally:
        provider.shutdown()


def test_http_middleware_does_not_export_handler_exception(monkeypatch):
    telemetry, exporter, provider = _telemetry_and_exporter()
    monkeypatch.setattr("waxprep.middleware.observability.telemetry", telemetry)

    class Request:
        method = "GET"
        url = type("URL", (), {"path": "/"})()
        headers: ClassVar[dict[str, str]] = {}
        scope: ClassVar[dict[str, object]] = {}

    async def failing_handler(_request):  # noqa: RUF029
        raise RuntimeError(SENTINEL)

    try:
        with pytest.raises(RuntimeError, match=SENTINEL):
            asyncio.run(ObservabilityMiddleware(app=None).dispatch(Request(), failing_handler))
        _assert_safe_error_span(exporter)
    finally:
        provider.shutdown()


def test_status_recording_failure_does_not_mask_original_exception():
    from contextlib import contextmanager

    class BrokenSpan:
        def set_status(self, _status):
            raise RuntimeError("simulated telemetry failure")

    class FakeTracer:
        @contextmanager
        def start_as_current_span(self, _name, **kwargs):
            assert kwargs["record_exception"] is False
            assert kwargs["set_status_on_exception"] is False
            yield BrokenSpan()

    class FakeProvider:
        def get_tracer(self, _name):
            return FakeTracer()

    telemetry = Telemetry()
    telemetry.state.active = True
    telemetry.state.tracer_provider = FakeProvider()
    with pytest.raises(RuntimeError, match=SENTINEL):
        with telemetry.span("private.failure"):
            raise RuntimeError(SENTINEL)


def test_nested_managed_spans_preserve_parent_and_do_not_export_exception_details():
    telemetry, exporter, provider = _telemetry_and_exporter()
    error = RuntimeError(SENTINEL)
    try:
        with pytest.raises(RuntimeError) as caught:
            with telemetry.span("outer"):
                with telemetry.span("inner"):
                    raise error
        assert caught.value is error
        spans = {span.name: span for span in exporter.get_finished_spans()}
        assert set(spans) == {"outer", "inner"}
        assert spans["inner"].parent.span_id == spans["outer"].context.span_id
        for span in spans.values():
            assert span.status.status_code is StatusCode.ERROR
            assert span.status.description is None
            assert not any(event.name == "exception" for event in span.events)
    finally:
        provider.shutdown()


def test_third_party_child_span_retains_sdk_exception_defaults():
    telemetry, exporter, provider = _telemetry_and_exporter()
    try:
        with pytest.raises(RuntimeError, match=SENTINEL):
            with telemetry.span("managed"):
                with provider.get_tracer("external").start_as_current_span("external"):
                    raise RuntimeError(SENTINEL)
        spans = {span.name: span for span in exporter.get_finished_spans()}
        assert spans["managed"].status.description is None
        assert not any(event.name == "exception" for event in spans["managed"].events)
        assert SENTINEL in spans["external"].status.description
        assert any(
            event.name == "exception" and SENTINEL in str(event.attributes)
            for event in spans["external"].events
        )
    finally:
        provider.shutdown()


def test_cancellation_propagates_without_changing_sdk_default_status():
    telemetry, exporter, provider = _telemetry_and_exporter()
    error = asyncio.CancelledError(SENTINEL)
    try:
        with pytest.raises(asyncio.CancelledError) as caught:
            with telemetry.span("cancelled"):
                raise error
        assert caught.value is error
        span = exporter.get_finished_spans()[0]
        assert span.status.status_code is StatusCode.UNSET
        assert not span.events
    finally:
        provider.shutdown()


def test_successful_and_noop_spans_keep_existing_semantics():
    telemetry, exporter, provider = _telemetry_and_exporter()
    try:
        with telemetry.span("success", {"safe.key": "value"}) as span:
            assert span is not None
        result = exporter.get_finished_spans()[0]
        assert result.status.status_code is StatusCode.UNSET
        assert result.attributes["safe.key"] == "value"
        telemetry.state.active = False
        error = RuntimeError(SENTINEL)
        with pytest.raises(RuntimeError) as caught:
            with telemetry.span("disabled") as noop:
                assert noop is None
                raise error
        assert caught.value is error
        assert len(exporter.get_finished_spans()) == 1
    finally:
        provider.shutdown()


def test_explicit_ok_status_takes_precedence_over_error_status():
    telemetry, exporter, provider = _telemetry_and_exporter()
    try:
        with pytest.raises(RuntimeError, match=SENTINEL):
            with telemetry.span("caller-status") as span:
                span.set_status(StatusCode.OK)
                raise RuntimeError(SENTINEL)
        result = exporter.get_finished_spans()[0]
        assert result.status.status_code is StatusCode.OK
        assert result.status.description is None
        assert not result.events
    finally:
        provider.shutdown()


def test_handled_http_500_does_not_set_error_status(monkeypatch):
    from starlette.responses import Response

    telemetry, exporter, provider = _telemetry_and_exporter()
    monkeypatch.setattr("waxprep.middleware.observability.telemetry", telemetry)

    class Request:
        method = "GET"
        url = type("URL", (), {"path": "/"})()
        headers: ClassVar[dict[str, str]] = {}
        scope: ClassVar[dict[str, object]] = {}

    async def handled_handler(_request):  # noqa: RUF029
        return Response(status_code=500)

    try:
        response = asyncio.run(
            ObservabilityMiddleware(app=None).dispatch(Request(), handled_handler)
        )
        assert response.status_code == 500
        span = exporter.get_finished_spans()[0]
        assert span.status.status_code is StatusCode.UNSET
        assert span.attributes["http.response.status_class"] == "5xx"
    finally:
        provider.shutdown()

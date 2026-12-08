"""Operational warnings never include arbitrary exception or ambient context data."""

import asyncio
import io
import json
import logging
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
import structlog
from starlette.applications import Starlette
from starlette.responses import Response
from starlette.testclient import TestClient

import waxprep.middleware.observability as module
import waxprep.observability.logging as logging_config
from waxprep.observability.logging import configure_logging

pytestmark = pytest.mark.unit
SECRET = "SYNTHETIC_PRIVATE_EXCEPTION_SECRET"  # noqa: S105 - synthetic marker
CONTEXT = "SYNTHETIC_PRIVATE_AMBIENT_CONTEXT"
CASES = {
    "start": "observability_span_start_failed",
    "bind": "observability_context_bind_failed",
    "annotate": "observability_span_failed",
    "record": "observability_metric_failed",
    "cleanup": "observability_span_cleanup_failed",
    "unbind": "observability_context_unbind_failed",
}


@pytest.fixture
def configured_logging():
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    config = structlog.get_config().copy()
    was_configured = logging_config._configured
    original_context = structlog.contextvars.get_contextvars()
    original_bind = structlog.contextvars.bind_contextvars
    noisy = {
        name: logging.getLogger(name).level for name in ("uvicorn.access", "httpx", "httpcore")
    }
    configure_logging(json_output=True)
    stream = io.StringIO()
    root.handlers[0].setStream(stream)
    try:
        yield stream
    finally:
        root.handlers = handlers
        root.setLevel(level)
        for name, value in noisy.items():
            logging.getLogger(name).setLevel(value)
        structlog.configure(**config)
        structlog.contextvars.clear_contextvars()
        original_bind(**original_context)
        logging_config._configured = was_configured


def fail(*_args, **_kwargs):
    try:
        raise ValueError(SECRET)
    except ValueError as inner:
        raise RuntimeError("outer_failure") from inner


class Span:
    def set_attribute(self, *_args):
        pass


def install_failure(monkeypatch, case, failure=fail):
    span = Span()

    @contextmanager
    def span_context(*_args, **_kwargs):
        try:
            yield span
        finally:
            if case == "cleanup":
                failure()

    monkeypatch.setattr(
        module.telemetry, "extract_context", failure if case == "start" else lambda *_: None
    )
    monkeypatch.setattr(module.telemetry, "span", span_context)
    monkeypatch.setattr(
        module.telemetry,
        "current_ids",
        lambda: {"trace_id": "synthetic"} if case in ("bind", "unbind") else {},
    )
    if case == "annotate":
        monkeypatch.setattr(span, "set_attribute", failure)
    if case == "record":
        monkeypatch.setattr(module.metrics, "record_request", failure)
    if case == "bind":
        monkeypatch.setattr(module.structlog.contextvars, "bind_contextvars", failure)
    if case == "unbind":
        monkeypatch.setattr(module.structlog.contextvars, "unbind_contextvars", failure)


def assert_safe(stream, event):
    output = stream.getvalue()
    assert SECRET not in output
    assert CONTEXT not in output
    assert "outer_failure" not in output
    assert "Traceback" not in output
    records = [json.loads(line) for line in output.splitlines() if line.strip()]
    record = next(record for record in records if record.get("event") == event)
    assert record["reason"] == "telemetry_operation_failed"
    assert record["level"] == "warning"
    assert not ({"exception", "exc_info", "stack"} & record.keys())


@pytest.mark.parametrize("case", CASES)
def test_failures_preserve_response_and_minimize_logging(
    monkeypatch, capsys, configured_logging, case
):
    structlog.contextvars.bind_contextvars(arbitrary_private=CONTEXT)
    install_failure(monkeypatch, case)
    request = SimpleNamespace(method="GET", headers={}, url=SimpleNamespace(path="/"), scope={})

    async def respond(_request):  # noqa: RUF029
        return Response(status_code=200)

    response = asyncio.run(module.ObservabilityMiddleware(app=None).dispatch(request, respond))
    assert response.status_code == 200
    assert_safe(configured_logging, CASES[case])


def test_real_asgi_request_remains_healthy(monkeypatch, capsys, configured_logging):
    structlog.contextvars.bind_contextvars(arbitrary_private=CONTEXT)
    install_failure(monkeypatch, "record")
    app = Starlette()
    app.add_middleware(module.ObservabilityMiddleware)

    async def ok(_request):  # noqa: RUF029
        return Response("ok")

    app.add_route("/ok", ok)
    with TestClient(app) as client:
        response = client.get("/ok")
    assert response.status_code == 200
    assert response.text == "ok"
    assert_safe(configured_logging, CASES["record"])


@pytest.mark.parametrize("kind", ["error", "cancellation"])
def test_request_failure_and_cancellation_survive_cleanup_failure(
    monkeypatch, capsys, configured_logging, kind
):
    structlog.contextvars.bind_contextvars(arbitrary_private=CONTEXT)
    install_failure(monkeypatch, "cleanup")
    request = SimpleNamespace(method="GET", headers={}, url=SimpleNamespace(path="/"), scope={})
    error = RuntimeError(SECRET) if kind == "error" else asyncio.CancelledError(SECRET)

    async def respond(_request):  # noqa: RUF029
        raise error

    with pytest.raises(type(error)) as caught:
        asyncio.run(module.ObservabilityMiddleware(app=None).dispatch(request, respond))
    assert caught.value is error
    assert_safe(configured_logging, CASES["cleanup"])


@pytest.mark.parametrize("case", CASES)
def test_telemetry_cancellation_is_not_swallowed(monkeypatch, configured_logging, case):
    cancelled = asyncio.CancelledError(SECRET)

    def cancel(*_args, **_kwargs):
        raise cancelled

    install_failure(monkeypatch, case, cancel)
    request = SimpleNamespace(method="GET", headers={}, url=SimpleNamespace(path="/"), scope={})

    async def respond(_request):  # noqa: RUF029
        return Response(status_code=200)

    with pytest.raises(asyncio.CancelledError) as caught:
        asyncio.run(module.ObservabilityMiddleware(app=None).dispatch(request, respond))
    assert caught.value is cancelled
    assert SECRET not in configured_logging.getvalue()

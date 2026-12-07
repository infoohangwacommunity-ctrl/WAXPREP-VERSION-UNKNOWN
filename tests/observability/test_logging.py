"""Stage 13 — logging contract, correlation, and redaction tests."""

import json
import logging

import pytest
import structlog

from waxprep.observability import logging as logging_module
from waxprep.observability.logging import configure_logging, is_configured

pytestmark = pytest.mark.unit

SENTINEL = "SENTINEL-log-secret-4b2e"


@pytest.fixture(autouse=True)
def _restore_logging():
    """Each test configures logging itself; restore defaults afterwards."""
    yield
    structlog.reset_defaults()
    logging_module._configured = False


def _capture(capsys, *, level="INFO", json_output=True):
    configure_logging(level=level, json_output=json_output, environment="test")
    structlog.get_logger().info("probe_event", port=8000)
    return capsys.readouterr().out


class TestLoggingContract:
    def test_emits_valid_json_with_required_fields(self, capsys):
        out = _capture(capsys)
        line = next(line for line in out.splitlines() if "probe_event" in line)
        payload = json.loads(line)
        for field in (
            "timestamp",
            "level",
            "event",
            "service.name",
            "service.version",
            "deployment.environment",
        ):
            assert field in payload, f"missing required field {field}"
        assert payload["event"] == "probe_event"
        assert payload["port"] == 8000

    def test_timestamp_is_utc_iso8601(self, capsys):
        out = _capture(capsys)
        payload = json.loads(next(line for line in out.splitlines() if "probe_event" in line))
        assert payload["timestamp"].endswith("Z")

    def test_level_is_reflected(self, capsys):
        configure_logging(level="DEBUG", json_output=True)
        structlog.get_logger().warning("warn_event", port=1)
        out = capsys.readouterr().out
        payload = json.loads(next(line for line in out.splitlines() if "warn_event" in line))
        assert payload["level"] == "warning"

    def test_level_filtering_suppresses_below_threshold(self, capsys):
        configure_logging(level="ERROR", json_output=True)
        structlog.get_logger().debug("debug_event")
        structlog.get_logger().info("info_event")
        out = capsys.readouterr().out
        assert "debug_event" not in out
        assert "info_event" not in out

    def test_console_renderer_used_when_json_disabled(self, capsys):
        out = _capture(capsys, json_output=False)
        assert "probe_event" in out
        with pytest.raises(json.JSONDecodeError):
            json.loads(next(line for line in out.splitlines() if "probe_event" in line))

    def test_repeated_configure_does_not_duplicate_events(self, capsys):
        """App factories and reloads call configure repeatedly in tests."""
        configure_logging(level="INFO", json_output=True)
        configure_logging(level="INFO", json_output=True)
        configure_logging(level="INFO", json_output=True)
        structlog.get_logger().info("once_only")
        out = capsys.readouterr().out
        assert out.count("once_only") == 1

    def test_is_configured_flag(self):
        assert is_configured() is False
        configure_logging(level="INFO")
        assert is_configured() is True


class TestLoggingRedaction:
    @pytest.mark.parametrize("json_output", [True, False])
    @pytest.mark.parametrize("scheme", ["Bearer", "Basic"])
    def test_truncated_auth_token_is_redacted_from_stdlib_and_structlog(
        self, capsys, json_output, scheme
    ):
        configure_logging(level="INFO", json_output=json_output)
        credential = "SYNTHETICSECRET" * 3
        prefix = "x" * (8192 - len(scheme) - 2 - 5) + " "
        value = prefix + scheme + " " + credential
        structlog.get_logger().info("token_probe", detail=value)
        logging.getLogger("third.party").error("%s", value)
        out = capsys.readouterr().out
        assert "SYNTH" not in out
        assert out.count("x" * 100) >= 2

    @pytest.mark.parametrize("json_output", [True, False])
    def test_truncated_url_credential_is_redacted_from_logs(self, capsys, json_output):
        configure_logging(level="INFO", json_output=json_output)
        authority = "postgresql://user:"
        prefix = "x " * 4000
        credential = "SYNTHETICSECRET" * 30
        value = prefix + authority + credential + "@example.invalid/db"
        structlog.get_logger().info("url_probe", detail=value)
        logging.getLogger("third.party").error("%s", value)
        out = capsys.readouterr().out
        assert "SYNTHETICSECRET" not in out
        assert out.count("x " * 100) >= 2

    @pytest.mark.parametrize("json_output", [True, False])
    @pytest.mark.parametrize("kind", ["exception", "stack"])
    def test_truncated_auth_in_exception_and_stack_output(self, capsys, json_output, kind):
        configure_logging(level="INFO", json_output=json_output)
        # Exception formatting adds a traceback and class name, so locate the
        # credential well inside the bound and keep its remainder beyond it.
        value = "x" * 7900 + " Bearer " + "SYNTHETICSECRET" * 40
        if kind == "exception":
            try:
                raise RuntimeError(value)
            except RuntimeError:
                logging.getLogger("third.party").exception("exception_probe")
                structlog.get_logger().exception("structured_exception_probe")
        else:
            record = logging.LogRecord(
                "third.party",
                logging.ERROR,
                __file__,
                1,
                "stack_probe",
                (),
                None,
                sinfo=value,
            )
            logging.getLogger("third.party").handle(record)
            structlog.get_logger().error("structured_stack_probe", stack=value)
        out = capsys.readouterr().out
        assert "SYNTHETICSECRET" not in out
        assert "probe" in out

    @pytest.mark.parametrize("json_output", [True, False])
    def test_incomplete_oversized_pem_is_redacted_before_output(self, capsys, json_output):
        configure_logging(level="INFO", json_output=json_output)
        value = f"-----BEGIN PRIVATE KEY-----\n{SENTINEL}\n" + "A" * 9000
        structlog.get_logger().info("pem_probe", detail=value)
        logging.getLogger("third.party").error("failure %s", value)
        out = capsys.readouterr().out
        assert SENTINEL not in out
        assert out.count("[REDACTED]") >= 2

    @pytest.mark.parametrize("json_output", [True, False])
    def test_oversized_pem_in_exception_is_redacted(self, capsys, json_output):
        configure_logging(level="INFO", json_output=json_output)
        pem = (
            f"-----BEGIN PRIVATE KEY-----\n{SENTINEL}\n"
            + "A" * 9000
            + "\n-----END PRIVATE KEY-----"
        )
        try:
            raise RuntimeError(pem)
        except RuntimeError:
            logging.getLogger("third.party").exception("provider failure")
        out = capsys.readouterr().out
        assert SENTINEL not in out
        assert "[REDACTED]" in out
        assert "RuntimeError" in out

    def test_json_stdlib_record_preserves_and_redacts_exception_and_stack(self, capsys):
        configure_logging(level="INFO", json_output=True)
        try:
            raise RuntimeError(f"token={SENTINEL}")
        except RuntimeError:
            logging.getLogger("third.party").error(
                json.dumps({"event": "json_probe", "password": SENTINEL}),
                exc_info=True,
                stack_info=True,
            )
        out = capsys.readouterr().out
        payload = json.loads(next(line for line in out.splitlines() if "json_probe" in line))
        assert SENTINEL not in out
        assert payload["password"].startswith("[REDACTED]")
        assert "RuntimeError" in payload["exception"]
        assert "[REDACTED]" in payload["exception"]
        assert "Stack" in payload["stack"]

    def test_stdlib_log_record_is_redacted_before_root_handler_output(self, capsys):
        configure_logging(level="INFO", json_output=True)
        logging.getLogger("third.party").error("Authorization: Token %s", SENTINEL)
        out = capsys.readouterr().out
        assert SENTINEL not in out
        assert "[REDACTED]" in out

    def test_stdlib_exception_traceback_is_redacted_before_output(self, capsys):
        configure_logging(level="INFO", json_output=True)
        try:
            raise RuntimeError(f"Authorization: Token {SENTINEL}")
        except RuntimeError:
            logging.getLogger("third.party").exception("provider failure")
        out = capsys.readouterr().out
        assert SENTINEL not in out
        assert "RuntimeError" in out
        assert "[REDACTED]" in out

    def test_sensitive_field_value_never_reaches_output(self, capsys):
        configure_logging(level="INFO", json_output=True)
        structlog.get_logger().info("auth_probe", password=SENTINEL)
        out = capsys.readouterr().out
        assert SENTINEL not in out
        assert "[REDACTED]" in out

    def test_secret_embedded_in_message_is_scrubbed(self, capsys):
        configure_logging(level="INFO", json_output=True)
        structlog.get_logger().info("call_failed", reason=f"api_key={SENTINEL}")
        assert SENTINEL not in capsys.readouterr().out

    def test_nested_payload_is_scrubbed(self, capsys):
        configure_logging(level="INFO", json_output=True)
        structlog.get_logger().info("nested", config={"client_secret": SENTINEL})
        assert SENTINEL not in capsys.readouterr().out

    def test_exception_traceback_is_scrubbed_but_preserved(self, capsys):
        """Internally useful stack detail survives; the credential does not."""
        configure_logging(level="INFO", json_output=True)
        try:
            raise RuntimeError(f"token={SENTINEL}")
        except RuntimeError:
            structlog.get_logger().exception("boom")
        out = capsys.readouterr().out
        assert SENTINEL not in out
        assert "RuntimeError" in out, "exception type must remain for diagnosis"


class TestCorrelation:
    def test_request_id_binds_into_events(self, capsys):
        configure_logging(level="INFO", json_output=True)
        structlog.contextvars.bind_contextvars(request_id="req-abc")
        try:
            structlog.get_logger().info("in_request")
        finally:
            structlog.contextvars.clear_contextvars()
        payload = json.loads(
            next(line for line in capsys.readouterr().out.splitlines() if "in_request" in line)
        )
        assert payload["request_id"] == "req-abc"

    def test_context_is_cleared_between_requests(self, capsys):
        configure_logging(level="INFO", json_output=True)
        structlog.contextvars.clear_contextvars()
        structlog.get_logger().info("no_context")
        payload = json.loads(
            next(line for line in capsys.readouterr().out.splitlines() if "no_context" in line)
        )
        assert "request_id" not in payload

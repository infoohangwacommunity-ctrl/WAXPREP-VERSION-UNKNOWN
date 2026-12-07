from __future__ import annotations

import logging

import pytest

from waxprep.observability.logging import _RedactingLogRecordFilter


def test_redaction_filter_handles_malformed_format_and_stack_info() -> None:
    record = logging.LogRecord("test", logging.INFO, __file__, 1, "wrong %s %s", ("one",), None)
    record.stack_info = "stack trace"
    assert _RedactingLogRecordFilter().filter(record)
    assert "wrong %s %s" in record.msg
    assert "stack trace" in record.msg
    assert record.stack_info is None
    assert record.args == ()


@pytest.mark.parametrize(
    "message",
    [
        "headers: {'Authorization': 'Token REALLYSECRETVALUE123'}",
        "Cookie: session=REALLYSECRETVALUE123; another=SECRET987654",
        'Authorization: Digest username="bob", response="REALLYSECRETVALUE123"',
        '{"set-cookie": "session=REALLYSECRETVALUE123"}',
    ],
)
def test_sensitive_header_values_do_not_escape_stdlib_logging(message: str) -> None:
    record = logging.LogRecord("test", logging.ERROR, __file__, 1, message, (), None)
    assert _RedactingLogRecordFilter().filter(record)
    assert "REALLYSECRETVALUE123" not in record.getMessage()
    assert "SECRET987654" not in record.getMessage()
    assert "[REDACTED]" in record.getMessage()


@pytest.mark.parametrize("message", ["authorization: Bearer abc123456", "long " + "x" * 12000])
def test_json_events_remain_valid_after_redaction(message: str) -> None:
    import json

    record = logging.LogRecord(
        "test",
        logging.INFO,
        __file__,
        1,
        json.dumps({"event": message, "password": "hiddensentinel"}),
        (),
        None,
    )
    assert _RedactingLogRecordFilter().filter(record)
    event = json.loads(record.getMessage())
    assert "hiddensentinel" not in record.getMessage()
    assert "abc123456" not in record.getMessage()
    assert isinstance(event["event"], str)


def test_structured_stdlib_log_arguments_are_redacted_before_formatting() -> None:
    record = logging.LogRecord(
        "test",
        logging.INFO,
        __file__,
        1,
        "headers=%s",
        (
            {
                "password": "hiddensentinel",
                "authorization": "opaque-secret",
                "cookie": "cookie-secret",
            },
        ),
        None,
    )
    assert _RedactingLogRecordFilter().filter(record)
    assert "hiddensentinel" not in record.getMessage()
    assert "opaque-secret" not in record.getMessage()
    assert "cookie-secret" not in record.getMessage()


def test_quoted_password_in_preformatted_message_is_redacted() -> None:
    record = logging.LogRecord(
        "test", logging.INFO, __file__, 1, "headers: {'password': 'hiddensentinel'}", (), None
    )
    assert _RedactingLogRecordFilter().filter(record)
    assert "hiddensentinel" not in record.getMessage()

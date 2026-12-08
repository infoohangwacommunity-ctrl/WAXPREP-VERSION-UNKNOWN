"""Synthetic regression cases for quoted assignments, not a general DLP claim."""

import logging

import pytest
import structlog

from waxprep.observability import logging as logging_module
from waxprep.observability.logging import configure_logging
from waxprep.secrets.redaction import redact_text

SENTINEL = "SYNTHETIC_TAIL_42"


@pytest.fixture(autouse=True)
def restore_logging():
    yield
    structlog.reset_defaults()
    logging_module._configured = False


@pytest.mark.parametrize("field", ["password", "api_key", "authorization", "cookie"])
@pytest.mark.parametrize("quote", ['"', "'"])
@pytest.mark.parametrize("closed", [True, False])
def test_escaped_or_unclosed_quoted_values_do_not_leak(field, quote, closed):
    # The escaped quote is part of the value, not the closing delimiter.
    value = f"{field}={quote}abc\\{quote}{SENTINEL}" + (quote if closed else "")
    assert SENTINEL not in redact_text(value)


@pytest.mark.parametrize("json_output", [True, False])
def test_real_log_sinks_scrub_quoted_value(capsys, json_output):
    configure_logging(json_output=json_output)
    value = f'password="abc\\"{SENTINEL}"'
    logging.getLogger("third.party").error("failure: " + value)
    structlog.get_logger().error("probe", detail=value)
    assert SENTINEL not in capsys.readouterr().out


@pytest.mark.parametrize("field", ["password", "api_key", "authorization", "cookie"])
@pytest.mark.parametrize("quote", ['"', "'"])
def test_unclosed_value_and_bounded_string_do_not_leak(field, quote):
    text = f"{field}={quote}{SENTINEL}" + "A" * 9000
    assert SENTINEL not in redact_text(text)


def test_complete_quoted_assignment_keeps_following_safe_text():
    assert redact_text('password="abc\\"def" safe=visible') == ("password=[REDACTED] safe=visible")


@pytest.mark.parametrize("field", ["password", "api_key", "authorization", "cookie"])
@pytest.mark.parametrize("slashes", [1, 3, 5])
def test_odd_backslashes_escape_the_quote(field, slashes):
    value = f'{field}="before' + "\\" * slashes + f'"{SENTINEL}" after=safe'
    output = redact_text(value)
    assert SENTINEL not in output
    assert "after=safe" in output


@pytest.mark.parametrize("field", ["password", "api_key", "authorization", "cookie"])
@pytest.mark.parametrize("slashes", [0, 2, 4])
def test_even_backslashes_allow_a_real_closing_quote(field, slashes):
    value = f'{field}="secret' + "\\" * slashes + '" after=safe'
    output = redact_text(value)
    assert "secret" not in output
    assert "after=safe" in output


@pytest.mark.parametrize("field", ["password", "api_key", "authorization", "cookie"])
def test_incomplete_trailing_escape_is_conservatively_consumed(field):
    assert redact_text(f'{field}="{SENTINEL}\\') == f"{field}=[REDACTED]"


def test_nested_escaped_assignments_are_consumed_with_outer_value():
    value = f'password="nested token=\\"{SENTINEL}\\"" after=safe'
    assert redact_text(value) == "password=[REDACTED] after=safe"


def test_unicode_escape_is_part_of_quoted_value_not_a_delimiter():
    value = f'password="before\\u0022{SENTINEL}" after=safe'
    assert redact_text(value) == "password=[REDACTED] after=safe"


def test_plain_benign_text_is_preserved():
    value = 'User says "hello" and path C:\\tools; state=ready'
    assert redact_text(value) == value


def test_password_assignment_is_idempotent():
    value = f'password="x\\"{SENTINEL}" after=safe'
    once = redact_text(value)
    assert redact_text(once) == once


def test_header_repeated_pass_is_conservative_not_idempotent():
    value = f'authorization="x\\"{SENTINEL}" after=safe'
    once = redact_text(value)
    assert once == "authorization=[REDACTED] after=safe"
    assert redact_text(once) == "authorization=[REDACTED]"


@pytest.mark.parametrize("json_output", [True, False])
@pytest.mark.parametrize("kind", ["exception", "stack"])
def test_quoted_value_in_exception_and_stack_sinks(capsys, json_output, kind):
    configure_logging(json_output=json_output)
    value = f'password="x\\"{SENTINEL}"'
    if kind == "exception":
        try:
            raise RuntimeError(value)
        except RuntimeError:
            logging.getLogger("third.party").exception("exception_probe")
            structlog.get_logger().exception("structured_exception_probe")
    else:
        record = logging.LogRecord(
            "third.party", logging.ERROR, __file__, 1, "stack_probe", (), None, sinfo=value
        )
        logging.getLogger("third.party").handle(record)
        structlog.get_logger().error("structured_stack_probe", stack=value)
    output = capsys.readouterr().out
    assert SENTINEL not in output
    assert "exception_probe" in output or "stack_probe" in output
    assert output.count("[REDACTED]") >= 2

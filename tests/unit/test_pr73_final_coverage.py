from __future__ import annotations

import logging

from waxprep.observability.logging import _RedactingLogRecordFilter


def test_malformed_log_and_stack_are_scrubbed_before_they_reach_a_handler() -> None:
    # Malformed interpolation must not leave unrendered arguments or stack
    # secrets available to a downstream logging handler.
    record = logging.LogRecord(
        "test", logging.ERROR, __file__, 1, "token=message_secret %s %s", ("argument_secret",), None
    )
    record.stack_info = "stack: password=stack_secret"

    assert _RedactingLogRecordFilter().filter(record)
    rendered = logging.Formatter("%(message)s").format(record)
    assert "message_secret" not in rendered
    assert "argument_secret" not in rendered
    assert "stack_secret" not in rendered
    assert "stack:" in rendered
    assert rendered.count("[REDACTED]") == 2
    assert record.args == ()
    assert record.stack_info is None

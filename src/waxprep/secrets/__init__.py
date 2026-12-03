"""Secret-handling and output-redaction primitives.

Pure package: standard library only, no vendor SDKs. Vendor secret stores are
wired in outer layers. The redaction helpers do not intercept every output path:
the structured-logging processor is their active integration, while trace
attributes and HTTP errors rely on bounded labels and explicit safe-message
contracts. Callers must apply redaction before sending arbitrary values to any
other external sink; this package is not a global output filter.
"""

from waxprep.secrets.redaction import (
    REDACTED,
    SENSITIVE_KEYS,
    is_sensitive_key,
    redact,
    redact_text,
)

__all__ = [
    "REDACTED",
    "SENSITIVE_KEYS",
    "is_sensitive_key",
    "redact",
    "redact_text",
]

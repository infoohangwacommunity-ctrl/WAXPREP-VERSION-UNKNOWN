"""
Output redaction

Defence-in-depth helpers for scrubbing structured values and strings before
external output. The active integration is the structured-logging processor;
this module does not automatically intercept trace attributes, metric labels,
HTTP responses or every diagnostic path. Those surfaces have separate bounded
label and safe-message contracts, and callers must explicitly apply redaction
before sending arbitrary values to another sink.

Layer order (each layer catches what the previous one missed):
1. Sensitive *key* names are replaced wholesale (``password``, ``api_key``...).
2. Structural secrets inside strings are replaced by shape:
   bearer tokens, ``user:pass@`` URL segments, ``KEY=value`` assignments,
   PEM blocks, and well-known provider token prefixes.
3. Containers are walked recursively with a depth and size budget, so a
   pathological payload cannot hang the process or blow the stack.

Deliberate non-goals:
- This is not a secret *policy*. It must never be the only control; callers are
  still expected not to put secrets into events in the first place.
- Replacement is by marker, never by a partially masked value. A partial mask of
  a short secret can still leak most of it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from itertools import islice
from typing import Any, Final

REDACTED: Final[str] = "[REDACTED]"

# Exact key names (lowercased) whose values are always replaced.
SENSITIVE_KEYS: Final[frozenset[str]] = frozenset({
    "password",
    "passwd",
    "passphrase",
    "secret",
    "client_secret",
    "secret_key",
    "private_key",
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "auth_token",
    "token",
    "authorization",
    "cookie",
    "set-cookie",
    "session",
    "session_id",
    "credential",
    "credentials",
    "dsn",
    "database_url",
    "connection_string",
})

# Substrings that mark a key as sensitive (e.g. ``x-api-key``, ``db_password``).
_SENSITIVE_KEY_FRAGMENTS: Final[tuple[str, ...]] = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "private_key",
    "credential",
)

# Bounded traversal so adversarial payloads cannot hang or overflow the stack.
MAX_DEPTH: Final[int] = 6
MAX_ITEMS: Final[int] = 100
_MAX_STRING: Final[int] = 8192

# A closing marker can be missing or lie beyond the string-size limit. Once a
# private-key header appears, consume the rest of the bounded string unless a
# closing marker is found; an incomplete block must never expose its body.
_PEM_BLOCK = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)",
    re.DOTALL,
)
# Scrub even a one-character visible credential: truncation can cut a long
# credential before it reaches a conventional minimum token length.
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._\-+/=]+")
# Quoted values may contain backslash-escaped delimiters or be truncated.
# Consume through a real closing delimiter or the end of the bounded string;
# atomic groups avoid backtracking within an unterminated quoted value.
# Unquoted sensitive headers are consumed to the end of the line.
_SENSITIVE_HEADER = re.compile(
    r"(?i)(\b(?:authorization|cookie|set-cookie)[\"']?\s*[:=]\s*)"
    r"(?:'(?>(?:\\[\s\S]|[^'\\])*)\\?'?|\"(?>(?:\\[\s\S]|[^\"\\])*)\\?\"?|[^\r\n}]*)"
)
_URL_CREDENTIALS = re.compile(r"(?P<scheme>[a-zA-Z][a-zA-Z0-9+.\-]*://)[^/\s:@]+:[^/\s@]+@")
# A truncated URL may not yet expose its @ delimiter. Treat an unfinished
# authority containing a colon as sensitive, even if it could be a host:port.
_TRUNCATED_URL_AUTHORITY = re.compile(
    r"(?P<scheme>[a-zA-Z][a-zA-Z0-9+.\-]*://)[^/\s:@]+:[^/\s@]*\Z"
)
_KEY_VALUE = re.compile(
    r"(?i)\b([a-z0-9_.\-]*(?:password|passwd|secret|token|api[_\-]?key|private[_\-]?key)"
    r"[a-z0-9_.\-]*)[\"']?\s*[:=]\s*"
    r"(\"(?>(?:\\[\s\S]|[^\"\\])*)\\?\"?|'(?>(?:\\[\s\S]|[^'\\])*)\\?'?|[^\s,;&\"']+)"
)
# Well-known provider token shapes. Matched by prefix, not by full validation.
_PROVIDER_TOKENS = re.compile(
    r"\b(?:"
    r"gh[pousr]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|sk-[A-Za-z0-9]{20,}"
    r"|xox[abposr]-[A-Za-z0-9\-]{10,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|AIza[0-9A-Za-z\-_]{35}"
    r"|eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"
    r")\b"
)


def is_sensitive_key(key: object) -> bool:
    """Return True when ``key`` names a value that must never be emitted.

    Separators are normalised so ``x-api-key``, ``x_api_key`` and ``X Api Key``
    are all recognised. Header names use hyphens while config uses underscores,
    and missing one spelling silently leaks the value.
    """
    if not isinstance(key, str):
        return False
    lowered = key.strip().lower()
    if lowered in SENSITIVE_KEYS:
        return True
    normalized = lowered.replace("-", "_").replace(" ", "_")
    if normalized in SENSITIVE_KEYS:
        return True
    return any(fragment in normalized for fragment in _SENSITIVE_KEY_FRAGMENTS)


def redact_text(value: str) -> str:
    """Replace structural secrets inside a single string.

    Order matters: PEM blocks are removed before key/value matching so that a
    multiline key body is not partially rewritten.
    """
    if not value:
        return value
    text = value[:_MAX_STRING]
    if len(value) > _MAX_STRING and "://" in text:
        text = _TRUNCATED_URL_AUTHORITY.sub(lambda m: f"{m.group('scheme')}{REDACTED}", text)
    text = _PEM_BLOCK.sub(REDACTED, text)
    text = _BEARER.sub(lambda m: f"{m.group(1)} {REDACTED}", text)
    text = _SENSITIVE_HEADER.sub(lambda m: f"{m.group(1)}{REDACTED}", text)
    text = _URL_CREDENTIALS.sub(lambda m: f"{m.group('scheme')}{REDACTED}@", text)
    text = _KEY_VALUE.sub(lambda m: f"{m.group(1)}={REDACTED}", text)
    return _PROVIDER_TOKENS.sub(REDACTED, text)


def redact(value: Any, *, _depth: int = 0) -> Any:
    """Recursively return a copy of ``value`` with secrets replaced.

    Mapping keys are preserved (they are field names, not secrets) but their
    values are replaced when the key looks sensitive. Sequences are truncated to
    ``MAX_ITEMS`` and traversal stops at ``MAX_DEPTH``.
    """
    if _depth > MAX_DEPTH:
        return REDACTED
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, bytes):
        return REDACTED
    if isinstance(value, Mapping):
        scrubbed: dict[Any, Any] = {}
        for key, item in islice(value.items(), MAX_ITEMS):
            safe_key = redact_text(key) if isinstance(key, str) else key
            scrubbed[safe_key] = (
                REDACTED if is_sensitive_key(key) else redact(item, _depth=_depth + 1)
            )
        return scrubbed
    if isinstance(value, (list, tuple, set, frozenset)):
        items = list(islice(iter(value), MAX_ITEMS))
        scrubbed_items = [redact(item, _depth=_depth + 1) for item in items]
        return scrubbed_items if not isinstance(value, tuple) else tuple(scrubbed_items)
    # Unknown object: its repr may embed credentials, so do not leak it.
    return redact_text(repr(value))

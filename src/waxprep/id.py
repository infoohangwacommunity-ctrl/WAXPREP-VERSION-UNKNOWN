"""Generate opaque UUID identifiers for internal entities.

``generate_id`` returns UUIDv7 strings when the optional ``uuid7`` package is
available, providing time-ordered values; if that import is unavailable, it
falls back to UUIDv4. Both outputs are standard UUID strings with no embedded
student or business meaning. This helper does not attach identifiers to HTTP
requests; request correlation IDs and tracing identifiers have separate owners.

Example::

    from waxprep.id import generate_id
    entity_id = generate_id()
"""

from __future__ import annotations

from uuid import UUID


def _fallback_uuid7() -> UUID:
    """Return a UUIDv4 when the optional UUIDv7 implementation is unavailable."""
    import uuid as _uuid_mod

    return _uuid_mod.uuid4()


try:
    from uuid7 import uuid7
except ImportError:
    uuid7 = _fallback_uuid7


def generate_id() -> str:
    """Return a standard UUID string (UUIDv7, or UUIDv4 fallback).

    The identifier carries no student data or business meaning. UUIDv7 values
    are time-sortable; the UUIDv4 fallback is not time-ordered.
    """
    return str(uuid7())


def is_valid_id(id_string: str) -> bool:
    """Return whether ``id_string`` can be parsed as a standard UUID."""
    try:
        UUID(id_string)
        return True
    except ValueError, TypeError, AttributeError:
        return False

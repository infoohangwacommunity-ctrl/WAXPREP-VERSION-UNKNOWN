"""Generate opaque UUIDv7 identifiers for internal entities.

WAX IDs are ordinary UUID strings with no semantic prefix or embedded user
information. Existing UUID versions remain accepted by the format validator so
persisted identifiers are not rejected after this change. Request correlation
and tracing identifiers have separate owners.
"""

from __future__ import annotations

from uuid import UUID, uuid7


def generate_id() -> str:
    """Return a standard-library UUIDv7 string for a new internal entity."""
    return str(uuid7())


def is_valid_id(id_string: object) -> bool:
    """Return whether ``id_string`` parses as a UUID, independent of version."""
    if not isinstance(id_string, str):
        return False
    try:
        UUID(id_string)
        return True
    except ValueError, TypeError, AttributeError:
        return False

"""Read-only, source-linked approved guidance for synthetic Stage 40 fixtures.

This module deliberately has no persistence, model, Teacher, CI, transport or
application wiring. It validates source-controlled catalogue data only.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Final

MAX_GUIDANCE_ITEMS: Final[int] = 4
MAX_GUIDANCE_CHARS: Final[int] = 800
MAX_CATALOGUE_BYTES: Final[int] = 32_768
_ALLOWED_ROLES: Final[frozenset[str]] = frozenset({"ci", "teacher"})


class CatalogueError(ValueError):
    """Catalogue content is invalid, untrusted or not source-verifiable."""


def _text(value: object, *, maximum: int) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= maximum


def load_approved_guidance(
    catalogue_path: Path,
    *,
    fixture_root: Path,
    role: str,
    max_items: int = MAX_GUIDANCE_ITEMS,
) -> tuple[str, ...]:
    """Return bounded human-approved guidance after verifying synthetic source hashes.

    The catalogue is intentionally just source-controlled JSON, not a writable
    service. Only records tied to an exact synthetic fixture can be surfaced;
    unreviewed findings, stale hashes, unsafe paths and unknown roles fail closed.
    """
    if role not in _ALLOWED_ROLES:
        raise CatalogueError("unknown guidance role")
    if (
        isinstance(max_items, bool)
        or not isinstance(max_items, int)
        or not 0 <= max_items <= MAX_GUIDANCE_ITEMS
    ):
        raise CatalogueError("guidance limit is invalid")
    try:
        raw = catalogue_path.read_bytes()
    except OSError as error:
        raise CatalogueError("catalogue is unavailable") from error
    if len(raw) > MAX_CATALOGUE_BYTES:
        raise CatalogueError("catalogue exceeds size limit")
    try:
        document = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise CatalogueError("catalogue is not valid JSON") from error
    if not isinstance(document, dict) or document.get("schema_version") != 1:
        raise CatalogueError("unsupported catalogue schema")
    records = document.get("records")
    if not isinstance(records, list):
        raise CatalogueError("records must be a list")

    if max_items == 0:
        return ()
    root = fixture_root.resolve()
    approved: list[str] = []
    seen: set[str] = set()
    for record in records:
        if not isinstance(record, dict):
            raise CatalogueError("record must be an object")
        roles = record.get("roles", [])
        if not isinstance(roles, list) or any(not isinstance(item, str) for item in roles):
            raise CatalogueError("record roles must be a list of strings")
        if record.get("human_decision") != "approved" or role not in roles:
            continue
        source = record.get("source")
        if not isinstance(source, dict) or source.get("synthetic") is not True:
            raise CatalogueError("approved guidance must link to a synthetic source")
        relative = source.get("path")
        digest = source.get("sha256")
        if not isinstance(relative, str) or not _text(relative, maximum=240):
            raise CatalogueError("source reference is malformed")
        if not isinstance(digest, str) or not _text(digest, maximum=64):
            raise CatalogueError("source reference is malformed")
        if Path(relative).is_absolute() or ".." in Path(relative).parts or "\\" in relative:
            raise CatalogueError("source path is unsafe")
        source_path = (root / relative).resolve()
        if not source_path.is_relative_to(root):
            raise CatalogueError("source path escapes fixture root")
        try:
            source_bytes = source_path.read_bytes()
        except OSError as error:
            raise CatalogueError("source fixture is unavailable") from error
        if (
            len(source_bytes) > MAX_CATALOGUE_BYTES
            or hashlib.sha256(source_bytes).hexdigest() != digest
        ):
            raise CatalogueError("source fixture digest mismatch")
        record_id = record.get("id")
        if not isinstance(record_id, str) or not _text(record_id, maximum=100) or record_id in seen:
            raise CatalogueError("record id is missing or duplicated")
        guidance = record.get("guidance")
        if not isinstance(guidance, str) or not _text(guidance, maximum=MAX_GUIDANCE_CHARS):
            raise CatalogueError("guidance is malformed or too long")
        seen.add(record_id)
        approved.append(guidance.strip())
        if len(approved) == max_items:
            break
    return tuple(approved)


def catalogue_bytes(document: Mapping[str, object]) -> bytes:
    """Serialize a catalogue deterministically for review and source control."""
    if document.get("schema_version") != 1 or not isinstance(document.get("records"), list):
        raise CatalogueError("catalogue document shape is invalid")
    encoded = json.dumps(
        document, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    if len(encoded) > MAX_CATALOGUE_BYTES:
        raise CatalogueError("catalogue exceeds size limit")
    return encoded

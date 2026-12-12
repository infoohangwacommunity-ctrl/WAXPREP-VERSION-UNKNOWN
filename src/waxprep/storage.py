"""Provider-neutral values and operation contracts for opaque stored objects.

This module is intentionally independent of provider SDKs and SQLAlchemy. It
models object ownership and verified receipts, not file meaning or authentication.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID

from waxprep.security import SecurityContext


class ObjectState(StrEnum):
    """Small lifecycle for the Stage 27 transfer boundary."""

    PENDING = "pending"
    AVAILABLE = "available"


class TransferOperation(StrEnum):
    """The only bearer-capability actions in the initial object contract."""

    UPLOAD = "upload"
    DOWNLOAD = "download"


@dataclass(frozen=True, slots=True)
class TransferCapability:
    """Short-lived bearer URL; never include its URL or headers in logs/repr."""

    operation: TransferOperation
    expires_at: datetime
    url: str = field(repr=False)
    required_headers: tuple[tuple[str, str], ...] = field(default=(), repr=False)

    def __post_init__(self) -> None:
        if self.expires_at.utcoffset() is None:
            raise ValueError("capability expiration must be timezone-aware")
        if not isinstance(self.url, str) or not self.url.startswith("https://"):
            raise ValueError("transfer capability must use HTTPS")
        if "\r" in self.url or "\n" in self.url:
            raise ValueError("transfer capability URL is invalid")
        if any(
            not key or "\r" in key or "\n" in key or "\r" in value or "\n" in value
            for key, value in self.required_headers
        ):
            raise ValueError("signed request headers must be non-empty and single-line")


class ObjectStorageError(Exception):
    """Base for provider-neutral object-operation failures."""


class ObjectNotFoundError(ObjectStorageError):
    """No object visible to this principal in the requested tenant."""


class ObjectStateConflictError(ObjectStorageError):
    """An object intent or finalization conflicts with its persisted state."""


@dataclass(frozen=True, slots=True)
class VerifiedObjectReceipt:
    """Provider-observed immutable generation and full-object integrity data.

    The type is a trust-boundary value, not a provider verifier. Only the
    selected infrastructure adapter may construct it after independently
    checking provider metadata and full-object checksum semantics.
    """

    generation: str
    size_bytes: int
    checksum_algorithm: str
    checksum_value: str

    def __post_init__(self) -> None:
        if not isinstance(self.generation, str) or not self.generation.strip():
            raise ValueError("generation must be non-empty text")
        if len(self.generation) > 512 or "\x00" in self.generation:
            raise ValueError("generation must be at most 512 characters")
        if isinstance(self.size_bytes, bool) or not isinstance(self.size_bytes, int):
            raise TypeError("size_bytes must be an integer")
        if self.size_bytes < 0:
            raise ValueError("size_bytes must not be negative")
        if (
            not isinstance(self.checksum_algorithm, str)
            or not self.checksum_algorithm
            or len(self.checksum_algorithm) > 64
            or not all(c.isascii() and (c.isalnum() or c in "-_") for c in self.checksum_algorithm)
        ):
            raise ValueError("checksum_algorithm must be a bounded algorithm label")
        if (
            not isinstance(self.checksum_value, str)
            or not self.checksum_value
            or len(self.checksum_value) > 256
            or "\x00" in self.checksum_value
        ):
            raise ValueError("checksum_value must be non-empty bounded text")


@dataclass(frozen=True, slots=True)
class ObjectRecord:
    """Object metadata value; provider location remains infrastructure-only."""

    object_id: UUID
    tenant_id: UUID
    owner_principal_id: UUID
    created_by_principal_id: UUID
    state: ObjectState
    storage_generation: str | None = field(default=None, repr=False)
    size_bytes: int | None = None
    checksum_algorithm: str | None = None
    checksum_value: str | None = field(default=None, repr=False)
    display_name: str | None = None
    content_type_hint: str | None = None
    created_at: datetime | None = None
    available_at: datetime | None = None

    def matches(self, receipt: VerifiedObjectReceipt) -> bool:
        """Return whether this available record is the exact finalized receipt."""
        return (
            self.state is ObjectState.AVAILABLE
            and self.storage_generation == receipt.generation
            and self.size_bytes == receipt.size_bytes
            and self.checksum_algorithm == receipt.checksum_algorithm
            and self.checksum_value == receipt.checksum_value
        )


class ObjectMetadataRepository(Protocol):
    """Persistence capability for owner-private upload intents and finalization."""

    async def create_pending(
        self,
        context: SecurityContext,
        idempotency_key: UUID,
        *,
        display_name: str | None = None,
        content_type_hint: str | None = None,
    ) -> ObjectRecord: ...

    async def finalize(
        self,
        context: SecurityContext,
        object_id: UUID,
        receipt: VerifiedObjectReceipt,
    ) -> ObjectRecord: ...

    async def get_available(self, context: SecurityContext, object_id: UUID) -> ObjectRecord: ...


class ObjectStorageProvider(Protocol):
    """Narrow byte-plane operations; one concrete provider must be selected later.

    Implementations must bind transfer capabilities to a generated key and
    operation, protect finalized generations from stale upload grants, verify a
    full-object checksum, and never expose permanent provider credentials.
    """

    async def create_upload_capability(
        self, storage_key: str, *, expires_at: datetime, maximum_bytes: int
    ) -> TransferCapability:
        # Protocol signature: preserve the keyword without treating it as dead code.
        del maximum_bytes
        raise NotImplementedError

    async def inspect_uploaded_object(self, storage_key: str) -> VerifiedObjectReceipt: ...

    async def create_download_capability(
        self, storage_key: str, generation: str, *, expires_at: datetime
    ) -> TransferCapability: ...

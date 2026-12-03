"""Provider-independent identity and tenant ownership contracts."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol
from uuid import UUID


class PrincipalStatus(StrEnum):
    """Lifecycle state for an internal account-bearing principal."""

    ACTIVE = "active"
    SUSPENDED = "suspended"
    DELETED = "deleted"


class MembershipRole(StrEnum):
    """Initial tenant membership roles."""

    OWNER = "owner"
    MEMBER = "member"


class MembershipStatus(StrEnum):
    """Whether a principal currently participates in a tenant."""

    ACTIVE = "active"
    REVOKED = "revoked"


class IdentityConflictError(Exception):
    """An external identity is already owned by a different principal."""


class IdentityUnavailableError(Exception):
    """A resolved principal is inactive or has no active tenant membership."""


class TenantAccessDeniedError(Exception):
    """The principal has no active membership in the requested tenant."""


@dataclass(frozen=True, slots=True)
class VerifiedExternalIdentity:
    """Provider-namespaced subject verified before it reaches this boundary.

    For OIDC, issuer is the exact verified ``iss`` and subject is ``sub``.
    ``subject_type`` distinguishes provider object types such as a Telegram user
    ID from a chat ID. This value object is not a provider-token verifier.
    """

    issuer: str
    subject_type: str
    subject: str

    def __post_init__(self) -> None:
        for name, value, maximum in (
            ("issuer", self.issuer, 512),
            ("subject_type", self.subject_type, 64),
            ("subject", self.subject, 512),
        ):
            if (
                not isinstance(value, str)
                or not value
                or not value.strip()
                or "\x00" in value
                or len(value) > maximum
            ):
                raise ValueError(f"{name} must be non-empty text of at most {maximum} characters")


@dataclass(frozen=True, slots=True)
class TenantMembership:
    """A principal-to-tenant ownership or membership relationship."""

    principal_id: UUID
    tenant_id: UUID
    role: MembershipRole
    status: MembershipStatus


@dataclass(frozen=True, slots=True)
class IdentityResolution:
    """Internal principal and its active tenant scopes; never a profile."""

    principal_id: UUID
    status: PrincipalStatus
    memberships: tuple[TenantMembership, ...]


class IdentityRepository(Protocol):
    """Consumer-owned persistence contract for the initial identity operations."""

    async def resolve_or_enroll(self, identity: VerifiedExternalIdentity) -> IdentityResolution: ...

    async def link_external_identity(
        self, principal_id: UUID, identity: VerifiedExternalIdentity
    ) -> IdentityResolution: ...

    async def create_tenant(self, principal_id: UUID) -> TenantMembership: ...

    async def authorize_tenant_access(
        self, principal_id: UUID, tenant_id: UUID
    ) -> TenantMembership: ...

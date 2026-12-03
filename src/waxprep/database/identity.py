"""PostgreSQL persistence adapter for principal, tenant and external identity."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from waxprep.database.identity_schema import (
    external_identities,
    principals,
    tenant_memberships,
    tenants,
)
from waxprep.database.postgres import PostgresDatabase
from waxprep.id import generate_id
from waxprep.identity import (
    IdentityConflictError,
    IdentityResolution,
    IdentityUnavailableError,
    MembershipRole,
    MembershipStatus,
    PrincipalStatus,
    TenantAccessDeniedError,
    TenantMembership,
    VerifiedExternalIdentity,
)


class PostgresIdentityRepository:
    """Atomic identity operations built on the lifecycle-owned PostgreSQL runtime."""

    def __init__(self, database: PostgresDatabase) -> None:
        self._database = database

    async def resolve_or_enroll(self, identity: VerifiedExternalIdentity) -> IdentityResolution:
        """Resolve a mapping or atomically create principal, personal tenant and owner."""
        try:
            async with self._database.transaction() as session:
                principal_id = await self._find_principal(session, identity)
                if principal_id is not None:
                    return await self._load_resolution(session, principal_id)
                principal_id, tenant_id = UUID(generate_id()), UUID(generate_id())
                await session.execute(
                    insert(principals).values(id=principal_id, status=PrincipalStatus.ACTIVE)
                )
                await session.execute(insert(tenants).values(id=tenant_id))
                await session.execute(
                    insert(tenant_memberships).values(
                        tenant_id=tenant_id,
                        principal_id=principal_id,
                        role=MembershipRole.OWNER,
                        status=MembershipStatus.ACTIVE,
                    )
                )
                await session.execute(
                    insert(external_identities).values(
                        id=UUID(generate_id()),
                        issuer=identity.issuer,
                        subject_type=identity.subject_type,
                        subject=identity.subject,
                        principal_id=principal_id,
                    )
                )
                return IdentityResolution(
                    principal_id,
                    PrincipalStatus.ACTIVE,
                    (
                        TenantMembership(
                            principal_id, tenant_id, MembershipRole.OWNER, MembershipStatus.ACTIVE
                        ),
                    ),
                )
        except IntegrityError:
            # The unique external-subject index elects one enrollment; losers reread it.
            async with self._database.transaction() as session:
                principal_id = await self._find_principal(session, identity)
                if principal_id is None:
                    raise
                return await self._load_resolution(session, principal_id)

    async def link_external_identity(
        self, principal_id: UUID, identity: VerifiedExternalIdentity
    ) -> IdentityResolution:
        """Link only an unclaimed verified subject; never transfer ownership."""
        try:
            async with self._database.transaction() as session:
                await self._require_active_principal(session, principal_id)
                existing = await self._find_principal(session, identity)
                if existing is not None:
                    if existing != principal_id:
                        raise IdentityConflictError(
                            "external identity is already linked to another principal"
                        )
                    return await self._load_resolution(session, principal_id)
                await session.execute(
                    insert(external_identities).values(
                        id=UUID(generate_id()),
                        issuer=identity.issuer,
                        subject_type=identity.subject_type,
                        subject=identity.subject,
                        principal_id=principal_id,
                    )
                )
                return await self._load_resolution(session, principal_id)
        except IntegrityError:
            async with self._database.transaction() as session:
                existing = await self._find_principal(session, identity)
                if existing == principal_id:
                    return await self._load_resolution(session, principal_id)
                if existing is not None:
                    raise IdentityConflictError(
                        "external identity is already linked to another principal"
                    )
                raise

    async def create_tenant(self, principal_id: UUID) -> TenantMembership:
        """Create a separate tenant with an owner membership for an active principal."""
        tenant_id = UUID(generate_id())
        async with self._database.transaction() as session:
            await self._require_active_principal(session, principal_id)
            await session.execute(insert(tenants).values(id=tenant_id))
            await session.execute(
                insert(tenant_memberships).values(
                    tenant_id=tenant_id,
                    principal_id=principal_id,
                    role=MembershipRole.OWNER,
                    status=MembershipStatus.ACTIVE,
                )
            )
        return TenantMembership(
            principal_id, tenant_id, MembershipRole.OWNER, MembershipStatus.ACTIVE
        )

    async def authorize_tenant_access(
        self, principal_id: UUID, tenant_id: UUID
    ) -> TenantMembership:
        """Require an active principal and active membership in this exact tenant."""
        async with self._database.transaction() as session:
            result = await session.execute(
                select(
                    tenant_memberships.c.role,
                    tenant_memberships.c.status,
                    principals.c.status.label("principal_status"),
                )
                .join(principals, principals.c.id == tenant_memberships.c.principal_id)
                .where(
                    tenant_memberships.c.principal_id == principal_id,
                    tenant_memberships.c.tenant_id == tenant_id,
                )
            )
            row = result.mappings().one_or_none()
            if (
                row is None
                or row["principal_status"] != PrincipalStatus.ACTIVE
                or row["status"] != MembershipStatus.ACTIVE
            ):
                raise TenantAccessDeniedError("active tenant membership is required")
            return TenantMembership(
                principal_id,
                tenant_id,
                MembershipRole(row["role"]),
                MembershipStatus(row["status"]),
            )

    async def _find_principal(
        self, session: AsyncSession, identity: VerifiedExternalIdentity
    ) -> UUID | None:
        return await session.scalar(
            select(external_identities.c.principal_id).where(
                external_identities.c.issuer == identity.issuer,
                external_identities.c.subject_type == identity.subject_type,
                external_identities.c.subject == identity.subject,
            )
        )

    async def _require_active_principal(self, session: AsyncSession, principal_id: UUID) -> None:
        status = await session.scalar(
            select(principals.c.status).where(principals.c.id == principal_id)
        )
        if status != PrincipalStatus.ACTIVE:
            raise IdentityUnavailableError("principal is not active")

    async def _load_resolution(
        self, session: AsyncSession, principal_id: UUID
    ) -> IdentityResolution:
        status = await session.scalar(
            select(principals.c.status).where(principals.c.id == principal_id)
        )
        if status != PrincipalStatus.ACTIVE:
            raise IdentityUnavailableError("principal is not active")
        result = await session.execute(
            select(
                tenant_memberships.c.tenant_id,
                tenant_memberships.c.role,
                tenant_memberships.c.status,
            ).where(
                tenant_memberships.c.principal_id == principal_id,
                tenant_memberships.c.status == MembershipStatus.ACTIVE,
            )
        )
        memberships = tuple(
            TenantMembership(
                principal_id, row.tenant_id, MembershipRole(row.role), MembershipStatus(row.status)
            )
            for row in result
        )
        if not memberships:
            raise IdentityUnavailableError("principal has no active tenant membership")
        return IdentityResolution(principal_id, PrincipalStatus(status), memberships)

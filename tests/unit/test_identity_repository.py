"""Hermetic tests for identity repository branches not requiring PostgreSQL."""

from __future__ import annotations

from collections import deque
from contextlib import asynccontextmanager
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from waxprep.database.identity import PostgresIdentityRepository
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


class FakeResult:
    def __init__(self, value: object = None) -> None:
        self.value = value

    def scalar_one_or_none(self) -> object:
        return self.value

    def mappings(self) -> FakeResult:
        return self

    def one_or_none(self) -> object:
        return self.value

    def __iter__(self):
        return iter(self.value)


class FakeSession:
    def __init__(
        self, *, execute_results: list[object] | None = None, scalars: list[object] | None = None
    ) -> None:
        self.execute_results = deque(execute_results or [])
        self.scalars = deque(scalars or [])
        self.executed: list[object] = []

    async def execute(self, statement: object) -> FakeResult:
        self.executed.append(statement)
        value = self.execute_results.popleft() if self.execute_results else None
        if isinstance(value, BaseException):
            raise value
        return value if isinstance(value, FakeResult) else FakeResult(value)

    async def scalar(self, statement: object) -> object:
        self.executed.append(statement)
        return self.scalars.popleft() if self.scalars else None


class FakeDatabase:
    def __init__(self, *sessions: FakeSession) -> None:
        self.sessions = deque(sessions)

    @asynccontextmanager
    async def transaction(self):
        yield self.sessions.popleft()


def identity() -> VerifiedExternalIdentity:
    return VerifiedExternalIdentity("issuer", "subject_type", "external-subject")


def active_resolution(
    principal_id: UUID | None = None, tenant_id: UUID | None = None
) -> IdentityResolution:
    principal_id = principal_id or uuid4()
    tenant_id = tenant_id or uuid4()
    return IdentityResolution(
        principal_id,
        PrincipalStatus.ACTIVE,
        (TenantMembership(principal_id, tenant_id, MembershipRole.OWNER, MembershipStatus.ACTIVE),),
    )


def integrity_error() -> IntegrityError:
    return IntegrityError("insert", {}, RuntimeError("unique constraint"))


@pytest.mark.unit
def test_resolve_or_enroll_creates_a_principal_tenant_membership_and_mapping() -> None:
    session = FakeSession(execute_results=[None, None, None, None], scalars=[None])
    repository = PostgresIdentityRepository(FakeDatabase(session))  # type: ignore[arg-type]

    async def scenario() -> IdentityResolution:
        return await repository.resolve_or_enroll(identity())

    result = __import__("asyncio").run(scenario())
    assert result.status == PrincipalStatus.ACTIVE
    assert result.principal_id.version == 7
    assert len(result.memberships) == 1
    assert result.memberships[0].role == MembershipRole.OWNER
    assert len(session.executed) == 5


@pytest.mark.unit
def test_resolve_existing_external_identity_loads_active_memberships() -> None:
    existing = active_resolution()
    session = FakeSession(
        execute_results=[
            FakeResult([
                type(
                    "MembershipRow",
                    (),
                    {
                        "tenant_id": existing.memberships[0].tenant_id,
                        "role": "owner",
                        "status": "active",
                    },
                )()
            ]),
        ],
        scalars=[existing.principal_id, "active"],
    )
    repository = PostgresIdentityRepository(FakeDatabase(session))  # type: ignore[arg-type]

    async def scenario() -> IdentityResolution:
        return await repository.resolve_or_enroll(identity())

    assert __import__("asyncio").run(scenario()) == existing


@pytest.mark.unit
def test_concurrent_enrollment_rereads_winning_mapping_after_unique_conflict() -> None:
    winner = active_resolution()
    first = FakeSession(execute_results=[None, None, None, integrity_error()], scalars=[None])
    reread = FakeSession(
        execute_results=[
            FakeResult([
                type(
                    "MembershipRow",
                    (),
                    {
                        "tenant_id": winner.memberships[0].tenant_id,
                        "role": "owner",
                        "status": "active",
                    },
                )()
            ]),
        ],
        scalars=[winner.principal_id, "active"],
    )
    repository = PostgresIdentityRepository(FakeDatabase(first, reread))  # type: ignore[arg-type]

    async def scenario() -> IdentityResolution:
        return await repository.resolve_or_enroll(identity())

    assert __import__("asyncio").run(scenario()) == winner


@pytest.mark.unit
def test_enrollment_integrity_failure_without_winner_is_reraised() -> None:
    first = FakeSession(execute_results=[None, None, None, integrity_error()], scalars=[None])
    reread = FakeSession(execute_results=[None])
    repository = PostgresIdentityRepository(FakeDatabase(first, reread))  # type: ignore[arg-type]

    async def scenario() -> None:
        await repository.resolve_or_enroll(identity())

    with pytest.raises(IntegrityError):
        __import__("asyncio").run(scenario())


@pytest.mark.unit
def test_link_new_identity_is_idempotent_when_already_linked_to_same_principal() -> None:
    principal_id = uuid4()
    tenant_id = uuid4()
    session = FakeSession(
        execute_results=[
            FakeResult([
                type(
                    "MembershipRow",
                    (),
                    {"tenant_id": tenant_id, "role": "owner", "status": "active"},
                )()
            ]),
        ],
        scalars=["active", principal_id, "active"],
    )
    repository = PostgresIdentityRepository(FakeDatabase(session))  # type: ignore[arg-type]

    async def scenario() -> IdentityResolution:
        return await repository.link_external_identity(principal_id, identity())

    result = __import__("asyncio").run(scenario())
    assert result.principal_id == principal_id
    assert result.memberships[0].tenant_id == tenant_id


@pytest.mark.unit
def test_link_rejects_identity_owned_by_another_principal() -> None:
    session = FakeSession(scalars=["active", uuid4()])
    repository = PostgresIdentityRepository(FakeDatabase(session))  # type: ignore[arg-type]

    async def scenario() -> None:
        await repository.link_external_identity(uuid4(), identity())

    with pytest.raises(IdentityConflictError):
        __import__("asyncio").run(scenario())


@pytest.mark.unit
def test_link_integrity_race_is_idempotent_for_same_owner() -> None:
    principal_id, tenant_id = uuid4(), uuid4()
    first = FakeSession(execute_results=[integrity_error()], scalars=["active", None])
    reread = FakeSession(
        execute_results=[
            FakeResult([
                type(
                    "MembershipRow",
                    (),
                    {"tenant_id": tenant_id, "role": "owner", "status": "active"},
                )()
            ]),
        ],
        scalars=[principal_id, "active"],
    )
    repository = PostgresIdentityRepository(FakeDatabase(first, reread))  # type: ignore[arg-type]

    async def scenario() -> IdentityResolution:
        return await repository.link_external_identity(principal_id, identity())

    assert __import__("asyncio").run(scenario()).principal_id == principal_id


@pytest.mark.unit
def test_link_integrity_race_rejects_other_owner_and_reraises_unknown_conflict() -> None:
    principal_id = uuid4()
    first = FakeSession(execute_results=[integrity_error()], scalars=["active", None])
    other = FakeSession(scalars=[uuid4()])
    repository = PostgresIdentityRepository(FakeDatabase(first, other))  # type: ignore[arg-type]

    async def scenario() -> None:
        await repository.link_external_identity(principal_id, identity())

    with pytest.raises(IdentityConflictError):
        __import__("asyncio").run(scenario())

    first_unknown = FakeSession(execute_results=[integrity_error()], scalars=["active", None])
    reread_missing = FakeSession(scalars=[None])
    repository = PostgresIdentityRepository(FakeDatabase(first_unknown, reread_missing))  # type: ignore[arg-type]
    with pytest.raises(IntegrityError):
        __import__("asyncio").run(scenario())


@pytest.mark.unit
def test_create_tenant_requires_active_principal_and_returns_owner_membership() -> None:
    principal_id = uuid4()
    session = FakeSession(scalars=["active"])
    repository = PostgresIdentityRepository(FakeDatabase(session))  # type: ignore[arg-type]

    async def scenario() -> TenantMembership:
        return await repository.create_tenant(principal_id)

    result = __import__("asyncio").run(scenario())
    assert result.principal_id == principal_id
    assert result.tenant_id.version == 7
    assert result.role == MembershipRole.OWNER
    assert len(session.executed) == 3

    inactive = FakeSession(scalars=["suspended"])
    repository = PostgresIdentityRepository(FakeDatabase(inactive))  # type: ignore[arg-type]
    with pytest.raises(IdentityUnavailableError):
        __import__("asyncio").run(scenario())


@pytest.mark.unit
def test_authorize_tenant_requires_active_principal_and_membership() -> None:
    principal_id, tenant_id = uuid4(), uuid4()
    active = FakeSession(
        execute_results=[
            FakeResult({"role": "owner", "status": "active", "principal_status": "active"})
        ]
    )
    repository = PostgresIdentityRepository(FakeDatabase(active))  # type: ignore[arg-type]

    async def scenario() -> TenantMembership:
        return await repository.authorize_tenant_access(principal_id, tenant_id)

    assert __import__("asyncio").run(scenario()) == TenantMembership(
        principal_id, tenant_id, MembershipRole.OWNER, MembershipStatus.ACTIVE
    )
    for row in (
        None,
        {"role": "owner", "status": "active", "principal_status": "suspended"},
        {"role": "owner", "status": "revoked", "principal_status": "active"},
    ):
        repository = PostgresIdentityRepository(
            FakeDatabase(FakeSession(execute_results=[FakeResult(row)]))
        )  # type: ignore[arg-type]
        with pytest.raises(TenantAccessDeniedError):
            __import__("asyncio").run(scenario())


@pytest.mark.unit
def test_identity_resolution_rejects_suspended_principals_and_missing_active_memberships() -> None:
    repository = PostgresIdentityRepository(FakeDatabase())  # type: ignore[arg-type]

    async def load_suspended() -> IdentityResolution:
        return await repository._load_resolution(FakeSession(scalars=["suspended"]), uuid4())  # type: ignore[arg-type]

    with pytest.raises(IdentityUnavailableError):
        __import__("asyncio").run(load_suspended())

    async def load_no_membership() -> IdentityResolution:
        return await repository._load_resolution(
            FakeSession(execute_results=[[]], scalars=["active"]), uuid4()
        )  # type: ignore[arg-type]

    with pytest.raises(IdentityUnavailableError):
        __import__("asyncio").run(load_no_membership())


@pytest.mark.unit
def test_link_new_external_identity_to_active_principal() -> None:
    principal_id, tenant_id = uuid4(), uuid4()
    session = FakeSession(
        execute_results=[
            None,
            FakeResult([
                type(
                    "MembershipRow",
                    (),
                    {"tenant_id": tenant_id, "role": "owner", "status": "active"},
                )()
            ]),
        ],
        scalars=["active", None, "active"],
    )
    repository = PostgresIdentityRepository(FakeDatabase(session))  # type: ignore[arg-type]

    async def scenario() -> IdentityResolution:
        return await repository.link_external_identity(principal_id, identity())

    result = __import__("asyncio").run(scenario())
    assert result.principal_id == principal_id
    assert result.memberships[0].tenant_id == tenant_id
    assert len(session.executed) == 5

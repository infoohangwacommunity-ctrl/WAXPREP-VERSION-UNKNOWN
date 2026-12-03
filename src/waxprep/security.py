"""Provider-neutral, request-scoped authorization scope values.

These identifiers describe a scope after authentication and authorization have
been established by a trusted boundary. They are not credentials, capabilities,
or evidence that the caller controls the referenced principal.
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class SecurityContext:
    """Immutable principal/tenant scope for one protected unit of work.

    Callers must derive ``principal_id`` from verified authentication and select
    ``tenant_id`` only after checking current membership. Constructing this
    object does not perform either check; the database adapter rechecks active
    membership in the same transaction before exposing its session.
    """

    principal_id: UUID
    tenant_id: UUID

    def __post_init__(self) -> None:
        if not isinstance(self.principal_id, UUID):
            raise TypeError("principal_id must be a UUID")
        if not isinstance(self.tenant_id, UUID):
            raise TypeError("tenant_id must be a UUID")

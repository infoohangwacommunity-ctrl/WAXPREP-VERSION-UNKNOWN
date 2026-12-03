"""Provider-neutral request security scope value tests."""

from __future__ import annotations

from dataclasses import FrozenInstanceError
from uuid import uuid4

import pytest

from waxprep.security import SecurityContext


@pytest.mark.unit
def test_security_context_is_immutable_and_keeps_identifiers_distinct() -> None:
    principal_id, tenant_id = uuid4(), uuid4()
    context = SecurityContext(principal_id, tenant_id)
    assert context.principal_id == principal_id
    assert context.tenant_id == tenant_id
    assert context.principal_id != context.tenant_id
    with pytest.raises(FrozenInstanceError):
        context.tenant_id = uuid4()  # type: ignore[misc]

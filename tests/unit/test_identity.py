"""Provider-independent Stage 25 identity contracts."""

from __future__ import annotations

import pytest

from waxprep.identity import VerifiedExternalIdentity


@pytest.mark.unit
def test_identity_namespace_is_preserved_exactly() -> None:
    identity = VerifiedExternalIdentity("https://issuer.example/tenant/A", "oidc", "AbC-123")
    assert (identity.issuer, identity.subject_type, identity.subject) == (
        "https://issuer.example/tenant/A",
        "oidc",
        "AbC-123",
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    ("issuer", "kind", "subject"),
    [
        ("", "oidc", "x"),
        ("  ", "oidc", "x"),
        ("iss", "", "x"),
        ("iss", "oidc", ""),
        ("iss\x00x", "oidc", "x"),
        ("x" * 513, "oidc", "x"),
        ("iss", "x" * 65, "x"),
        ("iss", "oidc", "x" * 513),
    ],
)
def test_identity_rejects_invalid_components(issuer: str, kind: str, subject: str) -> None:
    with pytest.raises(ValueError):
        VerifiedExternalIdentity(issuer, kind, subject)

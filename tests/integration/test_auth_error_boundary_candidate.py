"""Synthetic probes for the current error boundary, not product authentication."""

import pytest
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient

from waxprep.errors import AuthenticationError, AuthorizationError
from waxprep.main import get_app

pytestmark = pytest.mark.integration

SENTINEL = "synthetic-credential-239a"
REQUEST_ID = "3f2504e0-4f89-11d3-9a0c-0305e82c3301"


@pytest.fixture
def client():
    app = get_app()

    @app.get("/probe/typed-auth")
    async def typed_auth(request: Request):  # noqa: RUF029
        # Simulated missing/invalid credential; the real app has no verifier.
        credential = request.headers.get("authorization", "missing")
        try:
            raise ValueError(f"private cause {credential}")
        except ValueError as cause:
            raise AuthenticationError(context={"credential": credential}) from cause

    @app.get("/probe/http-auth")
    async def http_auth(request: Request):  # noqa: RUF029
        credential = request.headers.get("authorization", "missing")
        raise HTTPException(
            status_code=401,
            detail=f"private detail {credential}",
            headers={"WWW-Authenticate": "Bearer"},
        )

    @app.get("/probe/forbidden")
    async def forbidden():  # noqa: RUF029
        raise AuthorizationError()

    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.mark.parametrize("credential", [None, f"Bearer {SENTINEL}"])
def test_typed_auth_failure_is_401_and_safe(client, credential):
    headers = {"X-Request-ID": REQUEST_ID}
    if credential is not None:
        headers["Authorization"] = credential
    response = client.get("/probe/typed-auth", headers=headers)
    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication failed"}
    assert response.headers["X-Request-ID"] == REQUEST_ID
    assert SENTINEL not in response.text
    assert SENTINEL not in str(response.headers)
    assert "private cause" not in response.text


@pytest.mark.parametrize("credential", [None, f"Bearer {SENTINEL}"])
def test_http_exception_preserves_challenge_but_not_detail(client, credential):
    headers = {"X-Request-ID": REQUEST_ID}
    if credential is not None:
        headers["Authorization"] = credential
    response = client.get("/probe/http-auth", headers=headers)
    assert response.status_code == 401
    assert response.json() == {"detail": "HTTP error"}
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.headers["X-Request-ID"] == REQUEST_ID
    assert SENTINEL not in response.text
    assert SENTINEL not in str(response.headers)
    assert "private detail" not in response.text


def test_authorization_remains_403(client):
    response = client.get("/probe/forbidden")
    assert response.status_code == 403
    assert response.json() == {"detail": "Permission denied"}

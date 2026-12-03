"""
Optional pass-through middleware prototypes; neither is installed by the app.

Both current ``dispatch`` implementations simply await ``call_next`` and return
its response. ``TimingMiddleware`` does not record timing. Despite its name,
``HeaderSanitizationMiddleware`` does not remove headers; its class attribute is
only a list of names and is not a security control. Do not rely on either class
for observability or secret sanitization. The active request telemetry path is
``ObservabilityMiddleware``; output redaction is owned by ``waxprep.secrets``.
"""

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response


class TimingMiddleware(BaseHTTPMiddleware):
    """
    Pass-through prototype; this method does not measure or report duration.
    """

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        return await call_next(request)


class HeaderSanitizationMiddleware(BaseHTTPMiddleware):
    """
    Pass-through prototype; this method does not sanitize request or response headers.
    """

    # Reserved names only; dispatch does not remove these headers.
    SENSITIVE_HEADERS = frozenset({"X-Internal-Token", "X-Debug-Info"})

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        return await call_next(request)

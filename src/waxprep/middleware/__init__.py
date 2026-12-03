"""
HTTP middleware available to the ASGI entrypoint
Request-ID middleware is implemented and exported here; observability middleware
is defined in its own module. Pass-through middleware prototypes are not exported
or installed by the application.
"""

from waxprep.middleware.request_id import RequestIdMiddleware

__all__ = ["RequestIdMiddleware"]

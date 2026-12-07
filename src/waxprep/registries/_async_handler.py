"""Side-effect-free checks for the registries' async handler contract."""

from functools import partial
from inspect import iscoroutinefunction


def is_async_handler(handler: object) -> bool:
    """Recognize coroutine functions and instances with an async call operator.

    A plain partial preserves the coroutine behavior of its underlying target.
    Do not call handlers here: ordinary synchronous functions returning an
    awaitable are indistinguishable from synchronous functions returning other
    values without executing them. An explicitly marked coroutine function is
    accepted as a declaration of that contract.
    """
    while type(handler) is partial:
        handler = handler.func
    if isinstance(handler, type):
        return False
    if isinstance(handler, partial):
        # A partial subclass may override __call__, so inspecting its func
        # would not describe the operation that will actually be invoked.
        return iscoroutinefunction(getattr(type(handler), "__call__", None))
    return iscoroutinefunction(handler) or iscoroutinefunction(
        getattr(type(handler), "__call__", None)
    )

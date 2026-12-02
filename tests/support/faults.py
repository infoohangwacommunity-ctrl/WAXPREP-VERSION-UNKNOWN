"""Registry-driven fault injection for tests (``the task`` §7.7).

§7.7 asks for three things, and this module is the smallest seam that satisfies
all three:

* **Faults live at existing dependency boundaries.** A fault is applied by
  wrapping a *callable* or a *protocol implementation* — the Stage 19
  ``BackgroundRuntime``, a lifecycle ``release`` callable, a store method.
  Nothing in ``src/`` knows this module exists, so no production code can
  acquire a "fault mode" switch.
* **New fault models must not require rewriting the core.** Behaviours are
  looked up in :class:`FaultRegistry` by name. A test (or a future plugin)
  registers a new behaviour and asks for it; no ``if/elif`` chain is edited.
* **Never inject faults into real services.** Everything here is under
  ``tests/``. ``src/waxprep`` cannot import it, so a deployed process cannot
  accidentally run with a fault plan.

What this module deliberately does *not* do:

* It does not retry. Retry is a contract of the component under test (§7.7:
  "Do not assume every failure should be retried"), so a fault that raises
  raises precisely once per invocation and the caller decides.
* It does not choose *which* operation to fail. Cleanup, cancellation and
  shutdown faults are modelled by wrapping the callable that implements that
  operation — one behaviour vocabulary, many call sites.

Determinism: :class:`FaultPlan` is an ordered list consumed one entry per
invocation that sticks on its final entry. No clocks, no randomness, no sleeps
unless a test explicitly asks for ``DelayedResponse(seconds=...)``.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, cast, runtime_checkable

from waxprep.background.runtime import BackgroundRuntime
from waxprep.contracts.envelopes import MessageEnvelope


class FaultInjectionError(RuntimeError):
    """Base for faults this module raises on purpose."""


class DependencyUnavailableError(FaultInjectionError):
    """The dependency refused or could not accept the call."""


class SubmissionRejectedError(FaultInjectionError):
    """The dependency accepted the connection but rejected the submission."""


class ProcessTerminated(BaseException):
    """Simulated abrupt process termination at an await point.

    Deliberately a ``BaseException``: it is not an error the component under
    test may catch and swallow, which is what makes it a faithful model of a
    crashed process rather than a failing operation.
    """


@runtime_checkable
class FaultBehaviour(Protocol):
    """One injectable fault, applied around an operation."""

    @property
    def name(self) -> str: ...

    async def run(self, operation: Callable[[], Awaitable[Any]]) -> Any:
        """Invoke ``operation`` according to this fault model."""
        ...


# ── Behaviours ──────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class PassThrough:
    """No fault: call the operation exactly once."""

    name: str = field(default="none", init=False)

    async def run(self, operation: Callable[[], Awaitable[Any]]) -> Any:
        return await operation()


@dataclass(frozen=True, slots=True)
class Unavailable:
    """Dependency unavailable: the call never reaches the operation."""

    name: str = field(default="unavailable", init=False)

    async def run(self, operation: Callable[[], Awaitable[Any]]) -> Any:
        raise DependencyUnavailableError("dependency unavailable")


@dataclass(frozen=True, slots=True)
class Timeout:
    """Timeout: raises ``TimeoutError`` without calling the operation."""

    name: str = field(default="timeout", init=False)

    async def run(self, operation: Callable[[], Awaitable[Any]]) -> Any:
        raise TimeoutError("dependency timed out")


@dataclass(frozen=True, slots=True)
class ConnectionInterrupted:
    """The connection drops before the dependency accepts the operation."""

    name: str = field(default="connection_interrupted", init=False)

    async def run(self, operation: Callable[[], Awaitable[Any]]) -> Any:
        raise ConnectionError("dependency connection interrupted")


@dataclass(frozen=True, slots=True)
class DelayedResponse:
    """A slow success: calls the operation after an injected delay."""

    seconds: float = 0.0
    name: str = field(default="delayed", init=False)

    async def run(self, operation: Callable[[], Awaitable[Any]]) -> Any:
        if self.seconds > 0:
            import asyncio

            await asyncio.sleep(self.seconds)
        return await operation()


@dataclass(frozen=True, slots=True)
class Raises:
    """An arbitrary exception from a chosen boundary."""

    error: Exception
    name: str = field(default="exception", init=False)

    async def run(self, operation: Callable[[], Awaitable[Any]]) -> Any:
        raise self.error


@dataclass(frozen=True, slots=True)
class DuplicateDelivery:
    """At-least-once delivery: invoke twice, keep the first result.

    Models the broker redelivering one message. The component under test must
    tolerate it; the second result is discarded exactly like a real redelivery.
    """

    name: str = field(default="duplicate_delivery", init=False)

    async def run(self, operation: Callable[[], Awaitable[Any]]) -> Any:
        first = await operation()
        await operation()
        return first


@dataclass(frozen=True, slots=True)
class RejectedSubmission:
    """The submission is refused after the connection succeeds."""

    name: str = field(default="rejected_submission", init=False)

    async def run(self, operation: Callable[[], Awaitable[Any]]) -> Any:
        raise SubmissionRejectedError("submission rejected by the broker")


@dataclass(frozen=True, slots=True)
class MalformedResponse:
    """A response of the wrong shape, without running the operation."""

    payload: Any = None
    name: str = field(default="malformed_response", init=False)

    async def run(self, operation: Callable[[], Awaitable[Any]]) -> Any:
        return self.payload


@dataclass(frozen=True, slots=True)
class PartialResponse:
    """A truncated success: the operation runs, its result is cut short."""

    length: int = 1
    name: str = field(default="partial_response", init=False)

    async def run(self, operation: Callable[[], Awaitable[Any]]) -> Any:
        result = await operation()
        return result[: self.length]


@dataclass(frozen=True, slots=True)
class Terminated:
    """Abrupt process termination at this await point."""

    name: str = field(default="terminated", init=False)

    async def run(self, operation: Callable[[], Awaitable[Any]]) -> Any:
        raise ProcessTerminated("simulated process termination")


# ── Plan and registry ──────────────────────────────────────────────────────


@dataclass(slots=True)
class FaultPlan:
    """An ordered plan consumed one behaviour per invocation.

    The last entry persists for every later invocation, which is how a test
    expresses "the broker stays down after the first failure". An empty plan is
    pass-through.
    """

    behaviours: Sequence[FaultBehaviour] = ()
    _index: int = field(default=0, init=False, repr=False)

    def next(self) -> FaultBehaviour:
        if not self.behaviours:
            return PassThrough()
        position = min(self._index, len(self.behaviours) - 1)
        self._index += 1
        return self.behaviours[position]

    def reset(self) -> None:
        self._index = 0

    def __len__(self) -> int:
        return len(self.behaviours)


class FaultRegistry:
    """Name → behaviour-factory lookup; registering is the extension seam."""

    def __init__(self, factories: Mapping[str, Callable[[], FaultBehaviour]] | None = None) -> None:
        self._factories: dict[str, Callable[[], FaultBehaviour]] = dict(factories or {})

    def register(self, name: str, factory: Callable[[], FaultBehaviour]) -> None:
        if not name.strip():
            raise ValueError("fault name must be non-empty")
        if name in self._factories:
            raise ValueError(f"fault behaviour {name!r} is already registered")
        self._factories[name] = factory

    def create(self, name: str) -> FaultBehaviour:
        try:
            factory = self._factories[name]
        except KeyError as exc:
            raise KeyError(f"no fault behaviour registered as {name!r}") from exc
        return factory()

    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._factories))


def default_registry() -> FaultRegistry:
    """Registry pre-populated with every behaviour defined in this module."""
    return FaultRegistry({
        "none": PassThrough,
        "unavailable": Unavailable,
        "timeout": Timeout,
        "connection_interrupted": ConnectionInterrupted,
        "delayed": DelayedResponse,
        "exception": lambda: Raises(RuntimeError("injected failure")),
        "duplicate_delivery": DuplicateDelivery,
        "rejected_submission": RejectedSubmission,
        "malformed_response": MalformedResponse,
        "partial_response": PartialResponse,
        "terminated": Terminated,
    })


# ── A typed proxy for the Stage 19 boundary ────────────────────────────────


class FaultInjectingRuntime:
    """Wrap a real ``BackgroundRuntime`` and apply a plan to ``submit``.

    Typed against the protocol so ``mypy --strict`` checks the delegation: the
    seam cannot silently drift from the interface it stands in for.
    """

    def __init__(self, inner: BackgroundRuntime, plan: FaultPlan) -> None:
        self._inner = inner
        self._plan = plan

    @property
    def active(self) -> bool:
        return self._inner.active

    async def start(self) -> None:
        await self._inner.start()

    async def stop(self) -> None:
        await self._inner.stop()

    async def submit(self, envelope: MessageEnvelope[Any]) -> str:
        async def operation() -> str:
            return await self._inner.submit(envelope)

        return cast(str, await self._plan.next().run(operation))


def plan_from_names(registry: FaultRegistry, names: Iterable[str]) -> FaultPlan:
    """Build a plan by resolving each name through ``registry``."""
    return FaultPlan(tuple(registry.create(name) for name in names))

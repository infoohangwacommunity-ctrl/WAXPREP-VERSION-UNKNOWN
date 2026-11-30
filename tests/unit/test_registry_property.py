"""Registry register/lookup invariants, including order independence."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from waxprep.registries.base import DuplicateRegistrationError
from waxprep.registries.channel import ChannelRegistry

pytestmark = pytest.mark.unit


class _Adapter:
    """Minimal object satisfying the channel-adapter protocol shape."""

    def __init__(self, name: str) -> None:
        self.name = name

    async def handle_message(self, message):  # pragma: no cover - shape only
        return {}


NAMES = st.from_regex(r"[a-z][a-z0-9_]{0,15}", fullmatch=True)


@given(names=st.lists(NAMES, unique=True, max_size=20))
def test_register_then_get_returns_the_same_item(names: list[str]) -> None:
    registry = ChannelRegistry()
    items = {name: _Adapter(name) for name in names}
    for name in names:
        registry.register(name, items[name])
    for name in names:
        assert registry.get(name) is items[name]


@given(order=st.permutations(list(range(6))))
def test_registration_order_does_not_change_lookup(order: list[int]) -> None:
    base = [f"n{i}" for i in range(6)]
    registry = ChannelRegistry()
    for index in order:
        registry.register(base[index], _Adapter(base[index]))
    for name in base:
        assert registry.is_registered(name)
    assert sorted(registry.list_all()) == sorted(base)


@given(name=NAMES)
def test_duplicate_registration_is_rejected_without_mutating_state(name: str) -> None:
    registry = ChannelRegistry()
    first = _Adapter(name)
    registry.register(name, first)
    with pytest.raises(DuplicateRegistrationError):
        registry.register(name, _Adapter(name))
    # The original registration is untouched by the rejected attempt.
    assert registry.get(name) is first


class _NoHandle:
    """Adapter missing the handle_message capability."""

    def __init__(self, name: str) -> None:
        self.name = name


def test_malformed_adapter_is_rejected_by_the_contract() -> None:
    registry = ChannelRegistry()
    with pytest.raises(ValueError, match="handle_message"):
        registry.register("broken", _NoHandle("broken"))
    assert not registry.is_registered("broken")

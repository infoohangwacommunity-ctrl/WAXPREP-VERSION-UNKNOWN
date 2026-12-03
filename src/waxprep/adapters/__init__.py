"""Concrete adapter implementations selected at the composition boundary.

The current implementations are deterministic fakes for foundation development
and tests. No real channel, model-provider or tool integrations are included.
"""

from waxprep.adapters.fake_channel import FakeChannelAdapter
from waxprep.adapters.fake_model import FakeModelAdapter
from waxprep.adapters.fake_tool import FakeTool

__all__ = ["FakeChannelAdapter", "FakeModelAdapter", "FakeTool"]

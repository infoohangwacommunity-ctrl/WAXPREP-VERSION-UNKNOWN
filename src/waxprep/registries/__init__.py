"""Generic registration and lookup for implementations selected by composition.

Concrete fakes live in ``waxprep.adapters``; the foundation currently provides
no real channel, model-provider or tool integrations. Production composition
selects the implementation, and registries own only registration and lookup.
"""

from waxprep.registries.base import BaseRegistry
from waxprep.registries.channel import ChannelRegistry
from waxprep.registries.model import ModelRegistry
from waxprep.registries.tool import ToolRegistry

__all__ = ["BaseRegistry", "ChannelRegistry", "ModelRegistry", "ToolRegistry"]

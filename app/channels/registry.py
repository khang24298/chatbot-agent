"""Finds the channel adapters. Adding one means adding a module, nothing else."""

from __future__ import annotations

import importlib
import inspect
import logging
import pkgutil
from collections.abc import Iterable
from types import ModuleType

from app.channels import adapters as adapters_package
from app.channels.base import ChannelAdapter

logger = logging.getLogger(__name__)

# The widget talks to /api/chat directly, so it has a connection row but no adapter.
WEBSITE = "website"


class ChannelRegistry:
    def __init__(self, adapters: Iterable[ChannelAdapter] = ()) -> None:
        self._by_type: dict[str, ChannelAdapter] = {}
        for adapter in adapters:
            self.register(adapter)

    def register(self, adapter: ChannelAdapter) -> None:
        if adapter.type == WEBSITE or adapter.type in self._by_type:
            raise ValueError(f'Channel type "{adapter.type}" is already in use')
        self._by_type[adapter.type] = adapter

    def get(self, channel_type: str) -> ChannelAdapter | None:
        return self._by_type.get(channel_type)

    def all(self) -> list[ChannelAdapter]:
        return sorted(self._by_type.values(), key=lambda adapter: adapter.label)


def discover_adapters(package: ModuleType = adapters_package) -> ChannelRegistry:
    """A module that does not load is logged and left out: the other channels keep working."""
    registry = ChannelRegistry()
    for info in pkgutil.iter_modules(package.__path__):
        name = f"{package.__name__}.{info.name}"
        try:
            module = importlib.import_module(name)
            for cls in vars(module).values():
                if (
                    inspect.isclass(cls)
                    and issubclass(cls, ChannelAdapter)
                    and not inspect.isabstract(cls)
                    and cls.__module__ == name
                ):
                    registry.register(cls())
        except Exception:  # noqa: BLE001
            logger.exception("channels: adapter %s could not be loaded", name)
    return registry

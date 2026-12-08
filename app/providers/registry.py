from __future__ import annotations

import importlib
from typing import Callable

from ..config import Settings
from .base import AgentProvider
from .volcengine import VolcengineProvider


class ProviderRegistry:
    def __init__(self, default_name: str):
        self.default_name = default_name
        self._providers: dict[str, AgentProvider] = {}

    def register(self, provider: AgentProvider, name: str | None = None) -> None:
        provider_name = name or provider.name
        if not provider_name or provider_name in self._providers:
            raise ValueError(f"Duplicate or empty provider name: {provider_name!r}")
        self._providers[provider_name] = provider

    def get(self, name: str | None = None) -> AgentProvider:
        provider_name = name or self.default_name
        try:
            return self._providers[provider_name]
        except KeyError as exc:
            raise KeyError(f"Unknown provider {provider_name!r}; available: {', '.join(self.names)}") from exc

    def resolve(self, name: str | None = None) -> tuple[str, AgentProvider]:
        provider_name = name or self.default_name
        return provider_name, self.get(provider_name)

    @property
    def names(self) -> list[str]:
        return sorted(self._providers)


def _load_factory(path: str) -> Callable[[Settings], AgentProvider]:
    module_name, separator, attribute = path.partition(":")
    if not separator:
        raise ValueError(f"Provider adapter {path!r} must use module:factory syntax")
    module = importlib.import_module(module_name)
    factory = getattr(module, attribute)
    if not callable(factory): raise ValueError(f"Provider factory {path!r} is not callable")
    return factory


def load_provider_registry(settings: Settings) -> ProviderRegistry:
    registry = ProviderRegistry(settings.default_agent_provider)
    modelark = VolcengineProvider(
        settings.volcengine_base_url,
        settings.volcengine_api_key,
        settings.proxy_timeout_seconds,
        settings.task_default_cost,
    )
    # byteplus is the international name; volcengine remains as a legacy alias
    # so existing sessions and China-region deployments continue to resolve.
    registry.register(modelark, "byteplus")
    registry.register(modelark, "volcengine")
    for spec in settings.agent_provider_adapters:
        name, separator, factory_path = spec.partition("=")
        if not separator: raise ValueError(f"Provider adapter {spec!r} must use name=module:factory syntax")
        registry.register(_load_factory(factory_path)(settings), name.strip())
    registry.get()  # Fail fast when DEFAULT_AGENT_PROVIDER is not registered.
    return registry

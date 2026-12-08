from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Awaitable, Callable, Protocol


@dataclass
class ProviderResponse:
    """A response already adapted to the public Volcengine-compatible schema."""

    status_code: int
    payload: Any
    headers: dict[str, str] = field(default_factory=dict)
    resource_id: str | None = None
    cost: float | None = None
    task_status: str | None = None

    @property
    def is_error(self) -> bool:
        return self.status_code >= 400


@dataclass
class ProviderStream:
    """A Volcengine-compatible SSE byte stream and its cleanup callback."""

    iterator: AsyncIterator[bytes]
    close: Callable[[], Awaitable[None]]
    status_code: int = 200
    headers: dict[str, str] = field(default_factory=dict)


class ProviderError(Exception):
    def __init__(self, status_code: int, payload: Any, headers: dict[str, str] | None = None):
        super().__init__(str(payload))
        self.status_code = status_code
        self.payload = payload
        self.headers = headers or {}


class AgentProvider(Protocol):
    """Adapter contract. Implementations translate their cloud API to Volcengine semantics."""

    name: str
    default_cost: float

    async def create_session(self, body: dict[str, Any]) -> ProviderResponse: ...
    async def get_session(self, provider_session_id: str) -> ProviderResponse: ...
    async def submit_events(self, provider_session_id: str, body: dict[str, Any]) -> ProviderResponse: ...
    async def list_events(self, provider_session_id: str, params: list[tuple[str, str]]) -> ProviderResponse: ...
    async def stream_events(self, provider_session_id: str, params: list[tuple[str, str]]) -> ProviderStream: ...
    async def terminate_session(self, provider_session_id: str) -> ProviderResponse: ...

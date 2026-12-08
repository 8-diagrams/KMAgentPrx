from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any


@dataclass
class ApiKey:
    id: str
    name: str
    key_hash: str
    key_prefix: str
    created_at: datetime
    revoked_at: datetime | None = None


@dataclass
class Session:
    id: str
    upstream_id: str
    api_key_id: str
    created_at: datetime
    title: str | None = None
    provider: str = "volcengine"

    @property
    def provider_session_id(self) -> str:
        """Cloud-side session ID; upstream_id is retained as the database-compatible field name."""
        return self.upstream_id


@dataclass
class Task:
    id: str
    session_id: str
    upstream_id: str | None
    request_json: str
    response_json: str | None
    status: str
    cost: float
    created_at: datetime
    finished_at: datetime | None = None
    error: str | None = None


@dataclass
class ShareToken:
    id: str
    session_id: str
    token_hash: str
    permission: str
    expires_at: datetime | None
    created_at: datetime

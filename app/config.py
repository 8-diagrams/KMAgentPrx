from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    volcengine_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
    volcengine_api_key: str = ""
    database_url: str = "sqlite:///./data/proxy.db"
    admin_token: str = ""
    downstream_api_keys: tuple[str, ...] = ()
    proxy_timeout_seconds: float = 120.0
    task_default_cost: float = 0.0
    default_agent_provider: str = "volcengine"
    agent_provider_adapters: tuple[str, ...] = ()
    cors_allowed_origins: tuple[str, ...] = ()

    @classmethod
    def from_env(cls) -> "Settings":
        raw_keys = os.getenv("DOWNSTREAM_API_KEYS", "")
        raw_adapters = os.getenv("AGENT_PROVIDER_ADAPTERS", "")
        raw_origins = os.getenv("CORS_ALLOWED_ORIGINS", "")
        return cls(
            volcengine_base_url=os.getenv("VOLCENGINE_BASE_URL", cls.volcengine_base_url).rstrip("/"),
            volcengine_api_key=os.getenv("VOLCENGINE_API_KEY", ""),
            database_url=os.getenv("DATABASE_URL", cls.database_url),
            admin_token=os.getenv("ADMIN_TOKEN", ""),
            downstream_api_keys=tuple(k.strip() for k in raw_keys.split(",") if k.strip()),
            proxy_timeout_seconds=float(os.getenv("PROXY_TIMEOUT_SECONDS", "120")),
            task_default_cost=float(os.getenv("TASK_DEFAULT_COST", "0")),
            default_agent_provider=os.getenv("DEFAULT_AGENT_PROVIDER", "volcengine"),
            agent_provider_adapters=tuple(item.strip() for item in raw_adapters.split(",") if item.strip()),
            cors_allowed_origins=tuple(item.strip() for item in raw_origins.split(",") if item.strip()),
        )


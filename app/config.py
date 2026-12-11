from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    # Field names are retained for compatibility; BYTEPLUS_* is the preferred env prefix.
    volcengine_base_url: str = "https://ark.ap-southeast.bytepluses.com/api/v3"
    volcengine_api_key: str = ""
    byteplus_provider_name: str = "byteplus"
    byteplus_provider_instances: tuple[tuple[str, str, str], ...] = ()
    database_url: str = "sqlite:///./data/proxy.db"
    admin_token: str = ""
    downstream_api_keys: tuple[str, ...] = ()
    proxy_timeout_seconds: float = 120.0
    task_default_cost: float = 0.0
    default_agent_provider: str = "byteplus"
    agent_provider_adapters: tuple[str, ...] = ()
    cors_allowed_origins: tuple[str, ...] = ()
    log_dir: str = "./data/logs"
    log_level: str = "INFO"
    log_rotation: str = "100 MB"

    @classmethod
    def from_env(cls) -> "Settings":
        raw_keys = os.getenv("DOWNSTREAM_API_KEYS", "")
        raw_adapters = os.getenv("AGENT_PROVIDER_ADAPTERS", "")
        raw_byteplus_instances = os.getenv("BYTEPLUS_PROVIDER_INSTANCES", "")
        raw_origins = os.getenv("CORS_ALLOWED_ORIGINS", "")
        modelark_base_url = os.getenv("BYTEPLUS_BASE_URL") or os.getenv("VOLCENGINE_BASE_URL") or cls.volcengine_base_url
        modelark_api_key = os.getenv("BYTEPLUS_API_KEY") or os.getenv("VOLCENGINE_API_KEY", "")
        byteplus_instances: list[tuple[str, str, str]] = []
        for item in (part.strip() for part in raw_byteplus_instances.split(",") if part.strip()):
            name, separator, env_prefix = item.partition("=")
            if not separator or not name.strip() or not env_prefix.strip():
                raise ValueError("BYTEPLUS_PROVIDER_INSTANCES entries must use name=ENV_PREFIX syntax")
            prefix = env_prefix.strip()
            base_url = os.getenv(f"{prefix}_BASE_URL", "").rstrip("/")
            api_key = os.getenv(f"{prefix}_API_KEY", "")
            if not base_url or not api_key:
                raise ValueError(f"{prefix}_BASE_URL and {prefix}_API_KEY are required for BytePlus provider {name.strip()!r}")
            byteplus_instances.append((name.strip(), base_url, api_key))
        return cls(
            volcengine_base_url=modelark_base_url.rstrip("/"),
            volcengine_api_key=modelark_api_key,
            byteplus_provider_name=os.getenv("BYTEPLUS_PROVIDER_NAME", "byteplus").strip() or "byteplus",
            byteplus_provider_instances=tuple(byteplus_instances),
            database_url=os.getenv("DATABASE_URL", cls.database_url),
            admin_token=os.getenv("ADMIN_TOKEN", ""),
            downstream_api_keys=tuple(k.strip() for k in raw_keys.split(",") if k.strip()),
            proxy_timeout_seconds=float(os.getenv("PROXY_TIMEOUT_SECONDS", "120")),
            task_default_cost=float(os.getenv("TASK_DEFAULT_COST", "0")),
            default_agent_provider=os.getenv("DEFAULT_AGENT_PROVIDER", "byteplus"),
            agent_provider_adapters=tuple(item.strip() for item in raw_adapters.split(",") if item.strip()),
            cors_allowed_origins=tuple(item.strip() for item in raw_origins.split(",") if item.strip()),
            log_dir=os.getenv("LOG_DIR", "./data/logs"),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
            log_rotation=os.getenv("LOG_ROTATION", "100 MB"),
        )


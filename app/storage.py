"""Persistence boundary. SQLite is the MVP implementation; other SQL backends can implement Storage."""

from __future__ import annotations

import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Protocol

from .models import ApiKey, Session, ShareToken, Task


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def parse_dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


class Storage(Protocol):
    def ensure_api_key(self, name: str, key_hash: str, prefix: str) -> ApiKey: ...
    def find_api_key(self, key_hash: str) -> ApiKey | None: ...
    def list_api_keys(self) -> list[ApiKey]: ...
    def revoke_api_key(self, key_id: str) -> bool: ...
    def create_session(self, provider_session_id: str, api_key_id: str, title: str | None = None, provider: str = "volcengine") -> Session: ...
    def get_session(self, session_id: str) -> Session | None: ...
    def list_sessions(self, api_key_id: str, limit: int = 50) -> list[Session]: ...
    def create_task(self, session_id: str, request: dict[str, Any]) -> Task: ...
    def update_task(self, task_id: str, **values: Any) -> Task | None: ...
    def get_task(self, task_id: str) -> Task | None: ...
    def get_active_task(self, session_id: str, upstream_id: str | None = None) -> Task | None: ...
    def list_tasks(self, limit: int = 100, status: str | None = None) -> list[Task]: ...
    def create_share(self, session_id: str, token_hash: str, permission: str, expires_at: datetime | None) -> ShareToken: ...
    def find_share(self, token_hash: str) -> ShareToken | None: ...
    def list_history(self, session_id: str) -> list[Task]: ...
    def cost_summary(self) -> dict[str, Any]: ...


class SQLiteStorage:
    def __init__(self, path: str):
        self.path = path
        self._init_db()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._conn() as c:
            c.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS api_keys (
              id TEXT PRIMARY KEY, name TEXT NOT NULL, key_hash TEXT NOT NULL UNIQUE,
              key_prefix TEXT NOT NULL, created_at TEXT NOT NULL, revoked_at TEXT
            );
            CREATE TABLE IF NOT EXISTS sessions (
              id TEXT PRIMARY KEY, upstream_id TEXT NOT NULL, api_key_id TEXT NOT NULL,
              title TEXT, created_at TEXT NOT NULL, provider TEXT NOT NULL DEFAULT 'volcengine'
            );
            CREATE TABLE IF NOT EXISTS tasks (
              id TEXT PRIMARY KEY, session_id TEXT NOT NULL, upstream_id TEXT,
              request_json TEXT NOT NULL, response_json TEXT, status TEXT NOT NULL,
              cost REAL NOT NULL DEFAULT 0, created_at TEXT NOT NULL, finished_at TEXT, error TEXT
            );
            CREATE TABLE IF NOT EXISTS share_tokens (
              id TEXT PRIMARY KEY, session_id TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE,
              permission TEXT NOT NULL, expires_at TEXT, created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_tasks_created ON tasks(created_at DESC);
            """)
            columns = {row["name"] for row in c.execute("PRAGMA table_info(sessions)").fetchall()}
            if "provider" not in columns:
                c.execute("ALTER TABLE sessions ADD COLUMN provider TEXT NOT NULL DEFAULT 'volcengine'")

    @staticmethod
    def _api(row: sqlite3.Row | None) -> ApiKey | None:
        return ApiKey(row["id"], row["name"], row["key_hash"], row["key_prefix"], parse_dt(row["created_at"]), parse_dt(row["revoked_at"])) if row else None

    @staticmethod
    def _session(row: sqlite3.Row | None) -> Session | None:
        return Session(row["id"], row["upstream_id"], row["api_key_id"], parse_dt(row["created_at"]), row["title"], row["provider"] if "provider" in row.keys() else "volcengine") if row else None

    @staticmethod
    def _task(row: sqlite3.Row | None) -> Task | None:
        return Task(row["id"], row["session_id"], row["upstream_id"], row["request_json"], row["response_json"], row["status"], row["cost"], parse_dt(row["created_at"]), parse_dt(row["finished_at"]), row["error"]) if row else None

    def ensure_api_key(self, name: str, key_hash: str, prefix: str) -> ApiKey:
        with self._conn() as c:
            row = c.execute("SELECT * FROM api_keys WHERE key_hash=?", (key_hash,)).fetchone()
            if row:
                return self._api(row)
            ident = str(uuid.uuid4()); created = iso(now())
            c.execute("INSERT INTO api_keys VALUES (?,?,?,?,?,NULL)", (ident, name, key_hash, prefix, created))
            return ApiKey(ident, name, key_hash, prefix, parse_dt(created))

    def find_api_key(self, key_hash: str) -> ApiKey | None:
        with self._conn() as c: return self._api(c.execute("SELECT * FROM api_keys WHERE key_hash=? AND revoked_at IS NULL", (key_hash,)).fetchone())

    def list_api_keys(self) -> list[ApiKey]:
        with self._conn() as c: return [self._api(r) for r in c.execute("SELECT * FROM api_keys ORDER BY created_at DESC").fetchall()]

    def revoke_api_key(self, key_id: str) -> bool:
        with self._conn() as c: return c.execute("UPDATE api_keys SET revoked_at=? WHERE id=? AND revoked_at IS NULL", (iso(now()), key_id)).rowcount > 0

    def create_session(self, provider_session_id: str, api_key_id: str, title: str | None = None, provider: str = "volcengine") -> Session:
        s = Session(str(uuid.uuid4()), provider_session_id, api_key_id, now(), title, provider)
        with self._conn() as c: c.execute("INSERT INTO sessions (id,upstream_id,api_key_id,title,created_at,provider) VALUES (?,?,?,?,?,?)", (s.id, s.upstream_id, s.api_key_id, s.title, iso(s.created_at), s.provider))
        return s

    def get_session(self, session_id: str) -> Session | None:
        with self._conn() as c: return self._session(c.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone())

    def list_sessions(self, api_key_id: str, limit: int = 50) -> list[Session]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM sessions WHERE api_key_id=? ORDER BY created_at DESC LIMIT ?", (api_key_id, min(max(limit, 1), 200))).fetchall()
            return [self._session(row) for row in rows]

    def create_task(self, session_id: str, request: dict[str, Any]) -> Task:
        t = Task(str(uuid.uuid4()), session_id, None, json.dumps(request, ensure_ascii=False), None, "running", 0.0, now())
        with self._conn() as c: c.execute("INSERT INTO tasks VALUES (?,?,?,?,?,?,?,?,?,?)", (t.id,t.session_id,None,t.request_json,None,t.status,t.cost,iso(t.created_at),None,None))
        return t

    def update_task(self, task_id: str, **values: Any) -> Task | None:
        allowed = {"upstream_id", "response_json", "status", "cost", "finished_at", "error"}
        values = {k: (iso(v) if isinstance(v, datetime) else v) for k,v in values.items() if k in allowed}
        if not values: return self.get_task(task_id)
        with self._conn() as c:
            c.execute(f"UPDATE tasks SET {', '.join(k+'=?' for k in values)} WHERE id=?", (*values.values(), task_id))
            return self._task(c.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone())

    def get_task(self, task_id: str) -> Task | None:
        with self._conn() as c: return self._task(c.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone())

    def get_active_task(self, session_id: str, upstream_id: str | None = None) -> Task | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM tasks WHERE session_id=? AND status='running' AND (? IS NULL OR upstream_id=?) ORDER BY created_at DESC LIMIT 1", (session_id, upstream_id, upstream_id)).fetchone()
            return self._task(row)

    def list_tasks(self, limit: int = 100, status: str | None = None) -> list[Task]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM tasks WHERE (? IS NULL OR status=?) ORDER BY created_at DESC LIMIT ?", (status,status,min(limit,500))).fetchall()
            return [self._task(r) for r in rows]

    def create_share(self, session_id: str, token_hash: str, permission: str, expires_at: datetime | None) -> ShareToken:
        s = ShareToken(str(uuid.uuid4()), session_id, token_hash, permission, expires_at, now())
        with self._conn() as c: c.execute("INSERT INTO share_tokens VALUES (?,?,?,?,?,?)", (s.id,s.session_id,s.token_hash,s.permission,iso(s.expires_at),iso(s.created_at)))
        return s

    def find_share(self, token_hash: str) -> ShareToken | None:
        with self._conn() as c:
            row = c.execute("SELECT * FROM share_tokens WHERE token_hash=?", (token_hash,)).fetchone()
            if not row: return None
            s = ShareToken(row["id"],row["session_id"],row["token_hash"],row["permission"],parse_dt(row["expires_at"]),parse_dt(row["created_at"]))
            return None if s.expires_at and s.expires_at < now() else s

    def list_history(self, session_id: str) -> list[Task]:
        with self._conn() as c: return [self._task(r) for r in c.execute("SELECT * FROM tasks WHERE session_id=? ORDER BY created_at", (session_id,)).fetchall()]

    def cost_summary(self) -> dict[str, Any]:
        with self._conn() as c:
            row = c.execute("SELECT COUNT(*) AS count, COALESCE(SUM(cost),0) AS total, COALESCE(SUM(CASE WHEN status='running' THEN 1 ELSE 0 END),0) AS running FROM tasks").fetchone()
            daily = c.execute("SELECT substr(created_at,1,10) AS day, COALESCE(SUM(cost),0) AS cost, COUNT(*) AS tasks FROM tasks GROUP BY day ORDER BY day DESC LIMIT 30").fetchall()
            by_provider = c.execute("SELECT s.provider, COALESCE(SUM(t.cost),0) AS cost, COUNT(*) AS tasks FROM tasks t JOIN sessions s ON s.id=t.session_id GROUP BY s.provider ORDER BY s.provider").fetchall()
            return {"task_count": row["count"], "total_cost": row["total"], "running_tasks": row["running"], "daily": [dict(r) for r in daily], "by_provider": [dict(r) for r in by_provider]}


def create_storage(database_url: str) -> Storage:
    """Database factory: add MySQLStorage/PostgresStorage here without touching API routes."""
    if database_url.startswith("sqlite:///"):
        path = database_url.removeprefix("sqlite:///")
        if path != ":memory:": Path(path).parent.mkdir(parents=True, exist_ok=True)
        return SQLiteStorage(path)
    scheme = database_url.split(":", 1)[0]
    raise ValueError(f"Unsupported database scheme {scheme!r}; implement Storage and register it in create_storage")

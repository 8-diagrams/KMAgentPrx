"""Read-only Session/task usage and model composition report.

Examples::

    python -m app.tools.session_usage list --status succeeded
    python -m app.tools.session_usage usage --session-id <proxy-session-id>
    python -m app.tools.session_usage usage --task-id <local-task-id>

The command resolves a proxy Session ID to the cloud provider Session ID and
calls the provider's ``get_session`` operation.  It never prints credentials
or local request/response payloads.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Mapping
from typing import Any

from ..config import Settings
from ..storage import Storage, create_storage, iso


TERMINAL_STATUSES = {"succeeded", "failed", "interrupted", "cancelled", "canceled", "completed"}


def _number(value: Any) -> int | float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    try:
        if isinstance(value, str) and value.strip():
            parsed = float(value)
            return int(parsed) if parsed.is_integer() else parsed
    except ValueError:
        pass
    return None


def _find_usage(payload: Any) -> dict[str, Any]:
    """Find the first cumulative usage object in a provider response."""
    if isinstance(payload, Mapping):
        usage = payload.get("usage")
        if isinstance(usage, Mapping):
            return dict(usage)
        for key in ("data", "session", "result"):
            found = _find_usage(payload.get(key))
            if found:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = _find_usage(item)
            if found:
                return found
    return {}


def _tool_requests(value: Any) -> int | float:
    total: int | float = 0
    if isinstance(value, Mapping):
        for key, child in value.items():
            if str(key).endswith("requests"):
                amount = _number(child)
                if amount is not None:
                    total += amount
            elif isinstance(child, (Mapping, list)):
                total += _tool_requests(child)
    elif isinstance(value, list):
        for child in value:
            total += _tool_requests(child)
    return total


def _model_refs(value: Any, found: set[str] | None = None) -> list[str]:
    """Collect explicit model identifiers when a provider exposes them."""
    if found is None:
        found = set()
    if isinstance(value, Mapping):
        for key, child in value.items():
            normalized = str(key).lower()
            if normalized in {"model", "model_id", "model_name", "model_endpoint", "model_name_or_id"}:
                if isinstance(child, str) and child.strip():
                    found.add(child.strip())
            elif isinstance(child, (Mapping, list)):
                _model_refs(child, found)
    elif isinstance(value, list):
        for child in value:
            _model_refs(child, found)
    return sorted(found)


def _find_mapping(payload: Any, key: str) -> dict[str, Any]:
    if isinstance(payload, Mapping):
        value = payload.get(key)
        if isinstance(value, Mapping):
            return dict(value)
        for nested_key in ("data", "session", "result"):
            found = _find_mapping(payload.get(nested_key), key)
            if found:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = _find_mapping(item, key)
            if found:
                return found
    return {}


def _find_scalar(payload: Any, key: str) -> Any:
    if isinstance(payload, Mapping):
        if payload.get(key) is not None:
            return payload[key]
        for nested_key in ("data", "session", "result"):
            found = _find_scalar(payload.get(nested_key), key)
            if found is not None:
                return found
    elif isinstance(payload, list):
        for item in payload:
            found = _find_scalar(item, key)
            if found is not None:
                return found
    return None


def _agent(payload: Any) -> dict[str, Any]:
    agent = _find_mapping(payload, "agent")
    if agent:
        return agent
    for key in ("agent_id", "managed_agent_id"):
        identifier = _find_scalar(payload, key)
        if isinstance(identifier, str) and identifier:
            return {"id": identifier}
    return {}


def _model_breakdown(value: Any) -> dict[str, dict[str, int | float]]:
    """Normalize common provider model-usage shapes without inventing data."""
    result: dict[str, dict[str, int | float]] = {}
    if not isinstance(value, Mapping):
        return result
    candidates = []
    for key in ("model_usage", "models", "by_model", "usage_by_model", "model_breakdown"):
        candidate = value.get(key)
        if isinstance(candidate, (Mapping, list)):
            candidates.append(candidate)
        if isinstance(value.get("usage"), Mapping) and isinstance(value["usage"].get(key), (Mapping, list)):
            candidates.append(value["usage"][key])
    for candidate in candidates:
        entries = candidate.items() if isinstance(candidate, Mapping) else enumerate(candidate)
        for name, item in entries:
            if not isinstance(item, Mapping):
                continue
            model = item.get("model") or item.get("model_id") or item.get("model_name") or name
            if not isinstance(model, str) or not model.strip():
                continue
            values: dict[str, int | float] = {}
            for field in ("input_tokens", "output_tokens", "cache_read_input_tokens", "active_seconds", "requests"):
                amount = _number(item.get(field))
                if amount is not None:
                    values[field] = amount
            if values:
                result[model.strip()] = values
    return result


def usage_report(payload: Any, *, proxy_session_id: str, upstream_session_id: str, provider: str) -> dict[str, Any]:
    usage = _find_usage(payload)
    usage_available = bool(usage)
    models = _model_breakdown(payload)
    input_tokens = (_number(usage.get("input_tokens")) or 0) if usage_available else None
    output_tokens = (_number(usage.get("output_tokens")) or 0) if usage_available else None
    cache_read = (_number(usage.get("cache_read_input_tokens")) or 0) if usage_available else None
    cache_creation = usage.get("cache_creation") if isinstance(usage.get("cache_creation"), Mapping) else {}
    cache_written = sum((_number(item) or 0) for item in cache_creation.values()) if usage_available else None
    return {
        "proxy_session_id": proxy_session_id,
        "upstream_session_id": upstream_session_id,
        "provider": provider,
        "status": _find_scalar(payload, "status"),
        "agent": _agent(payload),
        "usage_available": usage_available,
        "tokens": {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens if usage_available else None,
            "cache_read_input_tokens": cache_read,
            "cache_creation_input_tokens": cache_written,
            "uncached_input_tokens": max(0, input_tokens - cache_read - cache_written) if usage_available else None,
        },
        "active_seconds": (_number(usage.get("active_seconds")) or 0) if usage_available else None,
        "server_tool_use": usage.get("server_tool_use", {}),
        "server_tool_requests": _tool_requests(usage.get("server_tool_use", {})) if usage_available else None,
        "model_refs": _model_refs(payload),
        "model_breakdown": models,
        "model_breakdown_available": bool(models),
        "usage": usage,
    }


def task_record(storage: Storage, task: Any) -> dict[str, Any]:
    session = storage.get_session(task.session_id)
    return {
        "task_id": task.id,
        "session_id": task.session_id,
        "upstream_session_id": session.provider_session_id if session else None,
        "upstream_event_id": task.upstream_id,
        "provider": session.provider if session else None,
        "status": task.status,
        "cost": task.cost,
        "created_at": iso(task.created_at),
        "finished_at": iso(task.finished_at),
        "error": task.error,
    }


def list_records(storage: Storage, *, limit: int, status: str | None, session_id: str | None, completed: bool = False) -> list[dict[str, Any]]:
    records = []
    fetch_limit = 500 if completed or session_id else limit
    for task in storage.list_tasks(limit=fetch_limit, status=status):
        if completed and task.status not in TERMINAL_STATUSES:
            continue
        if session_id and task.session_id != session_id:
            continue
        records.append(task_record(storage, task))
    return records[:limit]


async def fetch_usage(storage: Storage, registry: Any, *, session_id: str | None, task_id: str | None, include_raw: bool = False) -> dict[str, Any]:
    if task_id:
        task = storage.get_task(task_id)
        if not task:
            raise ValueError(f"Task not found: {task_id}")
        session_id = task.session_id
    if not session_id:
        raise ValueError("Provide --session-id or --task-id")
    session = storage.get_session(session_id)
    if not session:
        raise ValueError(f"Session not found: {session_id}")
    provider = registry.get(session.provider)
    response = await provider.get_session(session.provider_session_id)
    if response.is_error:
        raise RuntimeError(f"Provider returned HTTP {response.status_code}: {response.payload}")
    report = usage_report(response.payload, proxy_session_id=session.id, upstream_session_id=session.provider_session_id, provider=session.provider)
    report["task_ids"] = [item["task_id"] for item in list_records(storage, limit=500, status=None, session_id=session.id)]
    report["source"] = "provider.get_session"
    report["upstream_request_id"] = response.headers.get("X-Request-Id") or response.headers.get("x-request-id")
    report["note"] = "Session usage is cumulative. Model breakdown is only available when the provider returns model-level usage fields."
    warnings = []
    if not report["usage"]:
        warnings.append("Provider Session response did not contain a usage object; zero token values mean unavailable, not confirmed zero usage.")
    if not report["agent"]:
        warnings.append("Provider Session response did not contain agent or agent_id.")
    report["warnings"] = warnings
    if include_raw:
        report["raw_session_response"] = response.payload
    return report


def _print_table(records: list[dict[str, Any]]) -> None:
    columns = ("task_id", "session_id", "provider", "status", "cost", "created_at")
    print("\t".join(columns))
    for record in records:
        print("\t".join(str(record.get(column) or "") for column in columns))


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description="Read-only BytePlus Session usage and model composition tool")
    root.add_argument("--database", default=os.getenv("DATABASE_URL", "sqlite:///./data/proxy.db"), help="SQLite path or sqlite:/// URL")
    root.add_argument("--format", choices=("json", "jsonl", "table"), default="table")
    sub = root.add_subparsers(dest="command", required=True)
    listing = sub.add_parser("list", help="List local proxy tasks")
    listing.add_argument("--status", help="Filter task status")
    listing.add_argument("--completed", action="store_true", help="Only terminal tasks")
    listing.add_argument("--session-id")
    listing.add_argument("--limit", type=int, default=100)
    usage = sub.add_parser("usage", help="Query cumulative usage for a proxy Session")
    usage.add_argument("--session-id")
    usage.add_argument("--task-id")
    usage.add_argument("--include-raw", action="store_true", help="Include the upstream Session response for schema diagnosis")
    return root


def main(argv: list[str] | None = None) -> int:
    arguments = parser().parse_args(argv)
    try:
        settings = Settings.from_env()
        storage = create_storage(arguments.database)
        if arguments.command == "list":
            records = list_records(storage, limit=min(max(arguments.limit, 1), 500), status=arguments.status, session_id=arguments.session_id, completed=arguments.completed)
            if arguments.format == "table":
                _print_table(records)
            elif arguments.format == "json":
                print(json.dumps(records, ensure_ascii=False, indent=2))
            else:
                for record in records:
                    print(json.dumps(record, ensure_ascii=False, separators=(",", ":")))
            return 0
        from ..providers.base import ProviderError
        from ..providers.registry import load_provider_registry

        registry = load_provider_registry(settings)
        try:
            report = asyncio.run(fetch_usage(storage, registry, session_id=arguments.session_id, task_id=arguments.task_id, include_raw=arguments.include_raw))
        except ProviderError as error:
            raise RuntimeError(f"Provider returned HTTP {error.status_code}: {error.payload}") from error
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError, RuntimeError, KeyError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

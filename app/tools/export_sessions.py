from __future__ import annotations

import argparse
import csv
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any, TextIO
from urllib.parse import quote


def database_path(value: str) -> Path:
    if value.startswith("sqlite:///"):
        value = value.removeprefix("sqlite:///")
    elif "://" in value:
        raise ValueError("Only SQLite databases are supported by this export tool")
    return Path(value).expanduser().resolve()


def open_read_only(value: str) -> sqlite3.Connection:
    path = database_path(value)
    if not path.is_file():
        raise FileNotFoundError(f"SQLite database not found: {path}")
    connection = sqlite3.connect(f"file:{quote(str(path), safe='/')}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    return connection


def extract_sessions(
    connection: sqlite3.Connection,
    *,
    session_id: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 1000,
    include_tasks: bool = False,
) -> list[dict[str, Any]]:
    conditions: list[str] = []
    parameters: list[Any] = []
    if session_id:
        conditions.append("s.id = ?")
        parameters.append(session_id)
    if since:
        conditions.append("s.created_at >= ?")
        parameters.append(since)
    if until:
        conditions.append("s.created_at < ?")
        parameters.append(until)
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    parameters.append(min(max(limit, 1), 100_000))
    rows = connection.execute(
        f"""
        SELECT
          s.id AS session_id,
          s.upstream_id AS upstream_session_id,
          s.provider,
          s.title,
          s.created_at,
          COUNT(t.id) AS task_count,
          COALESCE(SUM(t.cost), 0) AS total_cost,
          COALESCE(SUM(CASE WHEN t.status = 'running' THEN 1 ELSE 0 END), 0) AS running_tasks,
          MAX(t.created_at) AS last_task_at,
          (SELECT latest.status FROM tasks latest WHERE latest.session_id = s.id ORDER BY latest.created_at DESC LIMIT 1) AS latest_task_status
        FROM sessions s
        LEFT JOIN tasks t ON t.session_id = s.id
        {where}
        GROUP BY s.id
        ORDER BY s.created_at DESC
        LIMIT ?
        """,
        parameters,
    ).fetchall()
    records = [dict(row) for row in rows]
    if include_tasks:
        for record in records:
            task_rows = connection.execute(
                """
                SELECT id AS task_id, upstream_id AS upstream_event_id, status, cost,
                       created_at, finished_at, error
                FROM tasks WHERE session_id = ? ORDER BY created_at
                """,
                (record["session_id"],),
            ).fetchall()
            record["tasks"] = [dict(task) for task in task_rows]
    return records


def write_records(records: list[dict[str, Any]], output: TextIO, output_format: str) -> None:
    if output_format == "json":
        json.dump(records, output, ensure_ascii=False, indent=2)
        output.write("\n")
        return
    if output_format == "jsonl":
        for record in records:
            output.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
        return
    fieldnames = [
        "session_id", "upstream_session_id", "provider", "title", "created_at",
        "task_count", "total_cost", "running_tasks", "last_task_at", "latest_task_status", "tasks",
    ]
    writer = csv.DictWriter(output, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for record in records:
        row = dict(record)
        if "tasks" in row:
            row["tasks"] = json.dumps(row["tasks"], ensure_ascii=False, separators=(",", ":"))
        writer.writerow(row)


def parser() -> argparse.ArgumentParser:
    result = argparse.ArgumentParser(description="Read-only export of KMAgentPrx sessions from SQLite")
    result.add_argument("--database", default=os.getenv("DATABASE_URL", "sqlite:///./data/proxy.db"), help="SQLite path or sqlite:/// URL")
    result.add_argument("--format", choices=("jsonl", "json", "csv"), default="jsonl")
    result.add_argument("--output", default="-", help="Output file, or - for stdout")
    result.add_argument("--session-id")
    result.add_argument("--since", help="Include sessions created at or after this ISO-8601 timestamp")
    result.add_argument("--until", help="Include sessions created before this ISO-8601 timestamp")
    result.add_argument("--limit", type=int, default=1000)
    result.add_argument("--include-tasks", action="store_true", help="Include task metadata; request/response payloads remain excluded")
    return result


def main() -> int:
    arguments = parser().parse_args()
    try:
        with closing(open_read_only(arguments.database)) as connection:
            records = extract_sessions(
                connection,
                session_id=arguments.session_id,
                since=arguments.since,
                until=arguments.until,
                limit=arguments.limit,
                include_tasks=arguments.include_tasks,
            )
        if arguments.output == "-":
            write_records(records, sys.stdout, arguments.format)
        else:
            with Path(arguments.output).expanduser().open("w", encoding="utf-8", newline="") as output:
                write_records(records, output, arguments.format)
    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

import tempfile
import unittest
import sqlite3
from datetime import timedelta
from pathlib import Path

from app.storage import SQLiteStorage, now


class StorageTest(unittest.TestCase):
    def test_sqlite_storage_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            storage = SQLiteStorage(str(Path(directory) / "proxy.db"))
            key = storage.ensure_api_key("test", "hash", "ak_test")
            self.assertEqual(storage.find_api_key("hash").id, key.id)
            session = storage.create_session("upstream-session", key.id, "demo")
            other_key = storage.ensure_api_key("other", "other-hash", "ak_other")
            storage.create_session("other-upstream", other_key.id, "other")
            self.assertEqual([item.id for item in storage.list_sessions(key.id)], [session.id])
            task = storage.create_task(session.id, {"type": "user.message"})
            storage.update_task(task.id, upstream_id="event-1", status="succeeded", cost=1.25, finished_at=now())
            self.assertEqual(storage.get_task(task.id).status, "succeeded")
            self.assertEqual(storage.cost_summary()["total_cost"], 1.25)
            share = storage.create_share(session.id, "share-hash", "view", now() + timedelta(hours=1))
            self.assertEqual(storage.find_share("share-hash").id, share.id)

    def test_existing_database_is_migrated_to_provider_column(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "old.db")
            connection = sqlite3.connect(path)
            connection.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY, upstream_id TEXT NOT NULL, api_key_id TEXT NOT NULL, title TEXT, created_at TEXT NOT NULL)")
            connection.execute("INSERT INTO sessions VALUES ('s1','up1','key1','old','2026-01-01T00:00:00+00:00')")
            connection.commit(); connection.close()
            storage = SQLiteStorage(path)
            self.assertEqual(storage.get_session("s1").provider, "volcengine")

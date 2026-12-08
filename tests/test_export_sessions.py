import io
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from app.storage import SQLiteStorage, now
from app.tools.export_sessions import extract_sessions, open_read_only, write_records


class ExportSessionsTest(unittest.TestCase):
    def test_read_only_session_export_excludes_payloads(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "proxy.db"
            storage = SQLiteStorage(str(path))
            key = storage.ensure_api_key("client", "secret-hash", "ak_test")
            session = storage.create_session("upstream-session", key.id, "demo", "byteplus")
            task = storage.create_task(session.id, {"events": [{"content": "sensitive prompt"}]})
            storage.update_task(task.id, upstream_id="event-1", status="succeeded", cost=1.5, finished_at=now())

            with closing(open_read_only(str(path))) as connection:
                records = extract_sessions(connection, include_tasks=True)

            self.assertEqual(records[0]["session_id"], session.id)
            self.assertEqual(records[0]["upstream_session_id"], "upstream-session")
            self.assertEqual(records[0]["total_cost"], 1.5)
            self.assertEqual(records[0]["tasks"][0]["upstream_event_id"], "event-1")
            self.assertNotIn("request_json", records[0]["tasks"][0])
            self.assertNotIn("response_json", records[0]["tasks"][0])

            output = io.StringIO()
            write_records(records, output, "jsonl")
            exported = json.loads(output.getvalue())
            self.assertNotIn("sensitive prompt", json.dumps(exported))

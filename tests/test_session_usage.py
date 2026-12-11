import asyncio
import tempfile
import unittest
from pathlib import Path

from app.providers.base import ProviderResponse
from app.providers.registry import ProviderRegistry
from app.storage import SQLiteStorage, now
from app.tools.session_usage import fetch_usage, list_records, usage_report


class SessionUsageTest(unittest.TestCase):
    def test_usage_report_normalizes_tokens_tools_and_models(self):
        report = usage_report(
            {
                "status": "idle",
                "agent": {"id": "agent-1", "version": 2},
                "model_id": "seed-model",
                "usage": {
                    "input_tokens": 1000,
                    "output_tokens": 120,
                    "cache_read_input_tokens": 200,
                    "cache_creation": {"ephemeral_5m_input_tokens": 100},
                    "active_seconds": 12.5,
                    "server_tool_use": {"web_search_requests": 2, "web_fetch_requests": 1},
                    "model_usage": {"seed-model": {"input_tokens": 1000, "output_tokens": 120}},
                },
            },
            proxy_session_id="proxy-1",
            upstream_session_id="upstream-1",
            provider="byteplus",
        )

        self.assertEqual(report["tokens"]["total_tokens"], 1120)
        self.assertEqual(report["tokens"]["uncached_input_tokens"], 700)
        self.assertEqual(report["server_tool_requests"], 3)
        self.assertTrue(report["usage_available"])
        self.assertEqual(report["model_refs"], ["seed-model"])
        self.assertTrue(report["model_breakdown_available"])
        self.assertEqual(report["agent"]["id"], "agent-1")

    def test_lists_tasks_and_fetches_usage_by_task_id(self):
        with tempfile.TemporaryDirectory() as directory:
            storage = SQLiteStorage(str(Path(directory) / "proxy.db"))
            key = storage.ensure_api_key("client", "hash", "ak_test")
            session = storage.create_session("upstream-session", key.id, "demo", "fake")
            running = storage.create_task(session.id, {"events": []})
            completed = storage.create_task(session.id, {"events": []})
            storage.update_task(completed.id, status="succeeded", finished_at=now())

            records = list_records(storage, limit=100, status=None, session_id=None, completed=True)
            self.assertEqual([item["task_id"] for item in records], [completed.id])
            self.assertNotIn(running.id, [item["task_id"] for item in records])

            class FakeProvider:
                name = "fake"
                default_cost = 0.0

                async def get_session(self, provider_session_id):
                    self.requested = provider_session_id
                    return ProviderResponse(
                        200,
                        {"id": provider_session_id, "status": "idle", "usage": {"input_tokens": 9, "output_tokens": 3}},
                        {"X-Request-Id": "request-1"},
                    )

            registry = ProviderRegistry("fake")
            provider = FakeProvider()
            registry.register(provider)
            report = asyncio.run(fetch_usage(storage, registry, session_id=None, task_id=completed.id, include_raw=True))

            self.assertEqual(provider.requested, "upstream-session")
            self.assertEqual(report["proxy_session_id"], session.id)
            self.assertEqual(report["tokens"]["total_tokens"], 12)
            self.assertEqual(report["upstream_request_id"], "request-1")
            self.assertEqual(report["raw_session_response"]["status"], "idle")

    def test_missing_usage_is_reported_as_unavailable(self):
        report = usage_report(
            {"status": "idle", "agent_id": "agent-legacy"},
            proxy_session_id="proxy-1",
            upstream_session_id="upstream-1",
            provider="volcengine",
        )

        self.assertFalse(report["usage_available"])
        self.assertIsNone(report["tokens"]["total_tokens"])
        self.assertIsNone(report["active_seconds"])
        self.assertEqual(report["agent"]["id"], "agent-legacy")


if __name__ == "__main__":
    unittest.main()

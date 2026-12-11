import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

import app.main as main
from app.providers.base import ProviderResponse, ProviderStream
from app.providers.registry import ProviderRegistry
from app.storage import SQLiteStorage


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.storage = SQLiteStorage(str(Path(self.temp.name) / "proxy.db"))
        main.storage = self.storage
        self.raw_key = "ak_test-secret"
        self.key = self.storage.ensure_api_key("client", main.key_digest(self.raw_key), "ak_test")

        class FakeProvider:
            name = "fake"
            default_cost = 0.0
            stream_closed = False
            async def create_session(self, body): return ProviderResponse(200, {"id": "upstream-session", "status": "active"}, {"X-Request-Id": "upstream-create-request"}, resource_id="upstream-session")
            async def get_session(self, session_id): return ProviderResponse(200, {"id": session_id, "status": "running", "title": "demo"}, resource_id=session_id)
            async def submit_events(self, session_id, body): return ProviderResponse(200, {"data": [{"id": "upstream-event", "type": "user.message", "content": None}]}, resource_id="upstream-event")
            async def list_events(self, session_id, params): return ProviderResponse(200, {"session_id": "upstream-session", "events": []})
            async def stream_events(self, session_id, params):
                async def chunks():
                    yield b'id: progress-1\ndata: {"id":"progress-1","type":"agent.message"}\n\n'
                async def close(): self.stream_closed = True
                return ProviderStream(chunks(), close)
            async def terminate_session(self, session_id): return ProviderResponse(204, None)

        self.original_providers = main.providers
        main.providers = ProviderRegistry("fake")
        self.fake_provider = FakeProvider()
        main.providers.register(self.fake_provider)
        self.client = TestClient(main.app)

    def tearDown(self):
        self.client.close()
        main.providers = self.original_providers
        self.temp.cleanup()

    @property
    def auth(self):
        return {"Authorization": f"Bearer {self.raw_key}"}

    def test_session_event_share_admin_flow(self):
        created = self.client.post("/sessions", headers=self.auth, json={"title": "demo"})
        self.assertEqual(created.status_code, 200)
        self.assertTrue(created.headers["x-request-id"])
        self.assertEqual(created.headers["x-upstream-request-id"], "upstream-create-request")
        session_id = created.json()["id"]
        self.assertNotEqual(session_id, "upstream-session")
        self.assertEqual(self.storage.get_session(session_id).provider, "fake")

        sessions = self.client.get("/sessions", headers=self.auth)
        self.assertEqual(sessions.status_code, 200)
        self.assertEqual(sessions.json()["data"][0]["id"], session_id)

        detail = self.client.get(f"/sessions/{session_id}", headers=self.auth)
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json()["id"], session_id)
        self.assertEqual(detail.json()["status"], "running")

        event = self.client.post(f"/sessions/{session_id}/events", headers=self.auth, json={"type": "user.message", "content": "hello"})
        self.assertEqual(event.status_code, 200)
        self.assertEqual(event.json()["data"][0]["id"], "upstream-event")
        task = self.storage.list_tasks()[0]
        self.assertEqual(task.status, "running")
        self.assertEqual(task.upstream_id, "upstream-event")

        shared = self.client.post(f"/sessions/{session_id}/share", headers=self.auth, json={"permission": "view"})
        self.assertEqual(shared.status_code, 200)
        share_auth = {"Authorization": f"Bearer {shared.json()['token']}"}
        self.assertEqual(self.client.get(f"/sessions/{session_id}", headers=share_auth).status_code, 200)
        self.assertEqual(self.client.get(f"/sessions/{session_id}/events", headers=share_auth).status_code, 200)
        self.assertEqual(self.client.post(f"/sessions/{session_id}/events", headers=share_auth, json={"type": "user.message"}).status_code, 403)

        stream = self.client.get(f"/sessions/{session_id}/events/stream", headers=share_auth)
        self.assertIn("progress-1", stream.text)
        self.assertTrue(self.fake_provider.stream_closed)

        tasks = self.client.get("/admin/api/tasks").json()["items"]
        self.assertEqual(len(tasks), 1)
        self.assertEqual(tasks[0]["provider"], "fake")
        interrupted = self.client.post(f"/admin/api/tasks/{task.id}/interrupt")
        self.assertEqual(interrupted.status_code, 200)
        self.assertEqual(interrupted.json()["task"]["status"], "interrupted")
        self.assertEqual(self.client.get("/admin/api/costs").status_code, 200)

    def test_authentication_required(self):
        response = self.client.post("/sessions", json={})
        self.assertEqual(response.status_code, 401)

    def test_browser_client_is_served(self):
        response = self.client.get("/client")
        self.assertEqual(response.status_code, 200)
        self.assertIn("BytePlus Knowledge Video Client", response.text)
        self.assertIn("系统 API Key", response.text)
        self.assertIn("API Base URL", response.text)
        self.assertIn("Agent 运行中，继续发送", response.text)
        self.assertIn("const needsPollingFallback = !state.streamReady", response.text)
        self.assertIn("setTimeout(tick, 10000)", response.text)
        self.assertIn("jumpLatest", response.text)
        self.assertIn("live-activity", response.text)
        self.assertNotIn("Session 状态更新：", response.text)
        self.assertIn("dispatchSsePayload", response.text)
        self.assertIn("agent.message", response.text)
        self.assertIn("scheduleStreamReconnect", response.text)
        self.assertIn("choice-list", response.text)
        self.assertIn("artifacts-panel", response.text)
        self.assertIn("历史会话", response.text)
        self.assertIn("image-gallery", response.text)
        self.assertIn("Agent 返回了图片", response.text)
        self.assertIn("video-gallery", response.text)
        self.assertIn("Agent 返回了视频", response.text)
        self.assertIn("打开视频", response.text)
        self.assertEqual(self.client.get("/client.html").status_code, 200)

        root = self.client.get("/", follow_redirects=False)
        self.assertEqual(root.status_code, 307)
        self.assertEqual(root.headers["location"], "/client")

    def test_unknown_provider_is_rejected(self):
        response = self.client.post("/sessions", headers={**self.auth, "X-Agent-Provider": "missing"}, json={})
        self.assertEqual(response.status_code, 400)

    def test_downstream_client_can_list_provider_choices(self):
        main.providers.register(self.fake_provider, "other-cloud")
        response = self.client.get("/providers", headers=self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["default"], "fake")
        self.assertEqual([item["id"] for item in response.json()["data"]], ["fake", "other-cloud"])
        self.assertEqual(self.client.get("/providers").status_code, 401)

    def test_provider_alias_is_persisted(self):
        main.providers.register(self.fake_provider, "other-cloud")
        response = self.client.post("/sessions", headers={**self.auth, "X-Agent-Provider": "other-cloud"}, json={})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.storage.get_session(response.json()["id"]).provider, "other-cloud")

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from src.api.app import create_app
from src.config import Settings

PROJECT_ROOT = Path(__file__).resolve().parent.parent
KB_DIR = PROJECT_ROOT / "data" / "kb"


class TestAPIErrors(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        settings = Settings(
            data_dir=PROJECT_ROOT / "data",
            db_path=Path(self.tmpdir.name) / "api.db",
            api_key="test-secret-key",
        )
        self.app = create_app(settings)
        self.transport = httpx.ASGITransport(app=self.app)

    async def asyncTearDown(self) -> None:
        self.tmpdir.cleanup()

    async def test_ready_fails_without_index_or_database(self) -> None:
        async with httpx.AsyncClient(transport=self.transport, base_url="http://test") as client:
            with patch.object(self.app.state.ticket_store, "ping", return_value=False):
                r = await client.get("/ready")
                self.assertEqual(r.status_code, 503)
                self.assertFalse(r.json()["database_ok"])

            self.app.state.rag_engine.chunks.clear()
            r = await client.get("/ready")
            self.assertEqual(r.status_code, 503)
            self.assertFalse(r.json()["ready"])

    async def test_unhandled_error_returns_request_id(self) -> None:
        headers = {"X-API-Key": "test-secret-key", "X-Request-ID": "req-123"}
        async with httpx.AsyncClient(transport=self.transport, base_url="http://test") as client:
            with patch.object(self.app.state.orchestrator, "run", side_effect=RuntimeError("boom")):
                r = await client.post("/api/v1/agent/run", headers=headers, json={"query": "hello"})
            self.assertEqual(r.status_code, 500)
            self.assertEqual(r.json()["request_id"], "req-123")

            await client.get("/does-not-exist")
            m = (await client.get("/api/v1/metrics", headers=headers)).json()
            self.assertIn("unmatched", m["requests"])
            self.assertNotIn("/does-not-exist", m["requests"])

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import httpx

from src.api.app import create_app
from src.config import Settings

PROJECT_ROOT = Path(__file__).resolve().parent.parent
KB_DIR = PROJECT_ROOT / "data" / "kb"


class TestConsoleSafety(unittest.IsolatedAsyncioTestCase):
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

    async def test_doc_id_is_restricted(self) -> None:
        headers = {"X-API-Key": "test-secret-key"}
        async with httpx.AsyncClient(transport=self.transport, base_url="http://test") as client:
            r = await client.post(
                "/api/v1/rag/ingest",
                headers=headers,
                json={"doc_id": "bad id!", "title": "t", "content": "some valid content"},
            )
            self.assertEqual(r.status_code, 422)
            ui = await client.get("/")
            self.assertNotIn("innerHTML", ui.text)

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import httpx

from src.api.app import create_app
from src.config import Settings

PROJECT_ROOT = Path(__file__).resolve().parent.parent
KB_DIR = PROJECT_ROOT / "data" / "kb"


class TestServiceReset(unittest.IsolatedAsyncioTestCase):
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

    async def test_service_reset(self) -> None:
        headers = {"X-API-Key": "test-secret-key"}
        run = {"query": "app-service-api 503, please remediate", "auto_remediate": True}
        async with httpx.AsyncClient(transport=self.transport, base_url="http://test") as client:
            first = (await client.post("/api/v1/agent/run", headers=headers, json=run)).json()
            second = (await client.post("/api/v1/agent/run", headers=headers, json=run)).json()
            self.assertEqual(len(first["actions_taken"]), 2)
            self.assertEqual(second["actions_taken"], [])

            r = await client.post("/api/v1/dev/reset-services", headers=headers)
            self.assertEqual(r.json()["services"]["app-service-api"], "degraded")
            third = (await client.post("/api/v1/agent/run", headers=headers, json=run)).json()
            self.assertEqual(len(third["actions_taken"]), 2)

        prod = create_app(
            Settings(app_env="prod", data_dir=PROJECT_ROOT / "data", db_path=Path(self.tmpdir.name) / "p.db")
        )
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=prod), base_url="http://test") as client:
            r = await client.post("/api/v1/dev/reset-services")
            self.assertEqual(r.status_code, 404)

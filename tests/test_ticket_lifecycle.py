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


class TestTicketLifecycle(unittest.IsolatedAsyncioTestCase):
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

    async def test_ticket_lifecycle_and_validation(self) -> None:
        headers = {"X-API-Key": "test-secret-key"}
        store = self.app.state.ticket_store
        with self.assertRaises(ValueError):
            store.create_ticket("t", "P9", "s")
        with self.assertRaises(ValueError):
            store.list_tickets(status="bogus")
        ticket = store.create_ticket("Incident", "p2", "summary")
        store.create_ticket("Other", "P3", "summary")

        async with httpx.AsyncClient(transport=self.transport, base_url="http://test") as client:
            r = await client.get("/api/v1/tickets?limit=1", headers=headers)
            self.assertEqual(r.json()["count"], 1)
            r = await client.get("/api/v1/tickets?status=bogus", headers=headers)
            self.assertEqual(r.status_code, 422)

            r = await client.patch(
                f"/api/v1/tickets/{ticket['ticket_id']}", headers=headers, json={"status": "resolved"}
            )
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["status"], "resolved")
            r = await client.get("/api/v1/tickets?status=resolved", headers=headers)
            self.assertEqual(r.json()["tickets"][0]["ticket_id"], ticket["ticket_id"])

            r = await client.patch("/api/v1/tickets/INC-MISSING", headers=headers, json={"status": "closed"})
            self.assertEqual(r.status_code, 404)

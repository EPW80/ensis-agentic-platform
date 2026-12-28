from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path

import httpx

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestAzureFunctions(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        spec = importlib.util.spec_from_file_location(
            "function_app", PROJECT_ROOT / "azure" / "functions" / "function_app.py"
        )
        cls.fn = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.fn)

    def _client(self, handler) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(handler))

    async def test_webhook_validation_and_mapping(self) -> None:
        sent: list[dict] = []

        def handler(request: httpx.Request) -> httpx.Response:
            sent.append(json.loads(request.content))
            return httpx.Response(200, json={"status": "completed"})

        alert = {
            "schemaId": "azureMonitorCommonAlertSchema",
            "data": {
                "essentials": {
                    "alertRule": "High latency",
                    "description": "p95 above 500ms",
                    "monitorCondition": "Fired",
                    "configurationItems": ["ensisagent-oai-prod-abc"],
                }
            },
        }
        async with self._client(handler) as client:
            self.assertEqual((await self.fn.dispatch_incident([], client))[0], 400)
            self.assertEqual((await self.fn.dispatch_incident({"service": "x"}, client))[0], 400)
            self.assertEqual((await self.fn.dispatch_incident(alert, client))[0], 200)
            alert["data"]["essentials"]["monitorCondition"] = "Resolved"
            self.assertEqual((await self.fn.dispatch_incident(alert, client))[0], 202)

        self.assertEqual(len(sent), 1)
        self.assertTrue(sent[0]["auto_remediate"])
        self.assertIn("azure-openai: High latency: p95 above 500ms", sent[0]["query"])

    async def test_webhook_returns_502_when_api_unreachable(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        async with self._client(handler) as client:
            status, _ = await self.fn.dispatch_incident({"service": "azure-openai", "alert": "429"}, client)
        self.assertEqual(status, 502)

    async def test_audit_checks_status_codes(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/ready":
                return httpx.Response(200, json={"ready": True})
            return httpx.Response(401, json={"detail": "nope"})

        async with self._client(handler) as client:
            with self.assertRaises(httpx.HTTPStatusError):
                await self.fn.run_audit(client)

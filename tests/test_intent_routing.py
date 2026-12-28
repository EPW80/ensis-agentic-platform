from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.agents.mcp_bridge import MCPToolBridge
from src.agents.orchestrator import MultiAgentOrchestrator
from src.config import Settings
from src.llm.provider import LLMProvider, LLMResponse
from src.mcp_server.server import build_mcp_server
from src.rag.engine import HybridRAGEngine
from src.storage.tickets import TicketStore

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestIntentRouting(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test.db"
        self.rag = HybridRAGEngine()
        self.rag.ingest_directory(PROJECT_ROOT / "data" / "kb")
        self.tickets = TicketStore(self.db_path)
        self.bridge = MCPToolBridge(build_mcp_server(self.rag, self.tickets))
        self.llm = LLMProvider(Settings(data_dir=PROJECT_ROOT / "data", db_path=self.db_path))
        self.orchestrator = MultiAgentOrchestrator(self.bridge, self.llm)

    async def asyncTearDown(self) -> None:
        self.tmpdir.cleanup()

    def test_intent_routing(self) -> None:
        cases = [
            ("What is our incident response policy?", "knowledge_rag", None),
            ("What does HTTP 429 mean?", "knowledge_rag", "azure-openai"),
            ("How do I create a ticket?", "knowledge_rag", None),
            ("azure-openai has high latency and is throttled", "sre_operations", "azure-openai"),
            ("Azure OpenAI is throttled; fix openai", "sre_operations", "azure-openai"),
            ("azure-functions-indexer has high latency", "sre_operations", "azure-functions-indexer"),
            (
                "Incident alert on azure-openai: High latency detected on service",
                "sre_operations",
                "azure-openai",
            ),
            ("translate this ticket", "sre_operations", None),
            ("HTTP 503 errors, please remediate", "sre_operations", "app-service-api"),
        ]
        for query, intent, service in cases:
            with self.subTest(query=query):
                self.assertEqual(self.orchestrator._classify_intent(query), (intent, service))

    async def test_unknown_service_skips_remediation(self) -> None:
        result = await self.orchestrator.run("There is an outage, please remediate", auto_remediate=True)
        self.assertEqual(result.intent, "sre_operations")
        self.assertEqual(result.actions_taken, [])
        self.assertIn("Which service do you mean", result.answer)

    async def test_multiple_services_do_not_remediate_the_first_mention(self) -> None:
        async def fake_complete(system_prompt: str, user_prompt: str) -> LLMResponse:
            return LLMResponse("The services have been checked.", "azure_openai", "test", 1, 1)

        with patch.object(self.llm, "complete", side_effect=fake_complete):
            result = await self.orchestrator.run(
                "azure-openai is fine; app-service-api is returning 503, please remediate",
                auto_remediate=True,
            )
        self.assertEqual(result.intent, "sre_operations")
        self.assertEqual(result.actions_taken, [])
        self.assertEqual(self.tickets.list_tickets(), [])
        self.assertIn("Which service do you mean", result.answer)

    def test_multiple_symptoms_do_not_select_a_service(self) -> None:
        self.assertEqual(
            self.orchestrator._classify_intent("503 and 429 errors, please remediate"),
            ("sre_operations", None),
        )

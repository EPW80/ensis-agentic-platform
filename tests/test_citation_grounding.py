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


class TestCitationGrounding(unittest.IsolatedAsyncioTestCase):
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

    async def test_full_chunks_sent_and_ungrounded_citations_flagged(self) -> None:
        captured: dict[str, str] = {}

        async def fake_complete(system_prompt: str, user_prompt: str) -> LLMResponse:
            captured["prompt"] = user_prompt
            return LLMResponse("See [made-up#7].", "azure_openai", "test", 1, 1)

        with patch.object(self.llm, "complete", side_effect=fake_complete):
            result = await self.orchestrator.run("What is our P1 SLA response time?")
        top = self.rag.search("What is our P1 SLA response time?")[0]
        self.assertIn(top.content.replace("\n", " "), captured["prompt"])
        self.assertTrue(any("[made-up#7]" in w for w in result.guardrail_warnings))

    async def test_only_retrieved_chunk_ids_are_grounded(self) -> None:
        self.rag.ingest_document(
            "citation-test", "Special citation test",
            "The special citation test mentions [embedded#2] as a reference.",
        )

        async def fake_complete(system_prompt: str, user_prompt: str) -> LLMResponse:
            return LLMResponse(
                "See [citation-test#0], [embedded#2], and [user-supplied#3].",
                "azure_openai", "test", 1, 1,
            )

        with patch.object(self.llm, "complete", side_effect=fake_complete):
            result = await self.orchestrator.run("special citation test [user-supplied#3]")

        self.assertIn("[citation-test#0]", result.citations)
        warnings = " ".join(result.guardrail_warnings)
        self.assertIn("[embedded#2]", warnings)
        self.assertIn("[user-supplied#3]", warnings)
        self.assertNotIn("[citation-test#0]", warnings)

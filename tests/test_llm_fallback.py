from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from src.agents.mcp_bridge import MCPToolBridge
from src.agents.orchestrator import MultiAgentOrchestrator
from src.config import Settings
from src.llm.provider import LLMProvider
from src.mcp_server.server import build_mcp_server
from src.rag.engine import HybridRAGEngine
from src.storage.tickets import TicketStore

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestLLMFallback(unittest.IsolatedAsyncioTestCase):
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

    async def test_llm_failure_falls_back_and_keeps_actions(self) -> None:
        create = AsyncMock(side_effect=ConnectionError("unreachable"))
        self.llm._azure_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create))
        )
        with patch("src.llm.provider.asyncio.sleep", new=AsyncMock()):
            result = await self.orchestrator.run("app-service-api 503, please remediate", auto_remediate=True)
        self.assertEqual(create.await_count, 3)
        self.assertEqual(result.provider, "local_deterministic")
        self.assertEqual(len(result.actions_taken), 2)
        self.assertTrue(any("fallback" in w for w in result.guardrail_warnings))

    async def test_llm_does_not_retry_permanent_errors(self) -> None:
        create = AsyncMock(side_effect=ValueError("bad request"))
        self.llm._azure_client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create))
        )
        resp = await self.llm.complete("system", "user")
        self.assertEqual(create.await_count, 1)
        self.assertIsNotNone(resp.fallback_reason)

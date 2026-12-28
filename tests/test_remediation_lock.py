from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from src.agents.mcp_bridge import MCPToolBridge
from src.agents.orchestrator import MultiAgentOrchestrator
from src.config import Settings
from src.llm.provider import LLMProvider
from src.mcp_server.server import build_mcp_server
from src.rag.engine import HybridRAGEngine
from src.storage.tickets import TicketStore

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestRemediationLock(unittest.IsolatedAsyncioTestCase):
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

    async def test_concurrent_requests_remediate_once(self) -> None:
        results = await asyncio.gather(
            *[
                self.orchestrator.run("app-service-api 503, please remediate", auto_remediate=True)
                for _ in range(5)
            ]
        )
        remediations = [a for r in results for a in r.actions_taken if "action" in a]
        self.assertEqual(len(remediations), 1)
        self.assertEqual(len(self.tickets.list_tickets()), 1)

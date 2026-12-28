from __future__ import annotations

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


class TestScopedPlaybooks(unittest.IsolatedAsyncioTestCase):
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

    async def test_playbooks_are_scoped_to_services(self) -> None:
        rejected = await self.bridge.invoke(
            "run_remediation_playbook", {"service_name": "azure-openai", "action": "scale_out"}
        )
        self.assertFalse(rejected["output"]["executed"])

        rotated = await self.bridge.invoke(
            "run_remediation_playbook",
            {"service_name": "azure-functions-indexer", "action": "rotate_webhook_secret"},
        )
        self.assertTrue(rotated["output"]["executed"])
        self.assertIn("webhook_secret_rotated_at", rotated["output"]["post_state"])

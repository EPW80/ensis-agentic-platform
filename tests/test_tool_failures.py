from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.agents.mcp_bridge import MCPToolBridge
from src.agents.orchestrator import MultiAgentOrchestrator
from src.config import Settings
from src.llm.provider import LLMProvider
from src.mcp_server.server import build_mcp_server
from src.rag.engine import HybridRAGEngine
from src.storage.tickets import TicketStore

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestToolFailures(unittest.IsolatedAsyncioTestCase):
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

    async def test_tool_failure_returns_partial_with_actions(self) -> None:
        with patch.object(self.tickets, "create_ticket", side_effect=RuntimeError("db locked")):
            result = await self.orchestrator.run("app-service-api 503, please remediate", auto_remediate=True)
        self.assertEqual(result.status, "partial")
        self.assertEqual(len(result.actions_taken), 1)
        self.assertEqual(result.actions_taken[0]["action"], "scale_out")
        self.assertIn("mcp:create_support_ticket:failed", [s.action for s in result.trace])
        self.assertIn("Tool Failed: create_support_ticket", result.answer)

    async def test_unexecuted_remediation_is_not_recorded(self) -> None:
        real_invoke = self.bridge.invoke

        async def fake_invoke(tool: str, args: dict) -> dict:
            if tool == "run_remediation_playbook":
                return {"is_error": False, "output": {"executed": False, "error": "denied"}}
            return await real_invoke(tool, args)

        with patch.object(self.bridge, "invoke", side_effect=fake_invoke):
            result = await self.orchestrator.run("app-service-api 503, please remediate", auto_remediate=True)
        self.assertEqual(result.status, "partial")
        self.assertEqual(result.actions_taken, [])
        self.assertEqual(self.tickets.list_tickets(), [])

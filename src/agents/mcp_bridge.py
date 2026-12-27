"""Async MCP client bridge for tool discovery, invocation, and telemetry."""

from __future__ import annotations

import json
import time
from typing import Any

from mcp.server.mcpserver import MCPServer

from src.observability.telemetry import get_logger, metrics

logger = get_logger("ensis.mcp_bridge")


class MCPToolBridge:
    """Discovers and invokes tools on an MCPServer with latency and error telemetry."""

    def __init__(self, server: MCPServer) -> None:
        self.server = server

    async def list_tools(self) -> list[dict[str, Any]]:
        tools = await self.server.list_tools()
        return [
            {
                "name": t.name,
                "description": t.description or "",
                "input_schema": t.input_schema,
            }
            for t in tools
        ]

    async def invoke(self, tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        started = time.perf_counter()
        try:
            result = await self.server.call_tool(tool_name, arguments)
            elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
            is_error = bool(getattr(result, "is_error", False))
            metrics.record_tool_call(tool_name, success=not is_error)

            raw_text = ""
            if getattr(result, "content", None):
                raw_text = getattr(result.content[0], "text", "") or ""

            try:
                parsed: Any = json.loads(raw_text) if raw_text else {}
            except json.JSONDecodeError:
                parsed = {"raw": raw_text}

            logger.info(
                "MCP tool invoked",
                extra={
                    "structured": {
                        "tool": tool_name,
                        "latency_ms": elapsed_ms,
                        "is_error": is_error,
                    }
                },
            )
            return {
                "tool": tool_name,
                "latency_ms": elapsed_ms,
                "is_error": is_error,
                "output": parsed,
            }
        except Exception as exc:
            metrics.record_tool_call(tool_name, success=False)
            logger.error(
                "MCP tool failed",
                extra={"structured": {"tool": tool_name, "error": str(exc)}},
            )
            raise

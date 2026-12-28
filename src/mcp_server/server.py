"""Model Context Protocol (MCP) Server built on the official Python MCP SDK (v2).

Exposes enterprise tools and resources for autonomous agents and external MCP hosts:
- search_knowledge_base: Hybrid BM25 + dense vector RAG search with citations
- check_service_health: Azure PaaS service telemetry inspection
- run_remediation_playbook: Guarded allow-listed SRE remediation actions
- create_support_ticket: Persistent incident/support ticket creation
- list_tickets: Query operational tickets by status

Can be embedded in-process by the Multi-Agent Orchestrator or run standalone via stdio:
    python -m src.mcp_server.server
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from mcp.server.mcpserver import MCPServer

from src.config import get_settings
from src.rag.engine import HybridRAGEngine
from src.security.guardrails import ALLOWED_REMEDIATION_ACTIONS, validate_remediation_action
from src.storage.documents import DocumentStore, load_knowledge_base
from src.storage.tickets import TicketStore

# Simulated live Azure PaaS service telemetry state (mutated by remediation playbooks)
DEFAULT_SERVICE_TELEMETRY: dict[str, dict[str, Any]] = {
    "app-service-api": {
        "service": "app-service-api",
        "azure_resource": "Azure App Service (Linux P1v3, westus2)",
        "status": "degraded",
        "cpu_percent": 91.4,
        "memory_percent": 74.2,
        "p95_latency_ms": 640.0,
        "instances": 2,
        "error_rate_percent": 1.8,
    },
    "azure-openai": {
        "service": "azure-openai",
        "azure_resource": "Azure OpenAI (gpt-4o-mini, eastus2)",
        "status": "throttled",
        "tpm_utilization_percent": 96.5,
        "http_429_rate_percent": 7.4,
        "p95_latency_ms": 1120.0,
        "circuit_breaker": "closed",
    },
    "azure-functions-indexer": {
        "service": "azure-functions-indexer",
        "azure_resource": "Azure Functions (Flex Consumption, westus2)",
        "status": "healthy",
        "queue_depth": 4,
        "active_workers": 2,
        "p95_latency_ms": 145.0,
    },
}


SERVICE_PLAYBOOKS: dict[str, frozenset[str]] = {
    "app-service-api": frozenset({"scale_out", "flush_cache", "restart_instance"}),
    "azure-openai": frozenset({"enable_circuit_breaker"}),
    "azure-functions-indexer": frozenset({"restart_instance", "rotate_webhook_secret"}),
}


def new_service_state() -> dict[str, dict[str, Any]]:
    return {k: dict(v) for k, v in DEFAULT_SERVICE_TELEMETRY.items()}


def reset_service_state(state: dict[str, dict[str, Any]]) -> None:
    state.clear()
    state.update(new_service_state())


def build_mcp_server(
    rag_engine: HybridRAGEngine,
    ticket_store: TicketStore,
    service_state: dict[str, dict[str, Any]] | None = None,
) -> MCPServer:
    """Create and wire an MCPServer instance with domain tools and resources."""
    telemetry_state: dict[str, dict[str, Any]] = (
        service_state
        if service_state is not None
        else new_service_state()
    )

    server = MCPServer(
        name="ensis-enterprise-mcp",
        instructions=(
            "Enterprise MCP server providing hybrid RAG knowledge retrieval, "
            "Azure PaaS telemetry checks, guarded SRE remediation playbooks, and ticketing."
        ),
    )

    @server.tool()
    def search_knowledge_base(query: str, top_k: int = 3) -> dict[str, Any]:
        """Search the enterprise RAG knowledge base and return ranked chunks with citations."""
        clamped_k = max(1, min(top_k, 10))
        hits = rag_engine.search(query=query, top_k=clamped_k)
        return {
            "query": query,
            "count": len(hits),
            "hits": [h.to_dict() for h in hits],
        }

    @server.tool()
    def check_service_health(service_name: str) -> dict[str, Any]:
        """Inspect live Azure PaaS service health telemetry (app-service-api, azure-openai, azure-functions-indexer)."""
        key = service_name.strip().lower()
        if key not in telemetry_state:
            return {
                "found": False,
                "service": service_name,
                "available_services": sorted(telemetry_state.keys()),
            }
        snapshot = dict(telemetry_state[key])
        snapshot["found"] = True
        snapshot["checked_at"] = datetime.now(timezone.utc).isoformat()
        return snapshot

    @server.tool()
    def run_remediation_playbook(service_name: str, action: str) -> dict[str, Any]:
        """Execute an allow-listed SRE remediation action on an Azure PaaS service."""
        key = service_name.strip().lower()
        action_norm = action.strip().lower()

        if not validate_remediation_action(action_norm):
            return {
                "executed": False,
                "error": f"Action '{action}' is not allow-listed by security policy.",
                "allowed_actions": sorted(ALLOWED_REMEDIATION_ACTIONS),
            }
        if key not in telemetry_state:
            return {
                "executed": False,
                "error": f"Unknown service '{service_name}'.",
                "available_services": sorted(telemetry_state.keys()),
            }

        applicable = SERVICE_PLAYBOOKS.get(key, frozenset())
        if action_norm not in applicable:
            return {
                "executed": False,
                "error": f"Action '{action_norm}' does not apply to service '{key}'.",
                "allowed_actions": sorted(applicable),
            }

        svc = telemetry_state[key]
        executed_at = datetime.now(timezone.utc).isoformat()
        if action_norm == "scale_out":
            svc["instances"] = svc.get("instances", 2) + 2
            svc["cpu_percent"] = round(svc.get("cpu_percent", 80.0) * 0.55, 1)
            svc["p95_latency_ms"] = round(svc.get("p95_latency_ms", 500.0) * 0.35, 1)
            svc["status"] = "healthy"
        elif action_norm == "flush_cache":
            svc["memory_percent"] = round(svc.get("memory_percent", 70.0) * 0.6, 1)
        elif action_norm == "enable_circuit_breaker":
            svc["circuit_breaker"] = "open"
            svc["http_429_rate_percent"] = 0.5
            svc["status"] = "mitigated"
        elif action_norm == "restart_instance":
            if "queue_depth" in svc:
                svc["queue_depth"] = 0
            svc["status"] = "healthy"
        elif action_norm == "rotate_webhook_secret":
            svc["webhook_secret_rotated_at"] = executed_at

        return {
            "executed": True,
            "service": key,
            "action": action_norm,
            "executed_at": executed_at,
            "post_state": dict(svc),
        }

    @server.tool()
    def create_support_ticket(
        title: str,
        severity: str,
        summary: str,
        owner: str = "ai-platform-sre",
    ) -> dict[str, Any]:
        """Create a persistent operational support/incident ticket in the platform database."""
        return ticket_store.create_ticket(
            title=title,
            severity=severity,
            summary=summary,
            owner=owner,
        )

    @server.tool()
    def list_tickets(status: str = "", limit: int = 50) -> dict[str, Any]:
        """List operational tickets, optionally filtered by status (e.g. 'open')."""
        tickets = ticket_store.list_tickets(status=status or None, limit=limit)
        return {"count": len(tickets), "tickets": tickets}

    @server.resource("ensis://telemetry/services")
    def services_telemetry_resource() -> str:
        """Return a JSON snapshot of all monitored Azure PaaS services."""
        return json.dumps(telemetry_state, indent=2)

    return server


def main() -> None:
    """Run the MCP server over stdio for external MCP hosts (Claude Desktop, Cursor, VS Code)."""
    settings = get_settings()
    rag = load_knowledge_base(settings.data_dir / "kb", DocumentStore(settings.db_path))
    tickets = TicketStore(settings.db_path)
    mcp_server = build_mcp_server(rag_engine=rag, ticket_store=tickets)
    mcp_server.run(transport="stdio")


if __name__ == "__main__":
    main()

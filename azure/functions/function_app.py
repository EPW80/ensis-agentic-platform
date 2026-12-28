"""Azure Functions (Python v2 model) serverless triggers for Ensis Agentic Platform.

Provides:
1. HTTP trigger (`POST /api/webhook/incident`): receives Azure Monitor alert webhooks
   and dispatches them to the Multi-Agent Orchestrator for autonomous triage & remediation.
2. Timer trigger (`nightly_rag_audit`): runs nightly to verify RAG index readiness and
   surface open P1/P2 incident tickets.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any

import httpx

try:
    import azure.functions as func
except ImportError:  # Allows local syntax/unit verification without azure-functions installed
    func = None  # type: ignore[assignment]

# From the repo root, the local azure/functions directory can shadow the real package.
if func is not None and not hasattr(func, "FunctionApp"):
    func = None  # type: ignore[assignment]

AGENT_API_BASE_URL = os.getenv("AGENT_API_BASE_URL", "http://localhost:8000").rstrip("/")
API_KEY = os.getenv("API_KEY", "")
MAX_QUERY_LENGTH = 4000


def _headers() -> dict[str, str]:
    return {"X-API-Key": API_KEY} if API_KEY else {}


def _text(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"'{field}' must be a non-empty string")
    return value.strip()


RESOURCE_MARKERS = (("-api-", "app-service-api"), ("-oai-", "azure-openai"), ("-func-", "azure-functions-indexer"))


def _map_resource(name: str) -> str:
    lowered = name.lower()
    for marker, service in RESOURCE_MARKERS:
        if marker in lowered:
            return service
    return name


def parse_incident(body: Any) -> tuple[str, str] | None:
    """Return (service, alert), or None when an Azure Monitor alert is already resolved."""
    if not isinstance(body, dict):
        raise ValueError("Payload must be a JSON object")

    data = body.get("data")
    essentials = data.get("essentials") if isinstance(data, dict) else None
    if isinstance(essentials, dict):
        if str(essentials.get("monitorCondition", "")).lower() == "resolved":
            return None
        targets = essentials.get("configurationItems") or essentials.get("alertTargetIDs") or []
        if not isinstance(targets, list) or not targets:
            raise ValueError("Azure Monitor alert has no target resource")
        service = _map_resource(_text(targets[0], "configurationItems").rstrip("/").split("/")[-1])
        rule = _text(essentials.get("alertRule"), "alertRule")
        description = essentials.get("description")
        alert = f"{rule}: {description.strip()}" if isinstance(description, str) and description.strip() else rule
        return service, alert

    return _text(body.get("service"), "service"), _text(body.get("alert"), "alert")


async def dispatch_incident(body: Any, client: httpx.AsyncClient) -> tuple[int, str]:
    try:
        incident = parse_incident(body)
    except ValueError as exc:
        return 400, json.dumps({"detail": str(exc)})
    if incident is None:
        return 202, json.dumps({"status": "ignored", "reason": "alert resolved"})

    service, alert = incident
    query = f"Incident alert on {service}: {alert}"[:MAX_QUERY_LENGTH]
    try:
        resp = await client.post(
            f"{AGENT_API_BASE_URL}/api/v1/agent/run",
            json={"query": query, "auto_remediate": True},
            headers=_headers(),
        )
    except httpx.RequestError as exc:
        logging.error("Agent API unreachable: %s", exc)
        return 502, json.dumps({"detail": "Agent API is unreachable"})
    return resp.status_code, resp.text


async def run_audit(client: httpx.AsyncClient) -> dict[str, Any]:
    ready_resp = await client.get(f"{AGENT_API_BASE_URL}/ready")
    if ready_resp.status_code != 503:
        ready_resp.raise_for_status()
    ready = ready_resp.json()

    tickets_resp = await client.get(f"{AGENT_API_BASE_URL}/api/v1/tickets?status=open", headers=_headers())
    tickets_resp.raise_for_status()
    tickets = tickets_resp.json().get("tickets", [])

    summary = {
        "ready": ready,
        "open_ticket_count": len(tickets),
        "high_severity_tickets": [t["ticket_id"] for t in tickets if t.get("severity") in {"P1", "P2"}],
    }
    log = logging.info if ready.get("ready") else logging.warning
    log("Nightly audit complete: %s", json.dumps(summary))
    return summary


if func is not None:
    app = func.FunctionApp(http_auth_level=func.AuthLevel.FUNCTION)

    @app.route(route="webhook/incident", methods=["POST"])
    async def incident_webhook(req: func.HttpRequest) -> func.HttpResponse:
        """Forward Azure Monitor alert payloads to the Multi-Agent Orchestrator."""
        try:
            body = req.get_json()
        except ValueError:
            return func.HttpResponse(
                json.dumps({"detail": "Invalid JSON payload"}), status_code=400, mimetype="application/json"
            )

        async with httpx.AsyncClient(timeout=60.0) as client:
            status, payload = await dispatch_incident(body, client)

        return func.HttpResponse(body=payload, status_code=status, mimetype="application/json")

    @app.timer_trigger(schedule="0 0 6 * * *", arg_name="timer", run_on_startup=False)
    async def nightly_rag_audit(timer: func.TimerRequest) -> None:
        """Daily 06:00 UTC check of RAG index readiness and open operational tickets."""
        async with httpx.AsyncClient(timeout=15.0) as client:
            await run_audit(client)

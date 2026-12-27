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

import httpx

try:
    import azure.functions as func
except ImportError:  # Allows local syntax/unit verification without azure-functions installed
    func = None  # type: ignore[assignment]

AGENT_API_BASE_URL = os.getenv("AGENT_API_BASE_URL", "http://localhost:8000")
API_KEY = os.getenv("API_KEY", "")

if func is not None:
    app = func.FunctionApp(http_auth_level=func.AuthLevel.FUNCTION)

    @app.route(route="webhook/incident", methods=["POST"])
    async def incident_webhook(req: func.HttpRequest) -> func.HttpResponse:
        """Forward Azure Monitor alert payloads to the Multi-Agent Orchestrator."""
        try:
            body = req.get_json()
        except ValueError:
            return func.HttpResponse("Invalid JSON payload", status_code=400)

        service = body.get("service", "app-service-api")
        alert = body.get("alert", "High latency detected on service")
        headers = {"X-API-Key": API_KEY} if API_KEY else {}

        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{AGENT_API_BASE_URL}/api/v1/agent/run",
                json={"query": f"Incident alert on {service}: {alert}", "auto_remediate": True},
                headers=headers,
            )

        return func.HttpResponse(
            body=resp.text,
            status_code=resp.status_code,
            mimetype="application/json",
        )

    @app.timer_trigger(schedule="0 0 6 * * *", arg_name="timer", run_on_startup=False)
    async def nightly_rag_audit(timer: func.TimerRequest) -> None:
        """Daily 06:00 UTC check of RAG index readiness and open operational tickets."""
        headers = {"X-API-Key": API_KEY} if API_KEY else {}
        async with httpx.AsyncClient(timeout=15.0) as client:
            ready = (await client.get(f"{AGENT_API_BASE_URL}/ready")).json()
            tickets = (
                await client.get(f"{AGENT_API_BASE_URL}/api/v1/tickets?status=open", headers=headers)
            ).json()
        logging.info(
            "Nightly audit complete: %s",
            json.dumps({"ready": ready, "open_ticket_count": tickets.get("count", 0)}),
        )

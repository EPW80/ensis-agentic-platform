"""Multi-Agent Orchestration Engine.

Coordinates four specialized agents over a shared MCP tool plane:
1. TriageAgent: Applies security guardrails, classifies intent, and plans handoffs.
2. ResearchAgent: Queries enterprise RAG via MCP and extracts grounded evidence with citations.
3. OperationsAgent: Inspects Azure PaaS health, executes guarded remediations, and opens tickets via MCP.
4. ReviewerAgent: Verifies citation grounding, policy compliance, and synthesizes final response.
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from src.agents.mcp_bridge import MCPToolBridge
from src.llm.provider import LLMProvider
from src.observability.telemetry import get_logger, metrics
from src.security.guardrails import evaluate_input

logger = get_logger("ensis.orchestrator")

SERVICE_ALIASES: dict[str, re.Pattern[str]] = {
    "app-service-api": re.compile(r"\bapp[\s_-]?services?(?:[\s_-]api)?\b"),
    "azure-openai": re.compile(r"\b(?:azure[\s_-]?)?open[\s_-]?ai\b"),
    "azure-functions-indexer": re.compile(
        r"\b(?:azure[\s_-]?functions?(?:[\s_-]indexer)?|function[\s_-]app|functions?[\s_-]indexer|indexer)\b"
    ),
}

SERVICE_SYMPTOMS: dict[str, re.Pattern[str]] = {
    "azure-openai": re.compile(r"\b(?:429|throttl\w*|tpm)\b"),
    "azure-functions-indexer": re.compile(r"\bqueue\s+(?:backlog|depth|buildup)\b"),
    "app-service-api": re.compile(r"\b(?:503|high\s+latency|cpu\s+(?:spike|usage|is\s+high))\b"),
}

OPS_PATTERN = re.compile(
    r"\b(remediate|fix|scale\s+out|restart|check\s+health|incident|outage|"
    r"degraded|throttl\w*|ticket|503|429|high\s+latency|cpu\s+spike|"
    r"queue\s+(?:backlog|depth|buildup))\b"
)
CITATION_PATTERN = re.compile(r"\[[A-Za-z0-9._-]+#\d+\]")
KNOWLEDGE_PATTERN = re.compile(r"\b(?:polic(?:y|ies)|architecture|slas?|runbooks?)\b")
INFORMATIONAL_PATTERN = re.compile(
    r"^\s*(?:please\s+)?(?:what\s+(?:is|are|was|were|does|do|should|would)|what's|"
    r"how\s+(?:do|does|can|should|would|to)|why\s+(?:do|does|would)|when\s+should|"
    r"explain|describe|define|tell\s+me\s+about)\b"
    r"|\bwhat\s+does\b.*\bmean\b"
)
ACTION_COMMAND_PATTERN = re.compile(
    r"(?:^|[.;,!?]\s*|\b(?:please|and|then|now)\s+)(?:remediate|fix|scale\s+out|restart|check\s+health)\b"
)


@dataclass
class AgentStep:
    agent: str
    action: str
    latency_ms: float
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent": self.agent,
            "action": self.action,
            "latency_ms": round(self.latency_ms, 2),
            "details": self.details,
        }


@dataclass
class OrchestrationResult:
    run_id: str
    status: str
    intent: str
    answer: str
    citations: list[str]
    actions_taken: list[dict[str, Any]]
    trace: list[AgentStep]
    provider: str
    model: str
    total_latency_ms: float
    guardrail_warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "status": self.status,
            "intent": self.intent,
            "answer": self.answer,
            "citations": self.citations,
            "actions_taken": self.actions_taken,
            "trace": [s.to_dict() for s in self.trace],
            "provider": self.provider,
            "model": self.model,
            "total_latency_ms": round(self.total_latency_ms, 2),
            "guardrail_warnings": self.guardrail_warnings,
        }


class MultiAgentOrchestrator:
    """Coordinates Triage -> Research -> Operations -> Reviewer agents."""

    def __init__(self, mcp_bridge: MCPToolBridge, llm: LLMProvider) -> None:
        self.mcp = mcp_bridge
        self.llm = llm
        self._service_locks: dict[str, asyncio.Lock] = {}

    @staticmethod
    def _find_service(q: str) -> str | None:
        named = [name for name, pat in SERVICE_ALIASES.items() if pat.search(q)]
        if named:
            return named[0] if len(named) == 1 else None
        symptoms = [name for name, pat in SERVICE_SYMPTOMS.items() if pat.search(q)]
        return symptoms[0] if len(symptoms) == 1 else None

    def _classify_intent(self, query: str) -> tuple[str, str | None]:
        q = query.lower()
        service = self._find_service(q)
        is_ops = bool(OPS_PATTERN.search(q))
        if is_ops and INFORMATIONAL_PATTERN.search(q) and not ACTION_COMMAND_PATTERN.search(q):
            is_ops = False
        if is_ops and KNOWLEDGE_PATTERN.search(q):
            return "hybrid_ops_and_knowledge", service
        if is_ops:
            return "sre_operations", service
        return "knowledge_rag", service

    async def run(self, user_query: str, auto_remediate: bool = False) -> OrchestrationResult:
        run_id = f"run-{uuid.uuid4().hex[:10]}"
        started_all = time.perf_counter()
        trace: list[AgentStep] = []
        actions_taken: list[dict[str, Any]] = []
        citations: list[str] = []
        warnings: list[str] = []

        # --- Stage 1: Triage & Security Guardrails ---
        t0 = time.perf_counter()
        guard = evaluate_input(user_query)
        if guard.redacted_pii_types:
            metrics.record_pii_redaction(len(guard.redacted_pii_types))
            warnings.append(f"Redacted PII types: {', '.join(guard.redacted_pii_types)}")

        if not guard.allowed:
            metrics.record_guardrail_block()
            trace.append(
                AgentStep(
                    agent="TriageAgent",
                    action="guardrail_block",
                    latency_ms=(time.perf_counter() - t0) * 1000,
                    details={"blocked_reasons": guard.blocked_reasons},
                )
            )
            return OrchestrationResult(
                run_id=run_id,
                status="blocked",
                intent="blocked_by_guardrail",
                answer=(
                    "Request blocked by enterprise AI security guardrails "
                    f"({', '.join(guard.blocked_reasons)})."
                ),
                citations=[],
                actions_taken=[],
                trace=trace,
                provider=self.llm.provider_name,
                model="guardrail-policy-engine",
                total_latency_ms=(time.perf_counter() - started_all) * 1000,
                guardrail_warnings=guard.blocked_reasons,
            )

        sanitized_query = guard.sanitized_text
        intent, target_service = self._classify_intent(sanitized_query)
        trace.append(
            AgentStep(
                agent="TriageAgent",
                action="classify_and_plan",
                latency_ms=(time.perf_counter() - t0) * 1000,
                details={
                    "intent": intent,
                    "target_service": target_service,
                    "pii_redacted": guard.redacted_pii_types,
                },
            )
        )

        failures: list[str] = []

        async def call_tool(agent: str, tool: str, args: dict[str, Any]) -> tuple[dict[str, Any] | None, float]:
            t = time.perf_counter()
            try:
                call = await self.mcp.invoke(tool, args)
                output = call.get("output")
                if call.get("is_error") or not isinstance(output, dict):
                    detail = output.get("raw", "tool error") if isinstance(output, dict) else "invalid output"
                    raise RuntimeError(detail)
                return output, (time.perf_counter() - t) * 1000
            except Exception as exc:
                elapsed = (time.perf_counter() - t) * 1000
                record_failure(agent, tool, str(exc), elapsed)
                return None, elapsed

        def record_failure(agent: str, tool: str, error: str, elapsed: float) -> None:
            failures.append(f"{tool}: {error}")
            trace.append(
                AgentStep(
                    agent=agent,
                    action=f"mcp:{tool}:failed",
                    latency_ms=elapsed,
                    details={"error": error},
                )
            )

        # --- Stage 2: Research Agent (MCP -> Hybrid RAG) ---
        rag_out, rag_ms = await call_tool(
            "ResearchAgent", "search_knowledge_base", {"query": sanitized_query, "top_k": 3}
        )
        hits = rag_out.get("hits", []) if rag_out else []
        citations = [h["citation"] for h in hits]
        if rag_out is not None:
            trace.append(
                AgentStep(
                    agent="ResearchAgent",
                    action="mcp:search_knowledge_base",
                    latency_ms=rag_ms,
                    details={"hit_count": len(hits), "citations": citations},
                )
            )

        # --- Stage 3: Operations / SRE Agent (Conditional MCP tools) ---
        health_snapshot: dict[str, Any] | None = None
        if intent in {"sre_operations", "hybrid_ops_and_knowledge"} and target_service:
            lock = self._service_locks.setdefault(target_service, asyncio.Lock())
            async with lock:
                health_out, health_ms = await call_tool(
                    "OperationsAgent", "check_service_health", {"service_name": target_service}
                )
                if health_out is not None and not health_out.get("found", True):
                    record_failure(
                        "OperationsAgent", "check_service_health", f"Unknown service '{target_service}'", health_ms
                    )
                elif health_out is not None:
                    health_snapshot = health_out
                    trace.append(
                        AgentStep(
                            agent="OperationsAgent",
                            action="mcp:check_service_health",
                            latency_ms=health_ms,
                            details={"service": target_service, "status": health_out.get("status")},
                        )
                    )

                status = health_snapshot.get("status") if health_snapshot else None
                if auto_remediate and status in {"degraded", "throttled"}:
                    remediation_action = (
                        "scale_out"
                        if target_service == "app-service-api"
                        else "enable_circuit_breaker"
                        if target_service == "azure-openai"
                        else "restart_instance"
                    )
                    rem_out, rem_ms = await call_tool(
                        "OperationsAgent",
                        "run_remediation_playbook",
                        {"service_name": target_service, "action": remediation_action},
                    )
                    if rem_out is not None and not rem_out.get("executed"):
                        record_failure(
                            "OperationsAgent",
                            "run_remediation_playbook",
                            rem_out.get("error", "remediation was not executed"),
                            rem_ms,
                        )
                    elif rem_out is not None:
                        actions_taken.append(rem_out)
                        trace.append(
                            AgentStep(
                                agent="OperationsAgent",
                                action="mcp:run_remediation_playbook",
                                latency_ms=rem_ms,
                                details={
                                    "service": target_service,
                                    "remediation": remediation_action,
                                    "executed": True,
                                },
                            )
                        )

                        severity = "P1" if target_service == "azure-openai" else "P2"
                        ticket_out, ticket_ms = await call_tool(
                            "OperationsAgent",
                            "create_support_ticket",
                            {
                                "title": f"Auto-remediated {status} state on {target_service}",
                                "severity": severity,
                                "summary": (
                                    f"Triggered by query: {sanitized_query}. "
                                    f"Executed '{remediation_action}' per runbook."
                                ),
                                "owner": "ai-platform-sre",
                            },
                        )
                        if ticket_out is not None and not ticket_out.get("ticket_id"):
                            record_failure(
                                "OperationsAgent", "create_support_ticket", "no ticket_id returned", ticket_ms
                            )
                        elif ticket_out is not None:
                            actions_taken.append({"ticket": ticket_out})
                            trace.append(
                                AgentStep(
                                    agent="OperationsAgent",
                                    action="mcp:create_support_ticket",
                                    latency_ms=ticket_ms,
                                    details={"ticket_id": ticket_out["ticket_id"]},
                                )
                            )

        # --- Stage 4: Reviewer / Critic Agent (Grounded Synthesis) ---
        t5 = time.perf_counter()
        evidence_blocks = [
            f"- {h['citation']} ({h['title']}): {h['content'].replace(chr(10), ' ')}"
            for h in hits
        ]
        ops_summary = []
        service_clarification = ""
        if intent in {"sre_operations", "hybrid_ops_and_knowledge"} and not target_service:
            service_clarification = (
                "No unambiguous service was identified, so no remediation ran. Which service do you mean: "
                + ", ".join(SERVICE_ALIASES) + "?"
            )
            ops_summary.append(service_clarification)
        if health_snapshot:
            ops_summary.append(
                f"Service Telemetry ({health_snapshot.get('service')}): "
                f"initial_status={health_snapshot.get('status')}, "
                f"p95_latency_ms={health_snapshot.get('p95_latency_ms')}"
            )
        for act in actions_taken:
            if "action" in act:
                ops_summary.append(
                    f"Remediation Executed: {act['action']} on {act['service']} "
                    f"(new_status={act.get('post_state', {}).get('status')})"
                )
            elif "ticket" in act:
                tkt = act["ticket"]
                ops_summary.append(
                    f"Ticket Created: {tkt['ticket_id']} [{tkt.get('severity')}] - {tkt.get('title')}"
                )
        for failure in failures:
            ops_summary.append(f"Tool Failed: {failure}")

        synthesis_prompt = "\n".join(
            [
                f"User Question: {sanitized_query}",
                f"Classified Intent: {intent}",
                "Grounded Knowledge Base Evidence:",
                *(evidence_blocks or ["- No matching knowledge base chunks."]),
                *(["Operational Actions & Telemetry:", *ops_summary] if ops_summary else []),
            ]
        )

        llm_resp = await self.llm.complete(
            system_prompt=(
                "You are the Reviewer Agent for Ensis Enterprise AI Platform. "
                "Synthesize a concise, accurate, grounded response using ONLY the provided "
                "RAG citations and MCP tool outputs. Always cite document chunk IDs like [doc#0]."
            ),
            user_prompt=synthesis_prompt,
        )
        if llm_resp.fallback_reason:
            warnings.append(llm_resp.fallback_reason)
        answer = llm_resp.content
        known = set(citations)
        ungrounded = sorted(set(CITATION_PATTERN.findall(answer)) - known)
        if ungrounded:
            warnings.append(f"Answer cites chunks that were not retrieved: {', '.join(ungrounded)}")
        if service_clarification and service_clarification not in answer:
            answer = "\n".join([answer, service_clarification])
        missing_failures = [f"Tool Failed: {f}" for f in failures if f not in answer]
        if missing_failures:
            answer = "\n".join([answer, *missing_failures])
        trace.append(
            AgentStep(
                agent="ReviewerAgent",
                action="verify_and_synthesize",
                latency_ms=(time.perf_counter() - t5) * 1000,
                details={
                    "provider": llm_resp.provider,
                    "model": llm_resp.model,
                    "grounded_citations": len(citations),
                    "ungrounded_citations": ungrounded,
                    "tokens": {
                        "prompt": llm_resp.prompt_tokens,
                        "completion": llm_resp.completion_tokens,
                    },
                },
            )
        )

        total_ms = (time.perf_counter() - started_all) * 1000
        logger.info(
            "Multi-agent orchestration completed",
            extra={
                "structured": {
                    "run_id": run_id,
                    "intent": intent,
                    "total_latency_ms": round(total_ms, 2),
                    "steps": len(trace),
                }
            },
        )
        return OrchestrationResult(
            run_id=run_id,
            status="partial" if failures else "completed",
            intent=intent,
            answer=answer,
            citations=citations,
            actions_taken=actions_taken,
            trace=trace,
            provider=llm_resp.provider,
            model=llm_resp.model,
            total_latency_ms=total_ms,
            guardrail_warnings=warnings,
        )

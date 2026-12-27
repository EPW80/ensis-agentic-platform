# AI Security, Governance & SLA Policy

## Prompt Security & Guardrails
- Every user prompt entering the Multi-Agent Orchestrator must pass input guardrails before reaching an LLM or MCP tool.
- Prompt injection attempts (instruction override, system prompt exfiltration, destructive shell commands) are immediately blocked and logged to Application Insights.
- Personally Identifiable Information (PII) including SSNs, payment card numbers, and email addresses is automatically redacted before LLM inference and ticket creation.

## MCP Tool Authorization
- Autonomous agents may only invoke allow-listed remediation actions: `restart_instance`, `scale_out`, `flush_cache`, `rotate_webhook_secret`, and `enable_circuit_breaker`.
- Destructive infrastructure changes (e.g., deleting resource groups or dropping databases) require human-in-the-loop approval and are never exposed as autonomous MCP tools.

## Service Level Agreements (SLAs)
- **P1 (Critical Outage)**: 15-minute response SLA, 99.95% availability target.
- **P2 (Degraded Performance)**: 1-hour response SLA.
- **P3 (Minor / Operational)**: 1-business-day response SLA.
- All RAG-generated answers must include verifiable document chunk citations (`[doc_id#chunk]`) and pass the Reviewer Agent grounding check.

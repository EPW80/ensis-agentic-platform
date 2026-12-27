# Architecture & Design Decisions

## 1. System Overview

**Ensis Agentic Platform** is a reference architecture for enterprise AI engineering that separates:
1. **Transport & API Layer** (`src/api/app.py`, `azure/functions/function_app.py`, `dotnet-client/`): RESTful FastAPI microservice + serverless Azure Functions triggers + typed .NET 8 client SDK.
2. **Multi-Agent Orchestration Layer** (`src/agents/orchestrator.py`): Deterministic 4-stage pipeline (`TriageAgent -> ResearchAgent -> OperationsAgent -> ReviewerAgent`) with full step-level tracing.
3. **MCP Tool Plane** (`src/mcp_server/server.py`, `src/agents/mcp_bridge.py`): Single Model Context Protocol server (`MCPServer` from official MCP SDK v2) usable both in-process by the orchestrator and externally over `stdio` by IDE/desktop MCP hosts.
4. **Retrieval & Persistence Layer** (`src/rag/engine.py`, `src/storage/tickets.py`): Hybrid BM25 + dense vector RAG fused via Reciprocal Rank Fusion (RRF), plus SQLite ticket storage (swappable for Azure SQL / Cosmos DB).

## 2. Multi-Agent State Flow

```
User / Alert Webhook
       │
       ▼
┌──────────────────────┐    Blocked    ┌─────────────────────────┐
│     TriageAgent      ├──────────────►│ Return guardrail block  │
│ - Injection check    │               │ + increment sec metrics │
│ - PII redaction      │               └─────────────────────────┘
│ - Regex intent route │
└──────────┬───────────┘
           │ Allowed
           ▼
┌──────────────────────┐
│    ResearchAgent     │─── MCP: search_knowledge_base ───► HybridRAGEngine
│ - Grounded citations │
└──────────┬───────────┘
           │
           ├── intent == knowledge_rag ───────────────────┐
           │                                              │
           ▼ intent in {sre_operations, hybrid}           │
┌──────────────────────┐                                  │
│   OperationsAgent    │─── MCP: check_service_health     │
│ - Allow-listed ops   │─── MCP: run_remediation_playbook │
│ - Ticket creation    │─── MCP: create_support_ticket    │
└──────────┬───────────┘                                  │
           │                                              │
           ▼                                              ▼
┌───────────────────────────────────────────────────────────┐
│                      ReviewerAgent                        │
│ - Synthesizes grounded answer via Azure OpenAI (or local) │
│ - Attaches [doc_id#chunk] citations + full AgentTrace     │
└───────────────────────────────────────────────────────────┘
```

## 3. Key Engineering Tradeoffs

| Decision | Choice Made | Why |
|---|---|---|
| **MCP dual-mode hosting** | Factory `build_mcp_server()` shared by FastAPI & `stdio` CLI | Avoids duplicating tool schemas between internal agents and external MCP hosts (Cursor, Claude Desktop, VS Code). |
| **Intent routing safety** | Word-boundary regexes (`\bscale\s+out\b`) over bare substrings | Prevents informational queries (e.g., *"how does autoscaling work?"*) from accidentally triggering autonomous SRE remediations. |
| **Hybrid RAG fusion** | BM25 + dense cosine via Reciprocal Rank Fusion (`k=60`) | Preserves exact error codes (`HTTP 429`, `P1`, `503`) via BM25 while capturing semantic similarity via dense vectors. |
| **Zero-credential local mode** | `AsyncAzureOpenAI` + deterministic local fallback | Enables full CI, unit tests, and portfolio demos offline without exposing cloud API keys. |
| **Security defense-in-depth** | Input guardrails + PII redaction + remediation allow-list | Prompt-level defenses can be bypassed; enforcing an allow-list inside the MCP tool itself guarantees autonomous agents cannot execute destructive actions. |

## 4. Azure PaaS Production Topology (`azure/infra/main.bicep`)

- **Azure App Service (Linux P1v3)**: Runs `uvicorn src.api.app:app` with `/health` probe and System-Assigned Managed Identity.
- **Azure OpenAI (S0)**: Hosts `gpt-4o-mini` and `text-embedding-3-small` deployments.
- **Azure Functions (Python v2)**: Handles Azure Monitor alert webhooks (`POST /api/webhook/incident`) and nightly audit schedules (`0 0 6 * * *`).
- **Azure Key Vault + Application Insights**: Centralized secret management and structured JSON log/trace ingestion.

# Ensis Agentic Platform

Cloud-native **Multi-Agent Orchestration & Enterprise SRE Platform** built with **Model Context Protocol (MCP)**, **Hybrid RAG**, **Python (FastAPI)**, **.NET 8 (C#)**, and **Azure PaaS** (Azure OpenAI, Azure App Service, Azure Functions, Key Vault, Application Insights).

## Architecture

```
                         +-----------------------------+
                         |  .NET 8 C# Client SDK       |
                         |  Azure Functions Webhooks   |
                         +--------------+--------------+
                                        | REST (JSON + X-API-Key)
                                        v
+-----------------------------------------------------------------------+
|  FastAPI Microservice (Azure App Service / Docker)                    |
|  - /api/v1/agent/run   - /api/v1/rag/{ingest,query}                   |
|  - /api/v1/mcp/tools   - /api/v1/tickets[/{id}]   - /api/v1/metrics   |
|  - /health, /ready     - Structured JSON Logs + Latency Telemetry     |
+---------------------------------------+-------------------------------+
                                        |
                                        v
+-----------------------------------------------------------------------+
|  Multi-Agent Orchestrator (src/agents/orchestrator.py)                |
|  [TriageAgent + Guardrails] -> [ResearchAgent] -> [OperationsAgent]   |
|                              -> [ReviewerAgent (Azure OpenAI / Local)]|
+---------------------------------------+-------------------------------+
                                        | MCP Tool Invocation (MCP SDK v2)
                                        v
+-----------------------------------------------------------------------+
|  MCP Server (src/mcp_server/server.py — stdio & in-process)           |
|  Tools: search_knowledge_base | check_service_health                  |
|         run_remediation_playbook | create_support_ticket | list_tickets|
|  Resource: ensis://telemetry/services                                 |
+------------------+------------------------------------+---------------+
                   |                                    |
                   v                                    v
     +---------------------------+        +---------------------------+
     | Hybrid RAG Engine         |        | SQLite Ticket Store       |
     | BM25 + Dense Cosine + RRF |        | (Swappable w/ Azure SQL)  |
     +---------------------------+        +---------------------------+
```

## Concept Mapping

| Job Requirement | Implementation in This Project |
|---|---|
| **Model Context Protocol (MCP)** | `src/mcp_server/server.py` (official `mcp` v2 `MCPServer`, 5 tools + 1 resource, stdio-capable) & `src/agents/mcp_bridge.py` |
| **Multi-Agent Orchestration** | `src/agents/orchestrator.py` (Triage, Research, Operations/SRE, and Reviewer agents with full execution trace) |
| **RAG & Grounded Citations** | `src/rag/engine.py` (markdown chunking, hybrid BM25 + dense vector cosine similarity with RRF, `[doc#chunk]` citations) |
| **Azure OpenAI + Local Dev** | `src/llm/provider.py` (`AsyncAzureOpenAI` with exponential backoff on timeouts, 429s, and 5xx errors; automatic deterministic local fallback when credentials are unset or calls fail) |
| **Scalable REST Microservice** | `src/api/app.py` (FastAPI, Pydantic v2, API key auth, health/readiness probes, request ID & latency headers) |
| **Azure PaaS Deployment** | `azure/infra/main.bicep` (Azure OpenAI, App Service P1v3, Functions, Key Vault, App Insights) & `azure/functions/function_app.py` |
| **.NET (C#) Integration** | `dotnet-client/EnsisAgentClient/` (.NET 8 typed `HttpClient` SDK and console runner) |
| **Security & Observability** | `src/security/guardrails.py` (prompt-injection blocking, PII redaction, allow-listed remediations) & `src/observability/telemetry.py` |

## Quickstart

### 1. Run the Automated Test Suite & Live Demo
```bash
make test
make demo
```

### 2. Launch the Interactive Web Console & FastAPI Server
```bash
make run
# Web Console: http://localhost:8000/
# Swagger API: http://localhost:8000/docs
```

Remediation is opt-in: `auto_remediate` defaults to `false` on `/api/v1/agent/run`. The console's incident presets and the Azure Functions webhook turn it on explicitly. If `API_KEY` is set, enter it in the console's API Key field. When `APP_ENV=development`, `POST /api/v1/dev/reset-services` restores the simulated incidents. Documents added through `/api/v1/rag/ingest` are stored in the SQLite database at `DB_PATH`.

When a request names multiple services or has ambiguous symptoms, the agent asks which service to target instead of remediating one. Citation warnings identify references to chunks that were not retrieved. Local knowledge-base files normally use their filename stem as the document ID; when stems collide, later files receive distinct IDs.

### 3. Run the Standalone MCP Server (stdio)
```bash
make mcp
# See mcp_client_config.example.json for Claude Desktop / Cursor / VS Code setup
```

### 4. Architecture Deep-Dive
See [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) for the multi-agent state flow, hybrid RAG RRF design, security threat model, and Azure PaaS production topology.

### 5. Deploy to Azure PaaS
```bash
ENSIS_API_KEY="$(openssl rand -hex 24)"
az group create --name rg-ensis-agentic --location westus2
az deployment group create \
  --resource-group rg-ensis-agentic \
  --template-file azure/infra/main.bicep \
  --parameters prefix=ensisagent environment=prod apiKey="$ENSIS_API_KEY"
```

`apiKey` is required and must be at least 16 characters. Keep a copy of `ENSIS_API_KEY` for clients. It and the Azure OpenAI key are stored in Key Vault and passed to the apps as Key Vault references.

### 6. Run the .NET 8 Client SDK (requires .NET 8 SDK)
```bash
cd dotnet-client/EnsisAgentClient
AGENT_API_BASE_URL=http://localhost:8000 dotnet run
```

Set `API_KEY` if the server requires one. With no arguments, the runner executes a sample incident with remediation enabled. Pass a query as arguments to run it with remediation off.

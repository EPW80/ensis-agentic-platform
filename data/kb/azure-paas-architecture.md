# Azure PaaS Architecture & Deployment Guide

## Core Services
Ensisinfo Enterprise AI workloads run on Azure PaaS in `westus2` and `eastus2`:
- **Azure App Service (Linux, P1v3)**: Hosts the FastAPI Multi-Agent Orchestrator microservice with autoscaling (2-10 instances) triggered at 70% CPU or >250ms p95 latency.
- **Azure Functions (Flex Consumption, Python v2)**: Executes event-driven background tasks including scheduled RAG knowledge base re-indexing, webhook ingestion, and nightly SLA compliance audits.
- **Azure OpenAI Service**: Provides `gpt-4o-mini` for agentic reasoning and `text-embedding-3-small` for dense RAG retrieval. All calls route through Azure Private Link with Managed Identity authentication.
- **Azure Key Vault**: Stores API keys, connection strings, and webhook secrets; referenced via Key Vault references in App Service and Functions.
- **Azure Monitor & Application Insights**: Collects structured JSON logs, distributed traces, p50/p95 latencies, and MCP tool invocation telemetry.

## Reliability & Failover
- All LLM calls implement exponential backoff (3 retries, base 0.5s) on HTTP 429 and 5xx errors.
- Circuit breakers open after 5 consecutive upstream failures and half-open after 30 seconds.
- Health probes: `/health` (liveness) and `/ready` (readiness, verifying SQLite/DB and RAG index status).

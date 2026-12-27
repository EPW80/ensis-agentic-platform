# SRE Incident Runbooks

## High Latency or 503 on Azure App Service (`app-service-api`)
1. Check service health telemetry via `check_service_health("app-service-api")`.
2. If CPU > 85% or p95 latency > 500ms, execute `run_remediation_playbook("app-service-api", "scale_out")` to add two P1v3 worker instances.
3. If memory utilization exceeds 90% due to stale cache entries, run `run_remediation_playbook("app-service-api", "flush_cache")`.
4. Open a `P2` support ticket documenting the incident, root cause, and remediation applied.

## Azure OpenAI Throttling (`azure-openai`)
1. Verify token-per-minute (TPM) quota utilization via `check_service_health("azure-openai")`.
2. If HTTP 429 rate exceeds 5%, execute `run_remediation_playbook("azure-openai", "enable_circuit_breaker")` to shed non-critical traffic and fall back to cached RAG responses.
3. Create a `P1` ticket assigned to `ai-platform-sre` if throttling persists for more than 5 minutes.

## Azure Functions Backlog (`azure-functions-indexer`)
1. Inspect queue depth via `check_service_health("azure-functions-indexer")`.
2. If worker instances are stalled, execute `run_remediation_playbook("azure-functions-indexer", "restart_instance")`.
3. Create a `P3` ticket to review batch size configuration during the next sprint.

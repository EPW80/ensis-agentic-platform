"""FastAPI RESTful API for the Ensis Multi-Agent & MCP Platform."""

from __future__ import annotations

from pathlib import Path
import time
import uuid
from typing import Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from src.agents.mcp_bridge import MCPToolBridge
from src.agents.orchestrator import MultiAgentOrchestrator
from src.config import Settings, get_settings
from src.llm.provider import LLMProvider
from src.mcp_server.server import build_mcp_server, new_service_state, reset_service_state
from src.observability.telemetry import configure_logging, get_logger, metrics
from src.security.guardrails import evaluate_input
from src.storage.documents import DocumentStore, load_knowledge_base
from src.storage.tickets import DEFAULT_TICKET_LIMIT, MAX_TICKET_LIMIT, TicketStore

logger = get_logger("ensis.api")


class AgentRunRequest(BaseModel):
    query: str = Field(..., min_length=2, max_length=4000, description="User or SRE request")
    auto_remediate: bool = Field(
        default=False,
        description="Allow OperationsAgent to execute allow-listed remediation playbooks via MCP",
    )


class IngestDocumentRequest(BaseModel):
    doc_id: str = Field(..., min_length=1, max_length=120, pattern=r"^[A-Za-z0-9._-]+$")
    title: str = Field(..., min_length=1, max_length=250)
    content: str = Field(..., min_length=10, max_length=50_000)
    metadata: dict[str, Any] = Field(default_factory=dict)


class RAGQueryRequest(BaseModel):
    query: str = Field(..., min_length=2, max_length=1000)
    top_k: int = Field(default=3, ge=1, le=10)


TicketStatus = Literal["open", "in_progress", "resolved", "closed"]


class TicketUpdateRequest(BaseModel):
    status: TicketStatus


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    configure_logging(cfg.log_level)

    document_store = DocumentStore(cfg.db_path)
    rag_engine = load_knowledge_base(cfg.data_dir / "kb", document_store)
    loaded_chunks = len(rag_engine.chunks)
    ticket_store = TicketStore(cfg.db_path)
    service_state = new_service_state()
    mcp_server = build_mcp_server(
        rag_engine=rag_engine, ticket_store=ticket_store, service_state=service_state
    )
    mcp_bridge = MCPToolBridge(mcp_server)
    llm_provider = LLMProvider(cfg)
    orchestrator = MultiAgentOrchestrator(mcp_bridge=mcp_bridge, llm=llm_provider)

    app = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version,
        description=(
            "Cloud-native Multi-Agent Orchestration Platform with Model Context Protocol (MCP), "
            "Hybrid RAG, Guardrails, and Azure PaaS deployment."
        ),
    )

    # Expose core services on app.state for inspection & testing
    app.state.settings = cfg
    app.state.rag_engine = rag_engine
    app.state.ticket_store = ticket_store
    app.state.document_store = document_store
    app.state.mcp_bridge = mcp_bridge
    app.state.orchestrator = orchestrator
    app.state.loaded_chunks = loaded_chunks

    def verify_api_key(x_api_key: str | None = Header(default=None)) -> None:
        if cfg.api_key and x_api_key != cfg.api_key:
            raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key header")

    @app.exception_handler(Exception)
    async def unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
        req_id = getattr(request.state, "request_id", None) or uuid.uuid4().hex[:12]
        logger.error(
            "Unhandled API error",
            exc_info=exc,
            extra={"structured": {"request_id": req_id, "path": request.url.path}},
        )
        return JSONResponse(
            status_code=500,
            content={"detail": "Internal server error", "request_id": req_id},
            headers={"X-Request-ID": req_id},
        )

    @app.middleware("http")
    async def observability_middleware(request: Request, call_next: Any) -> Response:
        req_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
        request.state.request_id = req_id
        started = time.perf_counter()
        try:
            response: Response = await call_next(request)
        except Exception as exc:
            response = await unhandled_exception(request, exc)
        elapsed_ms = (time.perf_counter() - started) * 1000
        route = request.scope.get("route")
        metrics.record_request(getattr(route, "path", None) or "unmatched", elapsed_ms)
        response.headers["X-Request-ID"] = req_id
        response.headers["X-Latency-Ms"] = f"{elapsed_ms:.2f}"
        return response

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    async def console() -> HTMLResponse:
        web_index = Path(__file__).resolve().parent.parent.parent / "web" / "index.html"
        if not web_index.exists():
            return HTMLResponse("<h1>Ensis Agentic Platform API</h1><p>Visit <a href='/docs'>/docs</a>.</p>")
        return HTMLResponse(web_index.read_text(encoding="utf-8"))

    @app.get("/health", tags=["Operations"])
    async def health() -> dict[str, Any]:
        return {
            "status": "healthy",
            "service": cfg.app_name,
            "version": cfg.app_version,
            "llm_provider": llm_provider.provider_name,
            "dev_tools": cfg.app_env == "development",
        }

    @app.get("/ready", tags=["Operations"])
    async def ready() -> JSONResponse:
        chunks = len(rag_engine.chunks)
        db_ok = ticket_store.ping()
        is_ready = chunks > 0 and db_ok
        return JSONResponse(
            status_code=200 if is_ready else 503,
            content={
                "ready": is_ready,
                "rag_chunks_indexed": chunks,
                "database_ok": db_ok,
                "azure_openai_configured": cfg.azure_openai_configured,
            },
        )

    @app.get("/api/v1/metrics", tags=["Observability"], dependencies=[Depends(verify_api_key)])
    async def get_metrics() -> dict[str, Any]:
        return metrics.snapshot()

    @app.get("/api/v1/mcp/tools", tags=["MCP"], dependencies=[Depends(verify_api_key)])
    async def list_mcp_tools() -> dict[str, Any]:
        tools = await mcp_bridge.list_tools()
        return {"count": len(tools), "tools": tools}

    @app.post("/api/v1/rag/ingest", tags=["RAG"], dependencies=[Depends(verify_api_key)])
    async def ingest_document(payload: IngestDocumentRequest) -> dict[str, Any]:
        if not payload.content.strip() or not payload.title.strip():
            raise HTTPException(status_code=422, detail="Title and content must not be blank")
        title_guard = evaluate_input(payload.title)
        content_guard = evaluate_input(payload.content)
        blocked = sorted(set(title_guard.blocked_reasons + content_guard.blocked_reasons))
        if blocked:
            metrics.record_guardrail_block()
            raise HTTPException(
                status_code=422, detail=f"Document blocked by guardrails: {', '.join(blocked)}"
            )
        redacted = sorted(set(title_guard.redacted_pii_types + content_guard.redacted_pii_types))
        if redacted:
            metrics.record_pii_redaction(len(redacted))

        title, content = title_guard.sanitized_text, content_guard.sanitized_text
        document_store.save(payload.doc_id, title, content, payload.metadata)
        chunks = rag_engine.ingest_document(
            doc_id=payload.doc_id,
            title=title,
            content=content,
            metadata=payload.metadata,
        )
        return {
            "status": "indexed",
            "doc_id": payload.doc_id,
            "chunks_created": chunks,
            "total_chunks": len(rag_engine.chunks),
            "redacted_pii_types": redacted,
        }

    @app.post("/api/v1/rag/query", tags=["RAG"], dependencies=[Depends(verify_api_key)])
    async def query_rag(payload: RAGQueryRequest) -> dict[str, Any]:
        hits = rag_engine.search(query=payload.query, top_k=payload.top_k)
        return {
            "query": payload.query,
            "count": len(hits),
            "hits": [h.to_dict() for h in hits],
        }

    @app.post("/api/v1/agent/run", tags=["Agents"], dependencies=[Depends(verify_api_key)])
    async def run_agent(payload: AgentRunRequest) -> dict[str, Any]:
        result = await orchestrator.run(
            user_query=payload.query,
            auto_remediate=payload.auto_remediate,
        )
        return result.to_dict()

    @app.get("/api/v1/tickets", tags=["Operations"], dependencies=[Depends(verify_api_key)])
    async def list_tickets(
        status: TicketStatus | None = None,
        limit: int = Query(default=DEFAULT_TICKET_LIMIT, ge=1, le=MAX_TICKET_LIMIT),
    ) -> dict[str, Any]:
        tickets = ticket_store.list_tickets(status=status, limit=limit)
        return {"count": len(tickets), "tickets": tickets}

    @app.patch("/api/v1/tickets/{ticket_id}", tags=["Operations"], dependencies=[Depends(verify_api_key)])
    async def update_ticket(ticket_id: str, payload: TicketUpdateRequest) -> dict[str, Any]:
        ticket = ticket_store.update_status(ticket_id, payload.status)
        if ticket is None:
            raise HTTPException(status_code=404, detail=f"Ticket '{ticket_id}' not found")
        return ticket

    if cfg.app_env == "development":

        @app.post("/api/v1/dev/reset-services", tags=["Development"], dependencies=[Depends(verify_api_key)])
        async def reset_services() -> dict[str, Any]:
            reset_service_state(service_state)
            return {"status": "reset", "services": {k: v["status"] for k, v in service_state.items()}}

    return app


app = create_app()

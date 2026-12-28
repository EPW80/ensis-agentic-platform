"""Structured JSON logging and in-process observability metrics (Azure App Insights ready)."""

from __future__ import annotations

import json
import logging
import os
import statistics
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


class JsonFormatter(logging.Formatter):
    """Formats log records as single-line JSON for Azure Monitor / Log Analytics ingestion."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        extra = getattr(record, "structured", None)
        if isinstance(extra, dict):
            payload.update(extra)
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


_loggers: list[logging.Logger] = []


def _resolve_level(level: str) -> int:
    resolved = logging.getLevelName(level.strip().upper())
    return resolved if isinstance(resolved, int) else logging.INFO


def get_logger(name: str, level: str | None = None) -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        _loggers.append(logger)
    logger.setLevel(_resolve_level(level or os.getenv("LOG_LEVEL", "INFO")))
    logger.propagate = False
    return logger


def configure_logging(level: str) -> None:
    resolved = _resolve_level(level)
    for logger in _loggers:
        logger.setLevel(resolved)


@dataclass
class MetricsCollector:
    """Tracks request counts, latency distributions, MCP tool calls, and guardrail events."""

    request_counts: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    latencies_ms: dict[str, list[float]] = field(default_factory=lambda: defaultdict(list))
    tool_calls: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    tool_errors: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    guardrail_blocks: int = 0
    pii_redactions: int = 0
    started_at: float = field(default_factory=time.time)

    def record_request(self, endpoint: str, latency_ms: float) -> None:
        self.request_counts[endpoint] += 1
        bucket = self.latencies_ms[endpoint]
        bucket.append(latency_ms)
        if len(bucket) > 1000:
            del bucket[: len(bucket) - 1000]

    def record_tool_call(self, tool_name: str, success: bool = True) -> None:
        self.tool_calls[tool_name] += 1
        if not success:
            self.tool_errors[tool_name] += 1

    def record_guardrail_block(self) -> None:
        self.guardrail_blocks += 1

    def record_pii_redaction(self, count: int = 1) -> None:
        self.pii_redactions += count

    def snapshot(self) -> dict[str, Any]:
        latency_summary: dict[str, dict[str, float]] = {}
        for endpoint, samples in self.latencies_ms.items():
            if not samples:
                continue
            ordered = sorted(samples)
            p95_idx = max(0, int(len(ordered) * 0.95) - 1)
            latency_summary[endpoint] = {
                "count": len(ordered),
                "p50_ms": round(statistics.median(ordered), 2),
                "p95_ms": round(ordered[p95_idx], 2),
                "max_ms": round(ordered[-1], 2),
            }
        return {
            "uptime_seconds": round(time.time() - self.started_at, 2),
            "requests": dict(self.request_counts),
            "latency_ms": latency_summary,
            "mcp_tool_calls": dict(self.tool_calls),
            "mcp_tool_errors": dict(self.tool_errors),
            "security": {
                "guardrail_blocks": self.guardrail_blocks,
                "pii_redactions": self.pii_redactions,
            },
        }


metrics = MetricsCollector()

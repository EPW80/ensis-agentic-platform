"""SQLite-backed ticket store for autonomous SRE/support agent actions."""

from __future__ import annotations

from contextlib import closing
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class TicketStore:
    """Lightweight durable ticket repository (swappable with Azure SQL / Cosmos DB)."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS tickets (
                    ticket_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    owner TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at TEXT NOT NULL
                )
                """
            )

    def ping(self) -> bool:
        if not self.db_path.exists():
            return False
        try:
            with closing(self._connect()) as conn:
                conn.execute("SELECT 1 FROM tickets LIMIT 1").fetchall()
            return True
        except sqlite3.Error:
            return False

    def create_ticket(
        self,
        title: str,
        severity: str,
        summary: str,
        owner: str = "ai-platform-sre",
    ) -> dict[str, Any]:
        severity_norm = severity.upper() if severity.upper() in {"P1", "P2", "P3", "P4"} else "P3"
        ticket_id = f"INC-{uuid.uuid4().hex[:8].upper()}"
        created_at = datetime.now(timezone.utc).isoformat()
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO tickets (ticket_id, title, severity, summary, owner, status, created_at)
                VALUES (?, ?, ?, ?, ?, 'open', ?)
                """,
                (ticket_id, title, severity_norm, summary, owner, created_at),
            )
        return {
            "ticket_id": ticket_id,
            "title": title,
            "severity": severity_norm,
            "summary": summary,
            "owner": owner,
            "status": "open",
            "created_at": created_at,
        }

    def list_tickets(self, status: str | None = None) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM tickets WHERE status = ? ORDER BY created_at DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM tickets ORDER BY created_at DESC"
                ).fetchall()
        return [dict(row) for row in rows]

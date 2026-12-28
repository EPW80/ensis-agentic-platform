"""SQLite-backed store for documents ingested through the RAG API."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.rag.engine import HybridRAGEngine


class DocumentStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    doc_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    content TEXT NOT NULL,
                    metadata TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT NOT NULL
                )
                """
            )

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def save(self, doc_id: str, title: str, content: str, metadata: dict[str, Any] | None = None) -> None:
        with closing(self._connect()) as conn, conn:
            conn.execute(
                """
                INSERT INTO documents (doc_id, title, content, metadata, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(doc_id) DO UPDATE SET
                    title = excluded.title,
                    content = excluded.content,
                    metadata = excluded.metadata,
                    updated_at = excluded.updated_at
                """,
                (doc_id, title, content, json.dumps(metadata or {}), datetime.now(timezone.utc).isoformat()),
            )

    def list_documents(self) -> list[dict[str, Any]]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT * FROM documents ORDER BY doc_id").fetchall()
        return [{**dict(row), "metadata": json.loads(row["metadata"])} for row in rows]


def load_knowledge_base(kb_dir: Path, store: DocumentStore) -> HybridRAGEngine:
    engine = HybridRAGEngine()
    engine.ingest_directory(kb_dir)
    for doc in store.list_documents():
        engine.ingest_document(doc["doc_id"], doc["title"], doc["content"], doc["metadata"])
    return engine

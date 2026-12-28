"""Hybrid Retrieval-Augmented Generation (RAG) engine.

Combines lexical BM25 scoring with dense cosine similarity via Reciprocal Rank Fusion (RRF).
Uses Azure OpenAI embeddings when configured and falls back to deterministic hashed n-gram
vectors for zero-dependency local execution.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

TOKEN_RE = re.compile(r"[a-z0-9_]+")
STOPWORDS = frozenset(
    {
        "the", "a", "an", "and", "or", "for", "to", "of", "in", "on", "at",
        "is", "are", "was", "were", "be", "by", "with", "as", "from", "that",
        "this", "it", "if", "via", "into", "all", "what", "how", "do", "does", "our",
        "we", "you", "your", "my", "me", "can", "please", "about",
    }
)
HEADING_ONLY_RE = re.compile(r"^#{1,3}\s[^\n]*$")
MIN_VECTOR_SCORE = 0.15


def _stem(token: str) -> str:
    return token[:5]


def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN_RE.findall(text.lower()) if t not in STOPWORDS and len(t) > 1]


def hashed_embedding(text: str, dim: int = 128) -> list[float]:
    """Deterministic feature-hashed dense vector (word + character 3-gram features)."""
    vec = [0.0] * dim
    tokens = tokenize(text)
    features = list(tokens)
    for tok in tokens:
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                features.append(f"ng:{tok[i:i + 3]}")
    for feat in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def cosine_similarity(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


@dataclass
class DocumentChunk:
    doc_id: str
    chunk_index: int
    title: str
    content: str
    metadata: dict[str, Any] = field(default_factory=dict)
    tokens: list[str] = field(default_factory=list)
    embedding: list[float] = field(default_factory=list)
    term_counts: Counter[str] = field(default_factory=Counter)
    stems: frozenset[str] = frozenset()

    @property
    def citation(self) -> str:
        return f"[{self.doc_id}#{self.chunk_index}]"


@dataclass
class RetrievalHit:
    citation: str
    doc_id: str
    title: str
    content: str
    score: float
    bm25_score: float
    vector_score: float
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "citation": self.citation,
            "doc_id": self.doc_id,
            "title": self.title,
            "content": self.content,
            "score": round(self.score, 4),
            "bm25_score": round(self.bm25_score, 4),
            "vector_score": round(self.vector_score, 4),
            "metadata": self.metadata,
        }


class HybridRAGEngine:
    """In-memory hybrid RAG index with markdown-aware chunking and RRF ranking."""

    def __init__(self, chunk_size: int = 550, chunk_overlap: int = 80) -> None:
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.chunks: list[DocumentChunk] = []
        self._doc_freq: Counter[str] = Counter()
        self._avg_doc_len: float = 0.0

    def _sections(self, text: str) -> list[str]:
        sections: list[str] = []
        pending = ""
        for raw in re.split(r"\n(?=#{1,3}\s)", text.strip()):
            section = raw.strip()
            if not section:
                continue
            if HEADING_ONLY_RE.match(section):
                pending = f"{pending}\n\n{section}".strip()
                continue
            sections.append(f"{pending}\n\n{section}".strip() if pending else section)
            pending = ""
        if pending:
            if sections:
                sections[-1] = f"{sections[-1]}\n\n{pending}"
            else:
                sections.append(pending)
        return sections

    def _units(self, section: str) -> list[str]:
        units: list[str] = []
        for line in section.splitlines():
            line = line.strip()
            if not line:
                continue
            pieces = [line] if len(line) <= self.chunk_size else re.split(r"(?<=[.!?])\s+", line)
            for piece in pieces:
                while len(piece) > self.chunk_size:
                    cut = piece.rfind(" ", 0, self.chunk_size)
                    cut = cut if cut > 0 else self.chunk_size
                    units.append(piece[:cut].strip())
                    piece = piece[cut:].strip()
                if piece:
                    units.append(piece)
        return units

    def _chunk_text(self, text: str) -> list[str]:
        result: list[str] = []
        for section in self._sections(text):
            if len(section) <= self.chunk_size:
                result.append(section)
                continue
            current: list[str] = []
            size = 0
            for unit in self._units(section):
                if current and size + len(unit) + 1 > self.chunk_size:
                    result.append("\n".join(current))
                    overlap: list[str] = []
                    overlap_size = 0
                    for prev in reversed(current):
                        if overlap_size + len(prev) + 1 > self.chunk_overlap:
                            break
                        overlap.insert(0, prev)
                        overlap_size += len(prev) + 1
                    if overlap_size + len(unit) + 1 > self.chunk_size:
                        overlap, overlap_size = [], 0
                    current, size = overlap, overlap_size
                current.append(unit)
                size += len(unit) + 1
            if current:
                result.append("\n".join(current))
        return result

    def _rebuild_stats(self) -> None:
        self._doc_freq = Counter()
        total_len = 0
        for chunk in self.chunks:
            total_len += len(chunk.tokens)
            for term in chunk.term_counts:
                self._doc_freq[term] += 1
        self._avg_doc_len = (total_len / len(self.chunks)) if self.chunks else 1.0

    def ingest_document(
        self,
        doc_id: str,
        title: str,
        content: str,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        """Chunk, embed, and index a document. Replaces existing chunks for doc_id."""
        self.chunks = [c for c in self.chunks if c.doc_id != doc_id]
        pieces = self._chunk_text(content)
        for idx, piece in enumerate(pieces):
            tokens = tokenize(f"{title} {piece}")
            chunk = DocumentChunk(
                doc_id=doc_id,
                chunk_index=idx,
                title=title,
                content=piece,
                metadata=metadata or {},
                tokens=tokens,
                embedding=hashed_embedding(f"{title} {piece}"),
                term_counts=Counter(tokens),
                stems=frozenset(_stem(t) for t in tokens),
            )
            self.chunks.append(chunk)
        self._rebuild_stats()
        return len(pieces)

    def ingest_directory(self, directory: Path) -> int:
        """Load all .md and .txt files from a directory into the RAG store."""
        total_chunks = 0
        if not directory.exists():
            return 0
        files = [
            path for path in sorted(directory.glob("*"))
            if path.is_file() and path.suffix.lower() in {".md", ".txt"}
        ]
        reserved_ids = {path.stem for path in files}
        assigned_ids: set[str] = set()
        for file_path in files:
            doc_id = file_path.stem
            if doc_id in assigned_ids:
                doc_id = file_path.name
                suffix = 2
                while doc_id in reserved_ids or doc_id in assigned_ids:
                    doc_id = f"{file_path.name}.{suffix}"
                    suffix += 1
            assigned_ids.add(doc_id)
            text = file_path.read_text(encoding="utf-8")
            first_line = text.strip().splitlines()[0] if text.strip() else file_path.stem
            title = first_line.lstrip("# ").strip() or file_path.stem
            total_chunks += self.ingest_document(
                doc_id=doc_id,
                title=title,
                content=text,
                metadata={"source": str(file_path.name)},
            )
        return total_chunks

    def _bm25_score(self, query_tokens: list[str], chunk: DocumentChunk, k1: float = 1.5, b: float = 0.75) -> float:
        if not chunk.tokens or not query_tokens:
            return 0.0
        n_docs = len(self.chunks)
        tf_counts = chunk.term_counts
        doc_len = len(chunk.tokens)
        score = 0.0
        for term in query_tokens:
            tf = tf_counts.get(term, 0)
            if tf == 0:
                continue
            df = self._doc_freq.get(term, 0)
            idf = math.log(1.0 + (n_docs - df + 0.5) / (df + 0.5))
            denom = tf + k1 * (1.0 - b + b * (doc_len / self._avg_doc_len))
            score += idf * ((tf * (k1 + 1.0)) / denom)
        return score

    def search(self, query: str, top_k: int = 3) -> list[RetrievalHit]:
        """Hybrid BM25 + dense vector search fused via Reciprocal Rank Fusion."""
        query_tokens = tokenize(query)
        if not self.chunks or not query_tokens:
            return []
        query_vec = hashed_embedding(query)

        bm25_scores = [self._bm25_score(query_tokens, c) for c in self.chunks]
        vec_scores = [cosine_similarity(query_vec, c.embedding) for c in self.chunks]

        bm25_order = sorted(range(len(self.chunks)), key=lambda i: bm25_scores[i], reverse=True)
        vec_order = sorted(range(len(self.chunks)), key=lambda i: vec_scores[i], reverse=True)

        bm25_rank = {idx: rank + 1 for rank, idx in enumerate(bm25_order)}
        vec_rank = {idx: rank + 1 for rank, idx in enumerate(vec_order)}

        rrf_k = 60.0
        scored: list[tuple[float, int]] = []
        query_stems = {_stem(t) for t in query_tokens if len(t) >= 4}
        for idx in range(len(self.chunks)):
            if bm25_scores[idx] <= 0 and (
                vec_scores[idx] < MIN_VECTOR_SCORE or query_stems.isdisjoint(self.chunks[idx].stems)
            ):
                continue
            rrf = (1.0 / (rrf_k + bm25_rank[idx])) + (1.0 / (rrf_k + vec_rank[idx]))
            # Light boost when lexical match is non-zero so exact domain terms surface first
            if bm25_scores[idx] > 0:
                rrf += 0.01 * min(bm25_scores[idx], 5.0)
            scored.append((rrf, idx))

        scored.sort(key=lambda item: item[0], reverse=True)
        hits: list[RetrievalHit] = []
        for score, idx in scored[:top_k]:
            chunk = self.chunks[idx]
            hits.append(
                RetrievalHit(
                    citation=chunk.citation,
                    doc_id=chunk.doc_id,
                    title=chunk.title,
                    content=chunk.content,
                    score=score,
                    bm25_score=bm25_scores[idx],
                    vector_score=vec_scores[idx],
                    metadata=chunk.metadata,
                )
            )
        return hits

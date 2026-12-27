"""ROM como RAM: SQLite ring buffer con recuperación semántica para contexto LLM."""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

DATA_DIR = Path(__file__).parent.parent.parent / "data" / "context"
NEVER_EVICT_ROLES = {"system"}
KEEP_LAST_TURNS = 4  # nunca evictar los últimos N segmentos de usuario/asistente


@dataclass
class ContextSegment:
    id: int
    role: str
    content: str
    tool_name: Optional[str]
    ts: float
    evicted: bool
    summary: Optional[str]
    embedding: Optional[list[float]] = field(default=None, repr=False)


def _db(session_id: str) -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = DATA_DIR / f"{session_id}.db"
    conn = sqlite3.connect(str(path))
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS segments (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            role      TEXT NOT NULL,
            content   TEXT NOT NULL,
            tool_name TEXT,
            ts        REAL NOT NULL,
            evicted   INTEGER DEFAULT 0,
            summary   TEXT,
            embedding BLOB
        )
    """)
    conn.commit()
    return conn


def _encode(embedding: list[float]) -> bytes:
    import struct
    return struct.pack(f"{len(embedding)}f", *embedding)


def _decode(blob: bytes) -> list[float]:
    import struct
    n = len(blob) // 4
    return list(struct.unpack(f"{n}f", blob))


def _embed(text: str) -> Optional[list[float]]:
    try:
        from sentence_transformers import SentenceTransformer
        _model = _embed._cache.get("model")
        if _model is None:
            _model = SentenceTransformer("all-MiniLM-L6-v2")
            _embed._cache["model"] = _model
        return _model.encode(text[:512], show_progress_bar=False).tolist()
    except Exception as exc:
        logger.warning("[CONTEXT_STORE] _embed: %s: %s", type(exc).__name__, exc)
        return None


_embed._cache: dict = {}


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(x * x for x in b) ** 0.5
    return dot / (na * nb + 1e-9)


class ContextStore:
    """Memoria virtual por sesión. Evicta segmentos viejos al disco; recupera por similitud."""

    def __init__(self, session_id: str):
        self._sid = session_id
        self._conn = _db(session_id)

    def append(self, role: str, content: str, tool_name: Optional[str] = None) -> int:
        emb = _embed(content)
        blob = _encode(emb) if emb else None
        cur = self._conn.execute(
            "INSERT INTO segments (role, content, tool_name, ts, embedding) VALUES (?,?,?,?,?)",
            (role, content, tool_name, time.time(), blob),
        )
        self._conn.commit()
        return cur.lastrowid

    def evict(self, segment_ids: list[int], summarize_with: Optional[callable] = None) -> None:
        """Marca segmentos como evictados. Opcionalmente genera un resumen con el 1.5b."""
        for sid in segment_ids:
            row = self._conn.execute(
                "SELECT content FROM segments WHERE id=?", (sid,)
            ).fetchone()
            if not row:
                continue
            summary = None
            if summarize_with:
                try:
                    summary = summarize_with(row[0])
                except Exception as exc:
                    logger.warning("[CONTEXT_STORE] evict: %s: %s", type(exc).__name__, exc)
                    summary = row[0][:200] + "…"
            self._conn.execute(
                "UPDATE segments SET evicted=1, summary=? WHERE id=?",
                (summary, sid),
            )
        self._conn.commit()

    def recall(self, query: str, k: int = 3, min_similarity: float = 0.65) -> list[ContextSegment]:
        """Recupera los k segmentos evictados más similares a la query."""
        q_emb = _embed(query)
        if not q_emb:
            return []
        rows = self._conn.execute(
            "SELECT id, role, content, tool_name, ts, evicted, summary, embedding "
            "FROM segments WHERE evicted=1 AND embedding IS NOT NULL"
        ).fetchall()
        scored = []
        for row in rows:
            emb = _decode(row[7])
            sim = _cosine(q_emb, emb)
            if sim >= min_similarity:
                scored.append((sim, row))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [
            ContextSegment(r[0], r[1], r[2], r[3], r[4], bool(r[5]), r[6])
            for _, r in scored[:k]
        ]

    def active_messages(self) -> list[dict]:
        """Devuelve los mensajes no evictados en orden cronológico."""
        rows = self._conn.execute(
            "SELECT role, content, tool_name FROM segments WHERE evicted=0 ORDER BY id"
        ).fetchall()
        msgs = []
        for role, content, tool_name in rows:
            msg: dict = {"role": role, "content": content}
            if tool_name:
                msg["tool_name"] = tool_name
            msgs.append(msg)
        return msgs

    def compact_to_budget(self, budget_chars: int, summarize_with: Optional[callable] = None) -> bool:
        """
        Evicta los segmentos más antiguos hasta que el total de chars activos <= budget_chars.
        Nunca evicta system ni los últimos KEEP_LAST_TURNS segmentos de usuario/asistente.
        Returns True si se evictó algo.
        """
        rows = self._conn.execute(
            "SELECT id, role, content FROM segments WHERE evicted=0 ORDER BY id"
        ).fetchall()

        total = sum(len(r[2]) for r in rows)
        if total <= budget_chars:
            return False

        # identificar los últimos KEEP_LAST_TURNS segmentos de user/assistant
        protected_ids = set()
        user_assistant = [r for r in rows if r[1] not in NEVER_EVICT_ROLES]
        for r in user_assistant[-KEEP_LAST_TURNS:]:
            protected_ids.add(r[0])

        evictable = [r for r in rows if r[1] not in NEVER_EVICT_ROLES and r[0] not in protected_ids]
        if not evictable:
            return False

        to_evict = []
        for row in evictable:
            if total <= budget_chars:
                break
            to_evict.append(row[0])
            total -= len(row[2])

        if to_evict:
            self.evict(to_evict, summarize_with=summarize_with)
            return True
        return False

    def total_chars(self) -> int:
        row = self._conn.execute(
            "SELECT COALESCE(SUM(LENGTH(content)),0) FROM segments WHERE evicted=0"
        ).fetchone()
        return row[0] if row else 0

    def close(self) -> None:
        self._conn.close()

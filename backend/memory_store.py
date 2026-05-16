"""SQLite-backed long-term memory for the PersonalSupplyAssistant.

The store keeps durable preferences, facts, topics, and recent queries per user.
When an Azure OpenAI embeddings deployment is available, memories are embedded
and retrieved by cosine similarity; otherwise retrieval falls back to keyword
and recency scoring so the demo remains reliable offline.
"""

from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from backend.config import get_settings

_EMBEDDING_DIM = 1536
_EMBEDDING_DISABLED = False
_CREDENTIAL = None

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "have",
    "i", "in", "is", "it", "me", "my", "of", "on", "or", "our", "she",
    "that", "the", "to", "we", "what", "with", "you", "your",
}


def _db_path() -> Path:
    s = get_settings()
    configured = os.environ.get("MEMORY_DB_PATH")
    if configured:
        p = Path(configured)
        if not p.is_absolute():
            p = s.repo_root / p
    else:
        p = s.repo_root / "data" / "state" / "memory.sqlite"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path())
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def _connection():
    conn = _connect()
    try:
        yield conn
    finally:
        conn.close()


def init() -> None:
    with _connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS memories (
                id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                ts REAL NOT NULL,
                kind TEXT NOT NULL,
                content TEXT NOT NULL,
                embedding BLOB,
                metadata TEXT DEFAULT '{}'
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_user_ts ON memories(user_id, ts DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_user_kind ON memories(user_id, kind)")
        conn.commit()


def _embedding_endpoint() -> tuple[str, str, str]:
    s = get_settings()
    endpoint = os.environ.get("AZURE_OPENAI_ENDPOINT")
    if not endpoint:
        parsed = urlparse(s.foundry_endpoint)
        endpoint = f"{parsed.scheme}://{parsed.netloc}/openai"
    endpoint = endpoint.rstrip("/")
    parsed_endpoint = urlparse(endpoint)
    if not parsed_endpoint.path.rstrip("/").endswith("/openai"):
        endpoint = f"{endpoint}/openai"
    deployment = os.environ.get("AZURE_OPENAI_EMBEDDING_DEPLOYMENT", "text-embedding-3-small")
    api_version = os.environ.get("AZURE_OPENAI_API_VERSION", "2024-10-21")
    return endpoint, deployment, api_version


def _get_bearer_token() -> str:
    global _CREDENTIAL
    if _CREDENTIAL is None:
        from azure.identity import DefaultAzureCredential

        _CREDENTIAL = DefaultAzureCredential(exclude_interactive_browser_credential=True)
    token = _CREDENTIAL.get_token("https://cognitiveservices.azure.com/.default")
    return token.token


def _embed_text(text: str) -> list[float] | None:
    """Return an Azure OpenAI embedding when configured, otherwise None."""
    global _EMBEDDING_DISABLED
    if _EMBEDDING_DISABLED or not text.strip():
        return None

    endpoint, deployment, api_version = _embedding_endpoint()
    url = f"{endpoint}/deployments/{deployment}/embeddings?api-version={api_version}"
    headers = {"content-type": "application/json"}
    api_key = os.environ.get("AZURE_OPENAI_API_KEY")
    try:
        if api_key:
            headers["api-key"] = api_key
        else:
            headers["authorization"] = f"Bearer {_get_bearer_token()}"
        response = httpx.post(
            url,
            headers=headers,
            json={"input": text[:8000], "model": deployment},
            timeout=12.0,
        )
        response.raise_for_status()
        data = response.json()
        vector = data["data"][0]["embedding"]
        if isinstance(vector, list) and vector:
            return [float(v) for v in vector]
    except Exception:
        _EMBEDDING_DISABLED = True
    return None


def _encode_embedding(vector: list[float] | None) -> bytes | None:
    if not vector:
        return None
    return json.dumps(vector, separators=(",", ":")).encode("utf-8")


def _decode_embedding(blob: bytes | None) -> list[float] | None:
    if not blob:
        return None
    try:
        return [float(v) for v in json.loads(blob.decode("utf-8"))]
    except Exception:
        return None


def _tokens(text: str) -> set[str]:
    return {
        t
        for t in re.findall(r"[a-z0-9]+", text.lower())
        if len(t) > 2 and t not in _STOPWORDS
    }


def _keyword_score(query_tokens: set[str], content: str) -> float:
    if not query_tokens:
        return 0.0
    content_tokens = _tokens(content)
    if not content_tokens:
        return 0.0
    overlap = query_tokens & content_tokens
    if not overlap:
        return 0.0
    return len(overlap) / math.sqrt(len(query_tokens) * len(content_tokens))


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if not na or not nb:
        return 0.0
    return dot / (na * nb)


def _row_to_memory(row: sqlite3.Row, score: float | None = None) -> dict[str, Any]:
    metadata = {}
    try:
        metadata = json.loads(row["metadata"] or "{}")
    except Exception:
        metadata = {}
    rec = {
        "id": row["id"],
        "user_id": row["user_id"],
        "ts": row["ts"],
        "kind": row["kind"],
        "content": row["content"],
        "metadata": metadata,
    }
    if score is not None:
        rec["score"] = round(score, 4)
    return rec


def add(user_id: str, kind: str, content: str, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    """Persist one memory and return the stored record.

    Non-query memories are de-duplicated case-insensitively so repeated demo
    prompts refresh the memory instead of cluttering the panel.
    """
    init()
    user_id = (user_id or "maria").strip().lower()
    kind = (kind or "fact").strip().lower()
    content = " ".join((content or "").strip().split())
    if not content:
        raise ValueError("memory content cannot be empty")
    metadata_json = json.dumps(metadata or {}, default=str)

    with _connection() as conn:
        if kind != "query":
            existing = conn.execute(
                """
                SELECT * FROM memories
                WHERE user_id = ? AND kind = ? AND lower(content) = lower(?)
                LIMIT 1
                """,
                (user_id, kind, content),
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE memories SET ts = ?, metadata = ? WHERE id = ?",
                    (time.time(), metadata_json, existing["id"]),
                )
                conn.commit()
                refreshed = conn.execute("SELECT * FROM memories WHERE id = ?", (existing["id"],)).fetchone()
                return _row_to_memory(refreshed)

        rec_id = f"mem_{uuid.uuid4().hex[:12]}"
        embedding = _encode_embedding(_embed_text(content))
        conn.execute(
            "INSERT INTO memories (id, user_id, ts, kind, content, embedding, metadata) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (rec_id, user_id, time.time(), kind, content, embedding, metadata_json),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM memories WHERE id = ?", (rec_id,)).fetchone()
        return _row_to_memory(row)


def search(user_id: str, query: str, top: int = 5) -> list[dict[str, Any]]:
    """Retrieve relevant memories using embeddings when available plus keyword overlap."""
    init()
    user_id = (user_id or "maria").strip().lower()
    top = max(1, min(int(top or 5), 25))
    query_tokens = _tokens(query or "")
    query_embedding = _embed_text(query or "")

    with _connection() as conn:
        rows = conn.execute(
            "SELECT * FROM memories WHERE user_id = ? ORDER BY ts DESC LIMIT 500",
            (user_id,),
        ).fetchall()

    if not rows:
        return []

    now = time.time()
    scored: list[tuple[float, sqlite3.Row]] = []
    for row in rows:
        score = _keyword_score(query_tokens, row["content"])
        row_embedding = _decode_embedding(row["embedding"])
        if query_embedding and row_embedding:
            score += max(0.0, _cosine(query_embedding, row_embedding)) * 2.0
        if row["kind"] in {"preference", "fact"}:
            score += 0.15
        age_days = max(0.0, (now - float(row["ts"])) / 86400.0)
        score += max(0.0, 0.08 - (age_days * 0.002))
        scored.append((score, row))

    scored.sort(key=lambda item: (item[0], item[1]["ts"]), reverse=True)
    best = scored[:top]
    return [_row_to_memory(row, score=score) for score, row in best]


def all_for_user(user_id: str, limit: int = 200) -> list[dict[str, Any]]:
    init()
    user_id = (user_id or "maria").strip().lower()
    limit = max(1, min(int(limit or 200), 500))
    with _connection() as conn:
        rows = conn.execute(
            "SELECT * FROM memories WHERE user_id = ? ORDER BY ts DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [_row_to_memory(row) for row in rows]


def clear(user_id: str) -> int:
    init()
    user_id = (user_id or "maria").strip().lower()
    with _connection() as conn:
        cur = conn.execute("DELETE FROM memories WHERE user_id = ?", (user_id,))
        conn.commit()
        return int(cur.rowcount or 0)

"""Azure AI Search tools for the PolicyAdvisor.

What this is
------------
A `search_knowledge` tool that hits an Azure AI Search index built from
the markdown files in `knowledge/`. Falls back to in-process keyword
scoring when no Search endpoint is configured, so the demo always
returns *something* even on a fresh checkout.

Pattern demonstrated
--------------------
**Search-tool pattern**: a single tool the model can call to retrieve
grounding passages. Every result includes a `doc` filename + heading so
the model can produce real citations the UI links back to the source
markdown in the repo.

When to use this pattern
------------------------
Whenever the agent needs to ground its answer in a corpus that's too
large for the system prompt (policies, SOPs, handbooks, contracts).

Related files
-------------
* `knowledge/upload_to_search.py`   — uploads `knowledge/*.md` to the
                                      AI Search index named in `.env`.
* `backend/agents/policy_advisor.py` — the PromptAgent variant that uses
                                      Foundry's *built-in* AI Search tool
                                      (no custom code) — this file is the
                                      Python-tool equivalent for the
                                      InventoryConcierge to cross-reference
                                      policies inline.
"""

from __future__ import annotations

import json
import os
import re
from functools import lru_cache
from typing import Annotated, Any

from agent_framework import tool
from pydantic import Field

from backend.config import get_settings


# ----------------------------------------------------------------------------
# Local fallback — token overlap over the markdown files
# ----------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _load_corpus() -> list[dict[str, str]]:
    """Slice each knowledge markdown file into ## sections for retrieval."""
    s = get_settings()
    docs: list[dict[str, str]] = []
    for md in sorted(s.knowledge_dir.rglob("*.md")):
        text = md.read_text(encoding="utf-8")
        source = str(md.relative_to(s.knowledge_dir)).replace("\\", "/")
        chunks = re.split(r"\n(?=##\s)", text)
        for chunk in chunks:
            heading_match = re.match(r"#{1,3}\s+(.+)", chunk.strip())
            heading = heading_match.group(1).strip() if heading_match else md.stem
            docs.append({"doc": source, "heading": heading, "content": chunk.strip()})
    return docs


_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")


def _score(query: str, content: str) -> float:
    q_tokens = set(_TOKEN_RE.findall(query.lower()))
    c_tokens = _TOKEN_RE.findall(content.lower())
    if not q_tokens or not c_tokens:
        return 0.0
    return len(q_tokens & set(c_tokens)) / (len(q_tokens) ** 0.5)


def _local_search(query: str, k: int) -> list[dict[str, Any]]:
    scored: list[dict[str, Any]] = []
    for doc in _load_corpus():
        s = _score(query, doc["content"])
        if s > 0:
            scored.append({**doc, "score": round(s, 3)})
    scored.sort(key=lambda r: float(r["score"]), reverse=True)
    return scored[:k]


# ----------------------------------------------------------------------------
# Live — Azure AI Search via `azure-search-documents`
# ----------------------------------------------------------------------------


def _search_endpoint() -> str | None:
    """Compose the AI Search endpoint URL from env vars.

    We accept either `AZURE_AI_SEARCH_ENDPOINT` (full URL) or
    `AZURE_AI_SEARCH_NAME` (just the resource name) so the bicep template
    can pass whichever it has.
    """
    endpoint = os.environ.get("AZURE_AI_SEARCH_ENDPOINT")
    if endpoint:
        return endpoint.rstrip("/")
    name = os.environ.get("AZURE_AI_SEARCH_NAME")
    if name:
        return f"https://{name}.search.windows.net"
    return None


def _live_search(query: str, k: int) -> list[dict[str, Any]] | None:
    """Hit the Azure AI Search index. Returns None on any error so we fall back."""
    endpoint = _search_endpoint()
    if not endpoint:
        return None
    try:
        from azure.identity import DefaultAzureCredential
        from azure.search.documents import SearchClient
    except ImportError:
        return None

    s = get_settings()
    index_name = s.policy_search_index_name
    try:
        api_key = os.environ.get("AZURE_AI_SEARCH_KEY")
        if api_key:
            from azure.core.credentials import AzureKeyCredential

            client = SearchClient(endpoint, index_name, AzureKeyCredential(api_key))
        else:
            client = SearchClient(
                endpoint,
                index_name,
                DefaultAzureCredential(exclude_interactive_browser_credential=True),
            )
        results = client.search(search_text=query, top=k)
        return [
            {
                "doc": r.get("doc") or r.get("source") or index_name,
                "heading": r.get("heading") or r.get("title") or "",
                "content": r.get("content") or r.get("chunk") or "",
                "score": float(r.get("@search.score", 0.0) or 0.0),
            }
            for r in results
        ]
    except Exception:
        return None


# ----------------------------------------------------------------------------
# Agent-facing tool
# ----------------------------------------------------------------------------


@tool(approval_mode="never_require")
def search_knowledge(
    query: Annotated[
        str,
        Field(
            description=(
                "Natural-language question to look up in Contoso Logistics' policies, "
                "SLAs, customer specs, recall procedures, and ops handbook."
            )
        ),
    ],
    top_k: Annotated[int, Field(description="How many passages to return (default 4).")] = 4,
) -> str:
    """Search Contoso Logistics' policy + SOP corpus and return ranked passages.

    Returns JSON: `{ query, source: 'azure_search'|'local_markdown', results: [...] }`
    with `doc`, `heading`, `content`, and `score` per row.
    """
    live = _live_search(query, top_k)
    rows = live if live is not None else _local_search(query, top_k)
    return json.dumps(
        {
            "query": query,
            "source": "azure_search" if live is not None else "local_markdown",
            "results": rows,
        },
        default=str,
        indent=2,
    )


TOOLS = [search_knowledge]

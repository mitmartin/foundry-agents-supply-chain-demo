"""Fabric Data Agent client tool for the AnalyticsAdvisor.

What this is
------------
A single agent-facing tool, `query_analytics(question)`, that forwards a
natural-language question to a Microsoft Fabric Data Agent and returns the
answer text. Fabric Data Agents are LLM-backed analytics assistants that:

* Live inside a Fabric workspace.
* Are pointed at one or more Lakehouses / Warehouses / KQL DBs.
* Translate questions into SQL/DAX/KQL behind the scenes and return a
  natural-language answer with optional structured table results.

Pattern demonstrated
--------------------
**Service-mediated tool**: instead of writing SQL ourselves (the
`databricks_tools.py` pattern), we hand the question to a managed
service that already understands the schema and produces the answer.
Trade-off:

* Plus  — zero query authoring; schema changes don't break the tool;
          built-in semantics + safety filters from the Fabric Data Agent.
* Minus — opaque execution, requires a one-time manual setup in the
          Fabric portal, and adds a network round-trip per question.

When to use this pattern
------------------------
Analytics-style data where users want to ask many different questions
(historical sales, demand trends, customer mix). For known, predictable
queries against operational data, prefer `databricks_tools.py`.

Setup
-----
See `FABRIC_DATA_AGENT_SETUP.md` for the one-time Fabric portal setup
(create workspace, create lakehouse, upload analytics CSVs, create the
Data Agent, copy IDs into `.env`). The customer pastes:

    FABRIC_WORKSPACE_ID=<from Fabric workspace URL>
    FABRIC_DATA_AGENT_ID=<from the published Data Agent item>

Related
-------
Fabric Data Agent REST reference:
https://learn.microsoft.com/fabric/data-science/data-agent-consume-rest-api
"""

from __future__ import annotations

import json
import time
from functools import lru_cache
from typing import Annotated, Any

import requests
from agent_framework import tool
from azure.identity import DefaultAzureCredential
from pydantic import Field

from backend.config import get_settings


# ---------------------------------------------------------------------------
# Auth — Entra ID token cache
# ---------------------------------------------------------------------------

# `DefaultAzureCredential` walks the standard Azure auth chain:
# environment vars → Managed Identity → Azure CLI → VS Code → ...
# In Container Apps the Managed Identity step succeeds; locally the
# `az login` CLI step picks up. Browser interactive is excluded so a
# misconfigured server doesn't block waiting for a UI prompt.
@lru_cache(maxsize=1)
def _credential() -> DefaultAzureCredential:
    return DefaultAzureCredential(exclude_interactive_browser_credential=True)


def _get_fabric_token() -> str:
    """Fetch a bearer token for the Fabric API."""
    s = get_settings()
    return _credential().get_token(s.fabric_data_agent_audience).token


# ---------------------------------------------------------------------------
# Thread + run helpers (Fabric Data Agent uses an OpenAI-compatible API)
# ---------------------------------------------------------------------------


def _api_root() -> str:
    s = get_settings()
    if not s.fabric_data_agent_live:
        raise RuntimeError(
            "Fabric Data Agent is not configured. Set FABRIC_WORKSPACE_ID and "
            "FABRIC_DATA_AGENT_ID, then redeploy. See FABRIC_DATA_AGENT_SETUP.md."
        )
    return (
        f"https://api.fabric.microsoft.com/v1/workspaces/{s.fabric_workspace_id}"
        f"/aiSkills/{s.fabric_data_agent_id}/aiassistant/openai"
    )


# All Fabric REST calls require this api-version. The Fabric Data Agent
# exposes an OpenAI-Assistants-compatible API and the assistant_id used in
# /runs is **not** the Data Agent's GUID — you must POST /assistants first
# and use the returned `asst_xxx` id. See:
# https://learn.microsoft.com/fabric/data-science/data-agent-end-to-end-tutorial
_API_VERSION = "2024-05-01-preview"


def _qparams() -> dict[str, str]:
    return {"api-version": _API_VERSION}


def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {_get_fabric_token()}",
        "Content-Type": "application/json",
    }


@lru_cache(maxsize=1)
def _create_assistant() -> str:
    """Create the OpenAI-compatible assistant handle (cached). The `model`
    field is required by the OpenAI Assistants schema but ignored by
    Fabric — the Data Agent already binds its own model."""
    response = requests.post(
        f"{_api_root()}/assistants",
        headers=_headers(),
        params=_qparams(),
        json={"model": "not used"},
        timeout=30,
    )
    response.raise_for_status()
    return response.json()["id"]


def _create_thread() -> str:
    response = requests.post(
        f"{_api_root()}/threads",
        headers=_headers(),
        params=_qparams(),
        json={},
        timeout=30,
    )
    response.raise_for_status()
    return response.json()["id"]


def _post_message(thread_id: str, content: str) -> None:
    requests.post(
        f"{_api_root()}/threads/{thread_id}/messages",
        headers=_headers(),
        params=_qparams(),
        json={"role": "user", "content": content},
        timeout=30,
    ).raise_for_status()


def _start_run(thread_id: str) -> str:
    asst_id = _create_assistant()
    response = requests.post(
        f"{_api_root()}/threads/{thread_id}/runs",
        headers=_headers(),
        params=_qparams(),
        json={"assistant_id": asst_id},
        timeout=30,
    )
    response.raise_for_status()
    return response.json()["id"]


def _wait_for_run(thread_id: str, run_id: str, deadline_seconds: float = 120.0) -> str:
    """Poll the run until it reaches a terminal state. Returns the final status."""
    deadline = time.time() + deadline_seconds
    while time.time() < deadline:
        response = requests.get(
            f"{_api_root()}/threads/{thread_id}/runs/{run_id}",
            headers=_headers(),
            params=_qparams(),
            timeout=30,
        )
        response.raise_for_status()
        status = response.json().get("status", "")
        if status in {"completed", "failed", "cancelled", "expired"}:
            return status
        time.sleep(2.0)
    return "timeout"


def _read_assistant_text(thread_id: str) -> str:
    """Walk the message list newest-first and return the first assistant turn."""
    response = requests.get(
        f"{_api_root()}/threads/{thread_id}/messages",
        headers=_headers(),
        params={**_qparams(), "order": "desc", "limit": 10},
        timeout=30,
    )
    response.raise_for_status()
    data = response.json().get("data", [])
    for message in data:
        if message.get("role") != "assistant":
            continue
        chunks: list[str] = []
        for content in message.get("content", []):
            text_value = (content.get("text") or {}).get("value")
            if text_value:
                chunks.append(text_value)
        if chunks:
            return "\n\n".join(chunks)
    return ""


def _delete_thread(thread_id: str) -> None:
    """Best-effort thread cleanup."""
    try:
        requests.delete(
            f"{_api_root()}/threads/{thread_id}",
            headers=_headers(),
            params=_qparams(),
            timeout=15,
        )
    except Exception:  # noqa: BLE001 — cleanup is best-effort
        pass


# ---------------------------------------------------------------------------
# Agent-facing tool
# ---------------------------------------------------------------------------


@tool(approval_mode="never_require")
def query_analytics(
    question: Annotated[
        str,
        Field(
            description=(
                "Natural-language analytics question about historical sales, demand "
                "trends, customer mix, or SKU velocity. Examples: 'What were our top "
                "5 SKUs by revenue last quarter?', 'Which Chicago location grew "
                "fastest YoY?', 'What is our customer-mix trend over the last 12 months?'"
            )
        ),
    ],
) -> str:
    """Ask the Fabric Data Agent a natural-language analytics question.

    The Data Agent translates the question to SQL/DAX, runs it against the
    Lakehouse, and returns a natural-language answer with the underlying
    numbers cited verbatim. This is the right tool for analytics-style
    questions — for live operational lookups, use `databricks_tools.py`.
    """
    thread_id = _create_thread()
    try:
        _post_message(thread_id, question)
        run_id = _start_run(thread_id)
        status = _wait_for_run(thread_id, run_id)

        if status != "completed":
            return json.dumps(
                {
                    "ok": False,
                    "status": status,
                    "message": (
                        f"Fabric Data Agent run did not complete (status={status}). "
                        "Check the Fabric portal for run details."
                    ),
                }
            )

        answer = _read_assistant_text(thread_id) or (
            "Fabric Data Agent completed the run but returned no assistant text. "
            "Check the thread in the Fabric portal."
        )
        return json.dumps({"ok": True, "answer": answer, "thread_id": thread_id}, indent=2)
    finally:
        _delete_thread(thread_id)


def health() -> dict[str, Any]:
    """Lightweight health check for the AnalyticsAdvisor health endpoint."""
    s = get_settings()
    return {
        "configured": s.fabric_data_agent_live,
        "workspace_id": s.fabric_workspace_id,
        "data_agent_id": s.fabric_data_agent_id,
    }


TOOLS = [query_analytics]

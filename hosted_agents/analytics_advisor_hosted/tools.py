"""Tools for the AnalyticsAdvisor hosted agent.

Standalone, hosted-runtime equivalent of the same tools defined in
`backend/tools/fabric_data_agent_tools.py` and
`backend/tools/ai_search_tools.py`. The shape is identical — same
`@tool`-decorated callables, same return contract — but adapted for the
Foundry hosted runtime (config from `os.environ`, no in-process settings
dataclass, no local-Markdown fallback).
"""

from __future__ import annotations

import functools
import json
import logging
import os
import time
import traceback
from functools import lru_cache
from typing import Annotated, Any

import requests
from agent_framework import tool
from azure.identity import DefaultAzureCredential
from pydantic import Field

_LOGGER = logging.getLogger("analytics_advisor_hosted.tools")


def _surface_errors(fn):
    """Catch tool exceptions and return them as JSON so the model and the
    container logs both see the real cause instead of a generic
    "Function failed." string from the agent_framework wrapper.
    """

    @functools.wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 — intentional, see docstring
            _LOGGER.exception("tool %s failed", fn.__name__)
            return json.dumps(
                {
                    "error": f"{type(exc).__name__}: {exc}",
                    "tool": fn.__name__,
                    "trace_tail": traceback.format_exc().splitlines()[-6:],
                },
                default=str,
                indent=2,
            )

    return wrapped


# ----------------------------------------------------------------------------
# Auth helpers
# ----------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _credential() -> DefaultAzureCredential:
    """Cached `DefaultAzureCredential` — resolves to per-agent MI in Foundry."""
    return DefaultAzureCredential(exclude_interactive_browser_credential=True)


def _fabric_audience() -> str:
    return os.environ.get(
        "FABRIC_DATA_AGENT_AUDIENCE", "https://api.fabric.microsoft.com/.default"
    )


def _fabric_token() -> str:
    return _credential().get_token(_fabric_audience()).token


# ----------------------------------------------------------------------------
# Fabric Data Agent REST client
#
# The Fabric Data Agent exposes an **OpenAI-Assistants-compatible** API
# under `/aiSkills/{dataAgentId}/aiassistant/openai`. The flow is:
#
#   1. POST /assistants            -> create a session-scoped assistant
#                                     (returns `asst_xxx` id)
#   2. POST /threads               -> create a thread
#   3. POST /threads/{tid}/messages-> add the user question
#   4. POST /threads/{tid}/runs    -> start a run with body {assistant_id: asst_xxx}
#   5. GET  /threads/{tid}/runs/{rid} -> poll until terminal
#   6. GET  /threads/{tid}/messages?order=desc -> read the answer
#
# Critical: the Fabric *Data Agent* GUID (the item id) is NOT the
# OpenAI assistant_id. You must call /assistants first to get the
# `asst_xxx` id. Skipping this returns 400 "Expected an ID that begins
# with 'asst'."
#
# All requests must include `?api-version=2024-05-01-preview`.
#
# Reference (Fabric notebook example):
# https://learn.microsoft.com/fabric/data-science/data-agent-end-to-end-tutorial
# ----------------------------------------------------------------------------


_API_VERSION = "2024-05-01-preview"


def _fabric_configured() -> bool:
    return bool(os.environ.get("FABRIC_WORKSPACE_ID")) and bool(
        os.environ.get("FABRIC_DATA_AGENT_ID")
    )


def _api_root() -> str:
    workspace = os.environ["FABRIC_WORKSPACE_ID"]
    agent_id = os.environ["FABRIC_DATA_AGENT_ID"]
    return (
        f"https://api.fabric.microsoft.com/v1/workspaces/{workspace}"
        f"/aiSkills/{agent_id}/aiassistant/openai"
    )


def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {_fabric_token()}",
        "Content-Type": "application/json",
    }


def _qparams() -> dict[str, str]:
    return {"api-version": _API_VERSION}


@lru_cache(maxsize=1)
def _create_assistant() -> str:
    """Create the OpenAI-compatible assistant handle for this Data Agent.

    Cached for the lifetime of the process; the Data Agent itself is the
    real "assistant" — this just gives us the `asst_xxx` id the runs API
    requires. `model` is ignored by Fabric (the Data Agent already binds
    its own model), but the field is required.
    """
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
    """Best-effort thread cleanup so we don't leak Fabric state."""
    try:
        requests.delete(
            f"{_api_root()}/threads/{thread_id}",
            headers=_headers(),
            params=_qparams(),
            timeout=15,
        )
    except Exception:  # noqa: BLE001 — cleanup is best-effort
        pass


# ----------------------------------------------------------------------------
# Agent-facing tools
# ----------------------------------------------------------------------------


@tool(approval_mode="never_require")
@_surface_errors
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

    Returns JSON `{ok, answer, thread_id}` on success or
    `{ok: false, status, message}` on failure / not-configured.
    """
    if not _fabric_configured():
        return json.dumps(
            {
                "ok": False,
                "status": "not_configured",
                "message": (
                    "Fabric Data Agent is not configured for this hosted agent. "
                    "Set FABRIC_WORKSPACE_ID and FABRIC_DATA_AGENT_ID in agent.yaml "
                    "and redeploy. See FABRIC_DATA_AGENT_SETUP.md for the one-time "
                    "Fabric portal setup."
                ),
            }
        )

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


# ----------------------------------------------------------------------------
# Azure AI Search — same `search_knowledge` shape as the inventory variant.
# ----------------------------------------------------------------------------


def _search_endpoint() -> str | None:
    # Accept either the canonical azd-output name (AZURE_SEARCH_ENDPOINT)
    # or the older AZURE_AI_SEARCH_* aliases for back-compat.
    endpoint = os.environ.get("AZURE_SEARCH_ENDPOINT") or os.environ.get(
        "AZURE_AI_SEARCH_ENDPOINT"
    )
    if endpoint:
        return endpoint.rstrip("/")
    name = os.environ.get("AZURE_SEARCH_SERVICE_NAME") or os.environ.get(
        "AZURE_AI_SEARCH_NAME"
    )
    if name:
        return f"https://{name}.search.windows.net"
    return None


@tool(approval_mode="never_require")
@_surface_errors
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
    """Search Contoso's policy + SOP corpus and return ranked passages."""
    endpoint = _search_endpoint()
    if not endpoint:
        return json.dumps(
            {
                "query": query,
                "error": (
                    "AZURE_AI_SEARCH_ENDPOINT (or AZURE_AI_SEARCH_NAME) is not set "
                    "for this hosted agent. Configure it in agent.yaml and redeploy."
                ),
                "results": [],
            }
        )

    from azure.search.documents import SearchClient

    index_name = os.environ.get("POLICY_SEARCH_INDEX_NAME", "contoso-policies")
    client = SearchClient(endpoint, index_name, _credential())
    results = client.search(search_text=query, top=top_k)
    rows = [
        {
            "doc": r.get("doc") or r.get("source") or index_name,
            "heading": r.get("heading") or r.get("title") or "",
            "content": r.get("content") or r.get("chunk") or "",
            "score": float(r.get("@search.score", 0.0) or 0.0),
        }
        for r in results
    ]
    return json.dumps({"query": query, "results": rows}, default=str, indent=2)


TOOLS = [query_analytics, search_knowledge]

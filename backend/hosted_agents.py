"""Foundry hosted-agent proxy (containerized agents on Foundry).

What this is
------------
Two of our seven agent patterns run *inside* the Foundry data plane as
containerized "hosted agents" — see `hosted_agents/` for the source. This
module is the FastAPI side: it proxies invocations from the React UI to
the right `…/agents/<name>/endpoint/protocols/openai/responses` URL.

Agent shape demonstrated
------------------------
**Foundry hosted (containerized) agent.** The agent runs in a Foundry-managed
container, talks to data plane services (Databricks SDK, Azure AI Search)
using its own managed identity, and exposes an OpenAI-compatible
`responses` API. We invoke it with a token scoped to `https://ai.azure.com`
plus the `Foundry-Features: HostedAgents=V1Preview` header.

URL shape
---------
The data-plane endpoint that backs the OpenAI Responses protocol for a
named hosted agent on a Foundry project is:

    {project_endpoint}/agents/{agent_name}/endpoint/protocols/openai/responses?api-version=v1

`{project_endpoint}` must use the `services.ai.azure.com` host form. The
azd output uses `cognitiveservices.azure.com` for the *control plane*, so
we translate it here.

Related files
-------------
* `hosted_agents/inventory_concierge_hosted/` — the inventory hosted agent.
* `hosted_agents/analytics_advisor_hosted/`   — the analytics hosted agent.
* `scripts/deploy_hosted_agents.py`           — postdeploy that builds + registers them.
* `frontend/src/pages/HostedAgentsPage.tsx`   — the UI surface that calls these routes.
"""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, AsyncIterator

import httpx

from azure.identity.aio import DefaultAzureCredential

from backend.config import get_settings


# ---------------------------------------------------------------------------
# Static catalog. The two hosted agents we ship in `hosted_agents/`.
# Adding a new hosted agent? Drop a folder in `hosted_agents/<name>/`,
# extend `scripts/deploy_hosted_agents.py`, and add an entry below.
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class HostedAgentSpec:
    """Static metadata for a hosted agent registered with this backend."""

    name: str            # Agent name in Foundry (matches hosted_agents/<folder> + agent.yaml).
    title: str           # Human-readable title for the UI.
    pattern: str         # Capability label, e.g. "Hosted container + Databricks SDK".
    blurb: str           # One-sentence description for the UI.
    sample_prompts: list[str]


HOSTED_AGENTS: list[HostedAgentSpec] = [
    HostedAgentSpec(
        name="inventory-concierge-hosted",
        title="Inventory Concierge (hosted)",
        pattern="Foundry hosted container + Databricks SDK",
        blurb=(
            "Same operational-data brief as the in-process InventoryConcierge, but the agent "
            "runs in a Foundry-managed container with its own managed identity and queries "
            "Databricks directly from inside the data plane."
        ),
        sample_prompts=[
            "Show me the inventory snapshot for the most at-risk Critical Eight SKUs.",
            "What's our beef-patty exposure across the Chicago metro right now?",
            "Are any IoT alerts open for the cooler bins in Chicago today?",
            "What's our open supplier order coverage for buns this week?",
        ],
    ),
    HostedAgentSpec(
        name="analytics-advisor-hosted",
        title="Analytics Advisor (hosted)",
        pattern="Foundry hosted container + AI Search (+ optional Fabric Data Agent)",
        blurb=(
            "Hosted-container counterpart to AnalyticsAdvisor. Uses Azure AI Search for "
            "policy lookup and (when configured) calls a Fabric Data Agent for analytics SQL."
        ),
        sample_prompts=[
            "Search the Contoso policies for the food safety recall procedure summary.",
            "What does the customer-spec doc say about Critical Eight safety stock?",
            "What approval thresholds apply to procurement orders over $20k?",
            "Summarize our cold-chain SOP in three bullets.",
        ],
    ),
]


def get_spec(name: str) -> HostedAgentSpec | None:
    return next((h for h in HOSTED_AGENTS if h.name == name), None)


# ---------------------------------------------------------------------------
# URL + auth helpers
# ---------------------------------------------------------------------------

def _data_plane_endpoint() -> str:
    """Return the Foundry project endpoint forced to the `services.ai.azure.com` host.

    The azd output (`AZURE_AI_PROJECT_ENDPOINT`) sometimes uses the control-plane
    `cognitiveservices.azure.com` host. Hosted-agent invocation only works on the
    data-plane `services.ai.azure.com` host, so we translate it transparently.
    """
    endpoint = get_settings().foundry_endpoint.rstrip("/")
    return endpoint.replace(".cognitiveservices.azure.com", ".services.ai.azure.com")


def _agent_responses_url(agent_name: str) -> str:
    """Compose the agent-scoped OpenAI Responses URL.

    See module docstring for the URL shape.
    """
    return (
        f"{_data_plane_endpoint()}/agents/{agent_name}"
        f"/endpoint/protocols/openai/responses?api-version=v1"
    )


def _agent_metadata_url(agent_name: str) -> str:
    """Control-plane GET for a single agent (returns versions, status, MIs)."""
    return f"{_data_plane_endpoint()}/agents/{agent_name}?api-version=2025-11-15-preview"


# A single shared async credential is fine here — DefaultAzureCredential caches
# tokens internally for ~5 minutes, so we don't hammer IMDS on every request.
@lru_cache(maxsize=1)
def _credential() -> DefaultAzureCredential:
    return DefaultAzureCredential()


async def _bearer() -> str:
    """Acquire an Entra access token for the Foundry data plane."""
    token = await _credential().get_token("https://ai.azure.com/.default")
    return token.token


def _headers(bearer: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {bearer}",
        "Foundry-Features": "HostedAgents=V1Preview",
        "Content-Type": "application/json",
    }


# ---------------------------------------------------------------------------
# Status / catalog queries (powering the UI)
# ---------------------------------------------------------------------------

async def list_status() -> list[dict[str, Any]]:
    """Return a row per known hosted agent with its current Foundry status.

    For each agent we GET `/agents/{name}` on the project to pull the latest
    version number, status, and image tag. Errors are surfaced inline (not
    raised) so the UI can show a friendly "not deployed yet" tile.
    """
    out: list[dict[str, Any]] = []
    try:
        bearer = await _bearer()
    except Exception as e:  # pragma: no cover — only happens off-Azure
        for spec in HOSTED_AGENTS:
            out.append({
                "name": spec.name,
                "title": spec.title,
                "pattern": spec.pattern,
                "blurb": spec.blurb,
                "configured": False,
                "error": f"DefaultAzureCredential failed: {e!r}"[:200],
            })
        return out

    headers = _headers(bearer)
    async with httpx.AsyncClient(timeout=15) as client:
        for spec in HOSTED_AGENTS:
            row: dict[str, Any] = {
                "name": spec.name,
                "title": spec.title,
                "pattern": spec.pattern,
                "blurb": spec.blurb,
                "sample_prompts": list(spec.sample_prompts),
                "configured": False,
            }
            try:
                r = await client.get(_agent_metadata_url(spec.name), headers=headers)
                if r.status_code == 200:
                    body = r.json()
                    latest = (body.get("versions") or {}).get("latest") or {}
                    image = (latest.get("definition") or {}).get("image") or ""
                    row.update(
                        configured=True,
                        version=latest.get("version") or latest.get("versionNumber"),
                        status=latest.get("status"),
                        image_short=image.rsplit("/", 1)[-1][:80] if image else "",
                        instance_principal_id=(latest.get("instance_identity") or {}).get("principal_id"),
                        blueprint_principal_id=(latest.get("blueprint") or {}).get("principal_id"),
                    )
                elif r.status_code == 404:
                    row["error"] = "Not deployed yet — run `python scripts/deploy_hosted_agents.py`."
                else:
                    row["error"] = f"HTTP {r.status_code}: {r.text[:200]}"
            except Exception as e:  # pragma: no cover
                row["error"] = f"GET failed: {e!r}"[:300]
            out.append(row)
    return out


# ---------------------------------------------------------------------------
# Invocation — single-shot (non-streaming Foundry response, but we surface
# tool-call / tool-result / chunk events back as SSE for UI consistency)
# ---------------------------------------------------------------------------

def _truncate(s: str, n: int = 600) -> str:
    return s if len(s) <= n else s[:n] + "..."


async def invoke_stream(agent_name: str, message: str) -> AsyncIterator[dict[str, Any]]:
    """Invoke a hosted agent and stream synthetic SSE events for the UI.

    The Foundry hosted-agent OpenAI Responses endpoint returns a single JSON
    document containing the full output array. We parse that array and emit
    one event per item (tool call, tool result, assistant message) so the
    React `ReasoningPanel` shows the same shape it does for the in-process
    agents. This keeps the UX consistent across all agent patterns.
    """
    spec = get_spec(agent_name)
    if spec is None:
        yield {"type": "error", "message": f"Unknown hosted agent: {agent_name}"}
        return

    yield {
        "type": "start",
        "agent": agent_name,
        "title": spec.title,
        "pattern": spec.pattern,
        # Defer the deep-link to the caller (main.py) — `/api/hosted/agents`
        # already returns a `foundry_url` per agent that the UI uses. We
        # only emit a generic portal root here so old clients still get
        # something clickable.
        "trace_url": "https://ai.azure.com/",
    }

    try:
        bearer = await _bearer()
    except Exception as e:
        yield {"type": "error", "message": f"Auth failed: {e!r}"[:300]}
        return

    body = {
        "model": agent_name,
        "input": [
            {
                "role": "user",
                "content": [{"type": "input_text", "text": message}],
            }
        ],
    }
    url = _agent_responses_url(agent_name)
    headers = _headers(bearer)

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(180.0)) as client:
            r = await client.post(url, headers=headers, json=body)
        if r.status_code != 200:
            yield {
                "type": "error",
                "message": f"Foundry returned HTTP {r.status_code}: {_truncate(r.text, 400)}",
            }
            return
        resp = r.json()
    except Exception as e:
        yield {"type": "error", "message": f"Invocation failed: {e!r}"[:400]}
        return

    final_text = ""
    pending_calls: dict[str, dict[str, Any]] = {}
    for item in resp.get("output", []):
        kind = item.get("type")
        if kind == "function_call":
            call_id = item.get("call_id") or item.get("id") or ""
            pending_calls[call_id] = {
                "name": item.get("name"),
                "started_at": time.time(),
            }
            yield {
                "type": "tool_call",
                "call_id": call_id,
                "name": item.get("name"),
                "arguments": _truncate(item.get("arguments") or "", 400),
            }
        elif kind == "function_call_output":
            call_id = item.get("call_id") or ""
            meta = pending_calls.pop(call_id, {})
            yield {
                "type": "tool_result",
                "call_id": call_id,
                "name": meta.get("name"),
                "elapsed_ms": int((time.time() - (meta.get("started_at") or time.time())) * 1000),
                "result": _truncate(item.get("output") or "", 800),
            }
        elif kind == "message":
            for content in item.get("content") or []:
                if content.get("type") == "output_text":
                    text = content.get("text") or ""
                    if text:
                        final_text = text
                        yield {"type": "chunk", "delta": text}
        # Other types (reasoning, etc.) are intentionally ignored for now.

    yield {
        "type": "done",
        "text": final_text,
        "agent_version": (resp.get("agent_reference") or {}).get("version"),
        "agent_session_id": resp.get("agent_session_id"),
        "response_id": resp.get("response_id") or resp.get("id"),
    }

"""PolicyAdvisor — Foundry **PromptAgent v1** with the built-in AI Search tool.

What this is
------------
A thin async client around a Foundry **PromptAgent v1** (the modern,
versioned PromptAgent surface — *not* the legacy Assistants/threads API)
that has the **Azure AI Search built-in tool** attached. The agent
definition is created in Foundry by ``scripts/create_policy_advisor.py``;
this file just POSTs the user's message to the agent's OpenAI Responses
endpoint and adapts the response into a shape the FastAPI layer can hand
to the UI (text + citations).

Agent shape demonstrated
------------------------
**PromptAgent v1**: the agent definition (model, instructions, tools)
lives in the Foundry project as a versioned ``PromptAgentDefinition`` and
is addressed by **name**. The same agent is callable from this app, from
Teams, from Copilot, or from any other client that has the project
endpoint and a valid Entra token. Compare with ``inventory_concierge.py``
where the agent only exists in this Python process as an in-process ChatAgent,
or with ``hosted_agents/`` where the agent runs in a Foundry-managed container
(a Foundry hosted containerized agent).

Invocation surface
------------------
Foundry exposes every PromptAgent under the same OpenAI-compatible
Responses endpoint:

    POST {project}/agents/{name}/endpoint/protocols/openai/responses?api-version=v1

The same shape is used by ``backend/hosted_agents.py`` for hosted
(containerized) agents — different agent kinds, identical wire protocol.
We use ``DefaultAzureCredential`` to mint an Entra token for the
``https://ai.azure.com/.default`` audience and hit the URL directly with
``httpx`` rather than dragging in the OpenAI SDK.

Local fallback
--------------
If the Foundry agent is unreachable (or the deploy hasn't run yet) we
fall back to ``ai_search_tools.search_knowledge`` against the local
markdown corpus so fresh checkouts still produce useful answers.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import uuid
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Any
from urllib.parse import quote

import httpx

from backend.config import get_settings
from backend.tools import ai_search_tools


@dataclass(frozen=True)
class PolicyAdvisorResult:
    text: str
    citations: list[dict[str, str]]
    thread_id: str | None = None
    run_id: str | None = None
    run_status: str | None = None
    trace_url: str | None = None
    source: str = "foundry_agent"


def _as_dict(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if hasattr(value, "as_dict"):
        try:
            return value.as_dict()
        except Exception:
            return {}
    if hasattr(value, "items"):
        try:
            return dict(value.items())
        except Exception:
            return {}
    return {}


@lru_cache(maxsize=1)
def _policy_doc_lookup() -> dict[str, str]:
    try:
        return {p.name.lower(): p.name for p in get_settings().knowledge_dir.rglob("*.md") if p.is_file()}
    except Exception:
        return {}


def _extract_policy_doc_name(*values: Any) -> str | None:
    doc_lookup = _policy_doc_lookup()
    if not doc_lookup:
        return None
    for value in values:
        text = str(value or "")
        direct = text.strip().split("#", 1)[0].split("?", 1)[0].replace("\\", "/").rsplit("/", 1)[-1]
        if direct.lower() in doc_lookup:
            return doc_lookup[direct.lower()]
        for match in re.findall(r"[A-Za-z0-9_\-]+\.md", text):
            if match.lower() in doc_lookup:
                return doc_lookup[match.lower()]
    return None


def _citation_url(existing_url: str, *doc_hints: Any) -> str:
    if re.match(r"^https?://", existing_url or "", flags=re.IGNORECASE):
        return existing_url
    doc_name = _extract_policy_doc_name(*doc_hints)
    if doc_name:
        return f"/api/policy/docs/{quote(doc_name, safe='')}"
    return existing_url


def _merge_citations(*groups: list[dict[str, str]]) -> list[dict[str, str]]:
    merged: list[dict[str, str]] = []
    seen: set[str] = set()
    for group in groups:
        for citation in group or []:
            title = str(citation.get("title") or citation.get("source") or "Policy")
            source = str(citation.get("source") or title)
            url = _citation_url(str(citation.get("url") or ""), title, source)
            doc_name = _extract_policy_doc_name(title, source, url)
            if doc_name:
                title = doc_name
                url = _citation_url(url, doc_name)
            key = (doc_name or title or source).lower()
            if key in seen:
                continue
            seen.add(key)
            merged.append({"title": title, "url": url, "source": source})
    return merged


def _local_citations_for_query(message: str, limit: int = 30) -> list[dict[str, str]]:
    try:
        rows = ai_search_tools._local_search(message, limit)  # type: ignore[attr-defined]
    except Exception:
        return []

    common = {"what", "which", "does", "from", "this", "that", "with", "source", "document", "cite", "policy", "list"}
    query_terms = {token for token in re.findall(r"[a-z0-9]{4,}", message.lower()) if token not in common}

    def row_terms(row: dict[str, Any]) -> set[str]:
        text = " ".join(str(row.get(field) or "") for field in ("doc", "heading", "content"))
        return set(re.findall(r"[a-z0-9]{4,}", text.lower()))

    targeted_rows = [row for row in rows if query_terms and query_terms & row_terms(row)] or rows
    citations: list[dict[str, str]] = []
    for row in targeted_rows:
        title = str(row.get("doc") or row.get("source") or "policy")
        source = str(row.get("heading") or "local_markdown")
        doc_name = _extract_policy_doc_name(title)
        if doc_name:
            citations.append({"title": doc_name, "url": _citation_url("", doc_name), "source": source})
    return _merge_citations(citations)[:3]


def _trace_url(agent_name: str | None = None) -> str:
    """Deep-link into the new Foundry portal (`ai.azure.com/nextgen/r/...`).

    The legacy `ai.azure.com/build/agents` URL routes to the old portal which
    doesn't show our PromptAgent v1, so we build the new `nextgen/r/...`
    path here. We use the same encoded-resource format as the official
    Foundry "Open in Playground" link.
    """
    s = get_settings()
    sub = os.environ.get("AZURE_SUBSCRIPTION_ID")
    rg = s.foundry_project_resource_group
    if not sub or not rg:
        return "https://ai.azure.com/"
    try:
        host = s.foundry_endpoint.split("/api/projects/")[0]
        account = host.split("//", 1)[-1].split(".")[0]
        project = s.foundry_endpoint.rstrip("/").split("/")[-1]
        enc = base64.urlsafe_b64encode(uuid.UUID(sub).bytes).rstrip(b"=").decode()
        path = f"{enc},{rg},,{account},{project}"
        suffix = f"/agents/{agent_name}/build" if agent_name else "/agents"
        return f"https://ai.azure.com/nextgen/r/{path}/build{suffix}"
    except Exception:
        return "https://ai.azure.com/"


# ---------------------------------------------------------------------------
# PromptAgent v1 invocation via the OpenAI Responses protocol.
# Same URL shape as `backend/hosted_agents.py` — different agent kinds,
# identical wire protocol.
# ---------------------------------------------------------------------------

def _data_plane_endpoint() -> str:
    """Translate the project endpoint to the data-plane (services.ai) host.

    The azd output (``AZURE_AI_PROJECT_ENDPOINT``) sometimes uses the
    control-plane ``cognitiveservices.azure.com`` host; the OpenAI
    Responses surface only works on the data-plane
    ``services.ai.azure.com`` host.
    """
    return (
        get_settings()
        .foundry_endpoint.rstrip("/")
        .replace(".cognitiveservices.azure.com", ".services.ai.azure.com")
    )


def _agent_responses_url(agent_name: str) -> str:
    return (
        f"{_data_plane_endpoint()}/agents/{agent_name}"
        f"/endpoint/protocols/openai/responses?api-version=v1"
    )


@lru_cache(maxsize=1)
def _credential():
    # Imported lazily so the module still imports off-Azure (e.g. in CI).
    from azure.identity import DefaultAzureCredential
    return DefaultAzureCredential(exclude_interactive_browser_credential=True)


def _bearer_sync() -> str:
    return _credential().get_token("https://ai.azure.com/.default").token


def _citations_from_responses_output(output: list[dict[str, Any]], answer_text: str) -> list[dict[str, str]]:
    """Pull AI Search annotations out of an OpenAI Responses ``output`` array.

    PromptAgent v1 responses surface AI Search hits as
    ``message.content[].annotations[]`` items with ``type='url_citation'`` and
    a ``url_citation`` payload that includes ``title`` and ``url``. We
    normalize those into our existing citation shape and supplement with any
    raw ``*.md`` filenames found in the answer text.
    """
    citations: list[dict[str, str]] = []
    for item in output or []:
        if item.get("type") != "message":
            continue
        for content in item.get("content") or []:
            if content.get("type") != "output_text":
                continue
            for annotation in content.get("annotations") or []:
                ann = _as_dict(annotation)
                ann_type = str(ann.get("type") or "")
                payload: dict[str, Any] = {}
                if ann_type == "url_citation":
                    payload = ann.get("url_citation") or ann.get("urlCitation") or ann
                elif "url_citation" in ann:
                    payload = ann["url_citation"]
                else:
                    payload = ann
                title = str(payload.get("title") or ann.get("text") or "Azure AI Search citation")
                existing_url = str(payload.get("url") or payload.get("uri") or "")
                source = str(ann.get("text") or payload.get("title") or "Azure AI Search")
                citations.append(
                    {
                        "title": title,
                        "url": _citation_url(existing_url, title, source, ann.get("text")),
                        "source": source,
                    }
                )

    seen_docs: set[str] = set()
    for citation in citations:
        doc_name = _extract_policy_doc_name(citation.get("title"), citation.get("source"))
        if doc_name:
            citation["url"] = _citation_url(citation.get("url", ""), doc_name)
            seen_docs.add(doc_name.lower())
        else:
            seen_docs.add(str(citation.get("title") or "").lower())

    for doc in sorted(set(re.findall(r"[A-Za-z0-9_\-]+\.md", answer_text))):
        doc_name = _extract_policy_doc_name(doc) or doc
        key = doc_name.lower()
        if key not in seen_docs:
            citations.append({"title": doc_name, "url": _citation_url("", doc_name), "source": doc_name})
            seen_docs.add(key)
    return _merge_citations(citations)


def _text_from_responses_output(output: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for item in output or []:
        if item.get("type") != "message":
            continue
        for content in item.get("content") or []:
            if content.get("type") == "output_text":
                value = content.get("text") or ""
                if value:
                    parts.append(value)
    return "\n".join(parts).strip()


def _run_foundry_policy_advisor(message: str) -> PolicyAdvisorResult:
    s = get_settings()
    agent_name = s.policy_advisor_agent_name
    model = s.foundry_model

    body = {
        "model": model,
        "input": [
            {
                "role": "user",
                "content": [{"type": "input_text", "text": message}],
            }
        ],
        # PromptAgent v1 disallows the per-call ``instructions`` field — the
        # agent's stored definition already enforces the "use AI Search and
        # cite the policy doc names" rule. We force the agent to invoke its
        # registered tools at least once via ``tool_choice="required"``.
        "tool_choice": "required",
    }
    url = _agent_responses_url(agent_name)
    headers = {
        "Authorization": f"Bearer {_bearer_sync()}",
        "Foundry-Features": "HostedAgents=V1Preview",
        "Content-Type": "application/json",
    }
    r = httpx.post(url, headers=headers, json=body, timeout=httpx.Timeout(180.0))
    if r.status_code != 200:
        raise RuntimeError(
            f"PolicyAdvisor PromptAgent invocation returned HTTP {r.status_code}: {r.text[:400]}"
        )
    resp = r.json()
    output = resp.get("output") or []
    text = _text_from_responses_output(output)
    citations = _citations_from_responses_output(output, text)

    if not text:
        text = (
            "PolicyAdvisor completed the run but did not return text. "
            "Check the Foundry portal Agents pane for the latest version of "
            f"'{agent_name}'."
        )
    return PolicyAdvisorResult(
        text=text,
        citations=citations,
        thread_id=resp.get("agent_session_id"),
        run_id=str(resp.get("response_id") or resp.get("id") or ""),
        run_status="completed",
        trace_url=_trace_url(agent_name),
    )


async def _local_fallback(message: str) -> PolicyAdvisorResult:
    raw = await ai_search_tools.search_knowledge.invoke(query=message, top_k=4)
    payload = json.loads(raw)
    results = payload.get("results") or []
    citations = []
    for row in results:
        title = str(row.get("doc") or row.get("source") or "policy")
        source = str(row.get("heading") or "local_markdown")
        citations.append({"title": title, "url": _citation_url("", title, row.get("source")), "source": source})
    if not results:
        text = "PolicyAdvisor is not configured yet and the local policy corpus did not match that question."
    else:
        bullets = []
        for row in results[:3]:
            content = str(row.get("content") or "").replace("\n", " ")
            bullets.append(f"- {content[:420].strip()}...")
        text = (
            "PolicyAdvisor live Foundry agent is not configured in this runtime, so I used the local policy markdown fallback.\n\n"
            + "\n".join(bullets)
            + "\n\nSources: "
            + ", ".join(c["title"] for c in citations)
        )
    return PolicyAdvisorResult(text=text, citations=_merge_citations(citations), trace_url=_trace_url(), source="local_markdown")


def _foundry_configured() -> bool:
    s = get_settings()
    # PromptAgent v1 is addressed by name. We just need the project endpoint
    # and a non-empty agent name. The legacy POLICY_ADVISOR_AGENT_ID setting
    # is no longer required (and is ignored if present).
    return bool(s.foundry_endpoint and s.policy_advisor_agent_name)


async def ask_policy_advisor(message: str) -> PolicyAdvisorResult:
    if not _foundry_configured():
        return await _local_fallback(message)
    try:
        result = await asyncio.to_thread(_run_foundry_policy_advisor, message)
    except Exception as exc:
        # Don't crash the chat surface if the PromptAgent is mid-deploy or the
        # token isn't available — fall back to local retrieval.
        if os.environ.get("POLICY_ADVISOR_FAIL_LOUD"):
            raise
        fallback = await _local_fallback(message)
        return replace(
            fallback,
            text=(
                fallback.text
                + f"\n\n_(PolicyAdvisor PromptAgent unavailable: {exc.__class__.__name__})_"
            ),
        )
    supplemental = _local_citations_for_query(message) if not any(c.get("url") for c in result.citations) else []
    return replace(result, citations=_merge_citations(result.citations, supplemental))

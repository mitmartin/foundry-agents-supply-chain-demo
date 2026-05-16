"""Foundry Agents Supply-Chain Demo — FastAPI backend.

Routes
------
**Read-only data (Ops Dashboard)**
  GET    /healthz                       — liveness probe + config summary
  GET    /api/inventory                 — current snapshot
  GET    /api/locations                 — list of locations
  GET    /api/skus                      — list of SKUs (Critical Eight first)
  GET    /api/orders                    — recent supplier POs
  GET    /api/forecast                  — demand forecast

**Chat (SSE)**
  POST   /api/chat (SSE)                — InventoryConcierge (ChatAgent with Python-function tools)
  POST   /api/analytics/chat (SSE)      — AnalyticsAdvisor (ChatAgent that calls a Fabric Data Agent service tool)
  POST   /api/policy/chat (SSE)         — PolicyAdvisor (Foundry PromptAgent v1 with built-in AI Search)
  POST   /api/memory/chat (SSE)         — PersonalSupplyAssistant (Long-term-memory wrapper around a ChatAgent)

**Multi-agent workflow (SSE)**
  POST   /api/workflows/reorder (SSE)   — InventoryAnalyst → DemandForecaster → ProcurementPlanner

**Approvals (HITL)**
  GET    /api/approvals                 — list pending + decided approvals
  GET    /api/approvals/{id}            — one approval
  POST   /api/approvals/{id}/decision   — approve or reject; on approve, places orders
  GET    /approvals/{id}/decision       — same, but GET so external link buttons work

**Events**
  POST   /api/events/iot                — Logic App / Event Grid callback
  POST   /api/events/iot/simulate       — convenience: trigger a believable alert + workflow

**Memory**
  GET    /api/memory/list               — durable memories for a user
  POST   /api/memory/clear              — clear memories for a user

**Policy docs (citations)**
  GET    /api/policy/docs               — list available policy markdown files
  GET    /api/policy/docs/{name}        — read one policy markdown file

**Hosted agents (Foundry hosted containerized)**
  GET    /api/hosted/agents             — catalog + live Foundry status
  POST   /api/hosted/{name}/chat (SSE)  — proxy invoke a hosted agent

**Agent + analytics health**
  GET    /api/analytics/health          — Fabric Data Agent config check
  GET    /api/agents/activity           — recent agent activity feed
  GET    /api/agents/status             — which PromptAgents are reachable

**Foundry evaluations (link-only)**
  GET    /api/evaluations               — returns a portal link to view eval runs

The HITL gate lives here, not inside the workflow, so the user can SEE the
plan in the UI before approving — that is a stronger pattern than an opaque
pause inside the workflow.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import time
import uuid
from datetime import datetime, timezone
from typing import Any, AsyncIterator
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel

from backend import hosted_agents as hosted_agents_proxy
from backend import memory_store, store
from backend.agent_tools import router as agent_tools_router
from backend.agents import (
    personal_supply_assistant,
    policy_advisor,
    supply_ops_router,
)
from backend.config import get_settings
from backend.tools import databricks_tools, fabric_data_agent_tools, supplier_tools


# ---------------------------------------------------------------------------
# App Insights — wire up OpenTelemetry distro if a connection string is present.
# This gives live traces + request rate + dependency calls in Azure Monitor —
# the same data the Foundry control-plane shows for its PromptAgents.
# ---------------------------------------------------------------------------

_appinsights_enabled = False
try:
    _settings_for_obs = get_settings()
    if _settings_for_obs.appinsights_conn_str:
        from azure.monitor.opentelemetry import configure_azure_monitor

        configure_azure_monitor(
            connection_string=_settings_for_obs.appinsights_conn_str,
            logger_name="contoso_logistics",
        )
        _appinsights_enabled = True
        print("[obs] Azure Monitor OpenTelemetry wired (App Insights live).")

        # Turn on agent_framework's own instrumentation hooks. Without this,
        # multi-agent workflow spans get NonRecordingSpan placeholders and
        # downstream span processors (e.g. _GenAIMainAgentSpanProcessor) raise
        # AttributeError on `span.attributes`.
        try:
            from agent_framework.observability import enable_instrumentation

            enable_instrumentation()
            print("[obs] Agent Framework instrumentation enabled.")
        except Exception as _ie:
            print(f"[obs] enable_instrumentation skipped: {_ie!r}")

        # Defensive patch: the GenAI main-agent span processor in
        # azure-monitor-opentelemetry-exporter does
        #   attributes = span.attributes
        # in on_end, which raises AttributeError if a NonRecordingSpan ever
        # makes it through (it has no `attributes` attr). Belt-and-suspenders
        # with `enable_instrumentation()` above so the workflow never blows up.
        try:
            from azure.monitor.opentelemetry.exporter._gen_ai import _processor as _gen_ai_proc

            _orig_on_end = _gen_ai_proc._GenAIMainAgentSpanProcessor.on_end

            def _safe_on_end(self, span):
                if not hasattr(span, "attributes"):
                    return
                try:
                    return _orig_on_end(self, span)
                except AttributeError:
                    return

            _gen_ai_proc._GenAIMainAgentSpanProcessor.on_end = _safe_on_end
            print("[obs] Patched _GenAIMainAgentSpanProcessor.on_end for NonRecordingSpan safety.")
        except Exception as _pe:
            print(f"[obs] gen_ai processor patch skipped: {_pe!r}")

        # Defensive patch: azure.ai.projects.telemetry._responses_instrumentor
        # does `span.span_instance.attributes.get(...)` (and a guard
        # `if span.span_instance.attributes`) which both raise AttributeError
        # when span_instance is a NonRecordingSpan. We make the helper
        # tolerant of non-recording spans so the chat call still succeeds
        # even when telemetry can't capture it.
        try:
            from azure.ai.projects.telemetry import _responses_instrumentor as _ri

            def _safe_append_to_message_attribute(self, span, attribute_name, new_messages):
                import json as _json

                inner = getattr(span, "span_instance", None)
                attrs = getattr(inner, "attributes", None) if inner is not None else None
                existing_value = attrs.get(attribute_name) if attrs else None

                if existing_value:
                    try:
                        existing_messages = _json.loads(existing_value)
                        if not isinstance(existing_messages, list):
                            existing_messages = []
                    except Exception:
                        existing_messages = []
                    combined_messages = existing_messages + new_messages
                else:
                    combined_messages = new_messages

                combined_json = _json.dumps(combined_messages, ensure_ascii=False)
                try:
                    span.add_attribute(attribute_name, combined_json)
                except Exception:
                    pass

            _ri._ResponsesInstrumentorPreview._append_to_message_attribute = (
                _safe_append_to_message_attribute
            )
            print("[obs] Patched ResponsesInstrumentor._append_to_message_attribute for NonRecordingSpan safety.")
        except Exception as _rip:
            print(f"[obs] ResponsesInstrumentor patch skipped: {_rip!r}")
    else:
        print("[obs] APPLICATIONINSIGHTS_CONNECTION_STRING not set — telemetry disabled.")
except Exception as _e:
    print(f"[obs] Failed to init Azure Monitor: {_e!r}")


app = FastAPI(title="Contoso Logistics — Foundry Agents Demo", version="1.0.0")

if _appinsights_enabled:
    try:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

        FastAPIInstrumentor.instrument_app(app)
        print("[obs] FastAPI auto-instrumentation enabled.")
    except Exception as _e:
        print(f"[obs] FastAPI instrumentation skipped: {_e!r}")


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# PromptAgent OpenAPI surface — exposes our in-process tools as REST so the
# PromptAgent in the Foundry portal can call them via OpenApiTool.
app.include_router(agent_tools_router)


# ---------------------------------------------------------------------------
# Lazy agent singletons (one instance per process so chat retains tone)
# ---------------------------------------------------------------------------

_personal_assistant = None


def _get_personal_assistant():
    global _personal_assistant
    if _personal_assistant is None:
        _personal_assistant = personal_supply_assistant.build()
    return _personal_assistant


# ---------------------------------------------------------------------------
# SSE helpers
# ---------------------------------------------------------------------------


def _sse(event: dict[str, Any]) -> str:
    """Format a Python dict as one Server-Sent Events frame."""
    return f"data: {json.dumps(event, default=str)}\n\n"


# ---------------------------------------------------------------------------
# Foundry portal deep-link helpers (built from settings, no hardcoded IDs)
# ---------------------------------------------------------------------------


def _encoded_subscription_id(sub_id: str) -> str:
    """URL-safe base64 of the 16 GUID bytes, padding stripped.

    The new Foundry portal addresses every project by an opaque path of the
    shape `{enc-sub},{rg},,{account},{project}` where `enc-sub` is this
    encoding of the subscription GUID (not the GUID string itself).
    """
    try:
        return base64.urlsafe_b64encode(uuid.UUID(sub_id).bytes).rstrip(b"=").decode()
    except Exception:
        return ""


def _foundry_resource_path() -> str | None:
    """Return the encoded `{enc-sub},{rg},,{account},{project}` path, or None.

    None means we don't have enough info to deep-link into a specific project
    (most often: `AZURE_SUBSCRIPTION_ID` isn't set in the Container App env)
    and the caller should fall back to a generic portal URL.
    """
    s = get_settings()
    sub = os.environ.get("AZURE_SUBSCRIPTION_ID")
    rg = s.foundry_project_resource_group
    if not sub or not rg:
        return None
    try:
        host = s.foundry_endpoint.split("/api/projects/")[0]
        account = host.split("//", 1)[-1].split(".")[0]
        project = s.foundry_endpoint.rstrip("/").split("/")[-1]
        enc = _encoded_subscription_id(sub)
        if not enc or not account or not project:
            return None
        return f"{enc},{rg},,{account},{project}"
    except Exception:
        return None


def _foundry_portal_url(suffix: str = "") -> str:
    """Build a deep-link into the **new** Foundry portal at `ai.azure.com/nextgen/r/...`.

    The legacy `ai.azure.com/build/agents` URLs route to the old portal,
    which doesn't show our PromptAgent v1 + hosted agents. The new portal
    uses `nextgen/r/{encodedSubId},{rg},,{account},{project}/build/...`
    paths and surfaces every modern agent kind.

    If we can't compute the encoded resource path (no subscription id, no
    rg) we fall back to the new-portal home page.
    """
    path = _foundry_resource_path()
    suffix = suffix.lstrip("/")
    if path:
        return f"https://ai.azure.com/nextgen/r/{path}/build/{suffix}" if suffix else f"https://ai.azure.com/nextgen/r/{path}/build"
    return "https://ai.azure.com/"


def _foundry_agent_url(agent_name: str | None) -> str:
    """Deep-link to one specific agent's "build" page in the new Foundry portal."""
    if not agent_name:
        return _foundry_portal_url("agents")
    return _foundry_portal_url(f"agents/{agent_name}/build")


# Map UI-side agent names to the actual agent name registered in Foundry.
# After the demo consolidation, InventoryConcierge and AnalyticsAdvisor are
# both backed by their hosted (containerized) variants — the in-process
# ChatAgent patterns were dropped to remove duplication. Agents that
# legitimately stay in-process (PersonalSupplyAssistant, SupplyOpsRouter)
# map to None — they don't exist in Foundry and trying to deep-link would 404.
_AGENT_FOUNDRY_NAMES: dict[str, str | None] = {
    "InventoryConcierge": "inventory-concierge-hosted",
    "AnalyticsAdvisor": "analytics-advisor-hosted",
    "PolicyAdvisor": None,  # resolved separately from settings.policy_advisor_agent_name
    "SupplyOpsRouter": None,
    "PersonalSupplyAssistant": None,
}


def _agent_foundry_url(app_name: str) -> str | None:
    """Return the Foundry portal URL for an app-side agent name, or None."""
    foundry_name = _AGENT_FOUNDRY_NAMES.get(app_name)
    if foundry_name is None:
        return None
    return _foundry_agent_url(foundry_name)


FOUNDRY_PORTAL_TRACE_URL = "https://ai.azure.com/"


# ---------------------------------------------------------------------------
# Policy doc serving (citations)
# ---------------------------------------------------------------------------


def _load_policy_doc_paths() -> dict[str, Any]:
    try:
        knowledge_dir = get_settings().knowledge_dir
        docs: dict[str, Any] = {}
        for path in sorted(knowledge_dir.rglob("*.md")):
            if path.is_file():
                docs.setdefault(path.name, path)
        return docs
    except Exception:
        return {}


POLICY_DOC_PATHS = _load_policy_doc_paths()
POLICY_DOC_NAMES = frozenset(POLICY_DOC_PATHS)


def _resolve_policy_doc_path(doc_name: str) -> Any:
    if "/" in doc_name or "\\" in doc_name or not doc_name.endswith(".md"):
        raise HTTPException(status_code=404, detail="Policy document not found")
    path = POLICY_DOC_PATHS.get(doc_name)
    if path is None or not path.is_file():
        raise HTTPException(status_code=404, detail="Policy document not found")
    return path


# ---------------------------------------------------------------------------
# Reasoning + tool-call introspection helpers
#
# The chat routes stream framework events back to the UI as a "reasoning
# panel" so the user sees real chain-of-thought + tool calls + results.
# Foundry's reasoning models (gpt-5, o-series) emit `reasoning.summary`
# updates we can pass through; for non-reasoning models we still surface
# tool call/result events so the panel never goes empty.
# ---------------------------------------------------------------------------


def _first_attr(obj: Any, *names: str) -> Any:
    for name in names:
        try:
            value = obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)
        except Exception:
            continue
        if value is not None and value != "":
            return value
    return None


def _reasoning_run_options() -> dict[str, Any]:
    """Return the run options that turn on reasoning summaries for known reasoning families."""
    model = get_settings().foundry_reasoning_model.lower()
    if model.startswith(("o1", "o3", "o4")) or "gpt-5" in model:
        return {"reasoning": {"effort": "low", "summary": "auto"}}
    return {}


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_safe(v) for v in value]
    for method in ("model_dump", "to_dict", "dict"):
        fn = getattr(value, method, None)
        if callable(fn):
            try:
                return _json_safe(fn())
            except Exception:
                pass
    return str(value)


def _coerce_args(value: Any) -> Any:
    if value is None:
        return {}
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except Exception:
            return {"raw": raw}
    return _json_safe(value)


def _try_parse_tool_args(raw: str) -> tuple[Any, bool]:
    text = raw.strip()
    if not text:
        return {}, False
    try:
        parsed = json.loads(text)
    except Exception:
        return {"raw": text}, False
    if isinstance(parsed, (dict, list)):
        return parsed, True
    return {"raw": parsed}, True


def _combine_arg_fragment(previous: str, fragment: str) -> str:
    if not previous:
        return fragment
    if fragment.startswith(previous):
        return fragment
    return previous + fragment


def _truncate(value: str, limit: int = 4000) -> str:
    if len(value) <= limit:
        return value
    return value[:limit] + "…"


def _coerce_result(value: Any) -> str:
    safe = _json_safe(value)
    if isinstance(safe, str):
        return _truncate(safe)
    try:
        return _truncate(json.dumps(safe, indent=2, default=str))
    except Exception:
        return _truncate(str(safe))


def _coerce_tool_text(value: Any) -> str:
    """Tool results may be strings, framework wrappers, or MCP-style content
    blocks (`[{"type": "text", "text": "..."}, ...]`) — normalize to str."""
    if isinstance(value, str):
        return value
    # MCP-style content blocks (what agent_framework's @tool .invoke() returns)
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
                continue
            text = None
            if isinstance(item, dict):
                text = item.get("text") or item.get("value") or item.get("content")
            else:
                for attr in ("text", "value", "content"):
                    cand = getattr(item, attr, None)
                    if isinstance(cand, str):
                        text = cand
                        break
            if isinstance(text, str):
                parts.append(text)
        if parts:
            return "".join(parts)
    for attr in ("text", "value", "content", "result"):
        candidate = getattr(value, attr, None)
        if isinstance(candidate, str):
            return candidate
    return json.dumps(_json_safe(value), default=str)


_REASONING_FIELDS = (
    "reasoning_content", "reasoningContent",
    "reasoning_summary", "reasoningSummary",
    "summary_text", "summaryText",
    "thought", "summary", "text", "content",
)


def _extract_reasoning_texts(value: Any) -> list[str]:
    texts: list[str] = []

    def collect(candidate: Any) -> None:
        if candidate is None:
            return
        if isinstance(candidate, str):
            cleaned = candidate.strip()
            if cleaned:
                texts.append(cleaned)
            return
        if isinstance(candidate, dict):
            for key in _REASONING_FIELDS:
                if key in candidate:
                    collect(candidate.get(key))
            return
        if isinstance(candidate, (list, tuple, set)):
            for item in candidate:
                collect(item)
            return
        for method in ("model_dump", "to_dict", "dict"):
            fn = getattr(candidate, method, None)
            if callable(fn):
                try:
                    collect(fn())
                    return
                except Exception:
                    pass

    for field in _REASONING_FIELDS:
        collect(_first_attr(value, field))
    collect(_first_attr(value, "additional_properties", "additionalProperties"))
    return list(dict.fromkeys(texts))


def _iter_update_contents(update: Any) -> list[Any]:
    contents = _first_attr(update, "contents", "content")
    if contents is None or isinstance(contents, (str, bytes)):
        return []
    if isinstance(contents, (list, tuple, set)):
        return list(contents)
    return [contents]


def _duration_ms(content: Any, started: float | None) -> int | None:
    explicit = _first_attr(content, "duration_ms", "durationMs", "elapsed_ms", "elapsedMs")
    if explicit is not None:
        try:
            return int(float(explicit))
        except Exception:
            pass
    if started is not None:
        return int((time.perf_counter() - started) * 1000)
    return None


def _emit_pending_tool_call(*, call_id, pending_calls, active_calls, seen_calls, events):
    pending = pending_calls.get(call_id)
    if not pending or call_id in seen_calls:
        return
    args, _ = _try_parse_tool_args(str(pending.get("args_raw") or ""))
    name = str(pending.get("name") or "tool")
    seen_calls.add(call_id)
    active_calls.setdefault(call_id, time.perf_counter())
    events.append({"type": "tool_call", "name": name, "args": args, "call_id": call_id})


def _reasoning_events_from_update(
    update: Any,
    *,
    active_calls: dict[str, float],
    seen_calls: set[str],
    seen_results: set[str],
    pending_calls: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Translate an Agent Framework streaming update into UI-ready events.

    Returns a list of `tool_call` / `tool_result` / `thinking` events that
    feed the front-end's ReasoningPanel. The framework's update shapes
    differ between models, so this function pattern-matches conservatively.
    """
    events: list[dict[str, Any]] = []
    for content in _iter_update_contents(update):
        type_name = type(content).__name__
        kind = str(_first_attr(content, "type", "kind", "content_type") or type_name)
        marker = f"{type_name} {kind}".lower()
        is_call = any(token in marker for token in ("functioncall", "function_call", "toolcall", "tool_call"))
        is_result = any(token in marker for token in ("functionresult", "function_result", "toolresult", "tool_result"))

        if is_call:
            name = str(_first_attr(content, "name", "function_name", "functionName", "tool_name", "toolName") or "tool")
            raw_args = _first_attr(content, "arguments", "arguments_json", "args", "parameters", "input")
            call_id = str(
                _first_attr(content, "call_id", "callId", "id", "tool_call_id", "toolCallId", "function_call_id")
                or f"{name}:{len(pending_calls) + 1}"
            )
            if call_id in seen_calls:
                continue

            if isinstance(raw_args, str):
                pending = pending_calls.setdefault(call_id, {"name": name, "args_raw": ""})
                pending["name"] = name
                pending["args_raw"] = _combine_arg_fragment(str(pending.get("args_raw") or ""), raw_args)
                args, complete = _try_parse_tool_args(str(pending["args_raw"]))
                if not complete:
                    continue
            else:
                args = _coerce_args(raw_args)
                pending_calls[call_id] = {"name": name, "args_raw": json.dumps(args, default=str)}

            seen_calls.add(call_id)
            active_calls[call_id] = time.perf_counter()
            events.append({"type": "tool_call", "name": name, "args": args, "call_id": call_id})
            continue

        if is_result:
            name = _first_attr(content, "name", "function_name", "functionName", "tool_name", "toolName")
            raw_result = _first_attr(content, "result", "output", "value", "text", "content")
            call_id = str(
                _first_attr(content, "call_id", "callId", "id", "tool_call_id", "toolCallId", "function_call_id")
                or name
                or f"tool-result-{len(seen_results) + 1}"
            )
            _emit_pending_tool_call(
                call_id=call_id,
                pending_calls=pending_calls,
                active_calls=active_calls,
                seen_calls=seen_calls,
                events=events,
            )
            pending_name = pending_calls.get(call_id, {}).get("name")
            name = name or pending_name
            result = _coerce_result(raw_result)
            result_key = f"{call_id}:{result[:160]}"
            if result_key not in seen_results:
                seen_results.add(result_key)
                events.append({
                    "type": "tool_result",
                    "name": name,
                    "call_id": call_id,
                    "result": result,
                    "duration_ms": _duration_ms(content, active_calls.get(call_id)),
                })
            continue

        if "reason" in marker or "thinking" in marker:
            for text in _extract_reasoning_texts(content):
                events.append({"type": "thinking", "text": _truncate(text, 800)})
    return events


# ---------------------------------------------------------------------------
# Health + meta
# ---------------------------------------------------------------------------


@app.get("/healthz")
async def healthz() -> dict[str, Any]:
    """Single source of truth for "what's configured" — fed to the AgentsPage UI."""
    s = get_settings()
    ai_search_live = bool(
        os.environ.get("AZURE_SEARCH_ENDPOINT") or os.environ.get("AZURE_SEARCH_SERVICE_NAME")
    )
    return {
        "ok": True,
        "ts": time.time(),
        "databricks_live": s.databricks_live,
        "databricks_data_plane": databricks_tools.data_plane(),
        "fabric_data_agent_configured": s.fabric_data_agent_live,
        "ai_search_live": ai_search_live,
        "event_grid_live": s.event_grid_live,
        "hitl_threshold_usd": s.hitl_threshold_usd,
        "foundry_endpoint": s.foundry_endpoint,
        "foundry_model": s.foundry_model,
        "foundry_reasoning_model": s.foundry_reasoning_model,
        "policy_advisor_configured": bool(s.policy_advisor_agent_name),
        "policy_advisor_agent_name": s.policy_advisor_agent_name,
        "policy_search_index_name": s.policy_search_index_name,
        # Deep-links into the new Foundry portal (`ai.azure.com/nextgen/r/...`).
        # We expose both the high-level project pages and a per-agent dict so
        # every page in the React app can put a "Open in Foundry" button next
        # to the agent it talks to.
        "foundry_portal_url": _foundry_portal_url(),
        "foundry_agents_url": _foundry_portal_url("agents"),
        "foundry_evaluations_url": _foundry_portal_url("evaluations"),
        "foundry_traces_url": _foundry_portal_url("tracing"),
        "foundry_models_url": _foundry_portal_url("models"),
        "foundry_agent_urls": {
            "InventoryConcierge": _foundry_agent_url("inventory-concierge-hosted"),
            "AnalyticsAdvisor": _foundry_agent_url("analytics-advisor-hosted"),
            "PolicyAdvisor": _foundry_agent_url(
                s.policy_advisor_agent_name or "PolicyAdvisor"
            ),
            "inventory-concierge-hosted": _foundry_agent_url("inventory-concierge-hosted"),
            "analytics-advisor-hosted": _foundry_agent_url("analytics-advisor-hosted"),
        },
    }


# ---------------------------------------------------------------------------
# Read-only data (Ops Dashboard)
# ---------------------------------------------------------------------------


@app.get("/api/inventory")
async def inventory(scope: str = "LOC-CHI-", sku: str = "CRITICAL_EIGHT") -> dict[str, Any]:
    raw = await databricks_tools.get_inventory_snapshot.invoke(location_id=scope, sku_id=sku)
    return json.loads(_coerce_tool_text(raw))


@app.get("/api/orders")
async def orders(supplier: str = "ALL", days: int = 30) -> dict[str, Any]:
    raw = await databricks_tools.get_recent_orders.invoke(supplier=supplier, days=days)
    return json.loads(_coerce_tool_text(raw))


@app.get("/api/forecast")
async def forecast(scope: str = "LOC-CHI-", sku: str = "CRITICAL_EIGHT", days_ahead: int = 7) -> dict[str, Any]:
    raw = await databricks_tools.get_demand_forecast.invoke(
        location_id=scope, sku_id=sku, days_ahead=days_ahead
    )
    return json.loads(_coerce_tool_text(raw))


@app.get("/api/locations")
async def locations() -> dict[str, Any]:
    rows = databricks_tools._query("SELECT * FROM locations ORDER BY market, name")
    return {"row_count": len(rows), "rows": rows}


@app.get("/api/skus")
async def skus() -> dict[str, Any]:
    rows = databricks_tools._query(
        "SELECT * FROM skus ORDER BY is_critical_eight DESC, sku_id"
    )
    return {"row_count": len(rows), "rows": rows}


# ---------------------------------------------------------------------------
# Foundry evaluations — we send users to the portal (not a homegrown UI)
# ---------------------------------------------------------------------------


@app.get("/api/evaluations")
async def evaluations() -> dict[str, Any]:
    """Return a Foundry portal deep-link.

    Evaluations are first-class in the Foundry portal — score history,
    side-by-side comparison, and prompt optimization all live there. We
    don't try to reimplement that UI; instead we surface a deep-link the
    AgentsPage shows alongside each agent.
    """
    s = get_settings()
    return {
        "project_endpoint": s.foundry_endpoint,
        "portal_url": _foundry_portal_url("evaluations"),
        "evaluators": ["Groundedness", "Relevance", "Coherence", "Fluency", "IntentResolution"],
        "note": (
            "Run evaluations via `python eval/run_inventory_evals.py` and view results in the "
            "Foundry portal. See `eval/README.md` for the full procedure."
        ),
    }


# ---------------------------------------------------------------------------
# Chat (SSE) — InventoryConcierge
# ---------------------------------------------------------------------------


class ChatBody(BaseModel):
    message: str


class MemoryChatBody(BaseModel):
    message: str
    user_id: str = "maria"


class MemoryClearBody(BaseModel):
    user_id: str = "maria"


async def _proxy_hosted_chat(
    *, agent_name: str, ui_label: str, message: str
) -> StreamingResponse:
    """Proxy a chat turn to a Foundry hosted (containerized) agent.

    Used by `/api/chat` and `/api/analytics/chat` so the primary chat surfaces
    in the UI talk to the **same** hosted agent the Foundry portal sees. The
    legacy in-process variants of these agents were removed — keep the
    Foundry-portal-visible agent as the single source of truth.

    Decorates each event with the per-agent Foundry portal deep-link so the
    UI's "View in Foundry portal" links land on the right agent page.
    """

    foundry_url = _foundry_agent_url(agent_name)

    async def gen() -> AsyncIterator[str]:
        await store.log_activity(
            kind="chat", agent=ui_label, message=f"{ui_label}: {message[:120]}"
        )
        text_acc: list[str] = []
        async for event in hosted_agents_proxy.invoke_stream(agent_name, message):
            if event.get("type") == "start":
                event = {**event, "agent": ui_label, "trace_url": foundry_url}
            if event.get("type") == "chunk":
                text_acc.append(event.get("delta") or "")
            if event.get("type") == "done":
                event = {**event, "trace_url": foundry_url}
            yield _sse(event)
        await store.log_activity(
            kind="chat",
            agent=ui_label,
            message=f"{ui_label} replied ({sum(len(t) for t in text_acc)} chars)",
        )

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.post("/api/chat")
async def chat(body: ChatBody) -> StreamingResponse:
    """Proxy to the **Foundry hosted** InventoryConcierge container.

    The previous in-process ChatAgent with Python-function tools variant has
    been removed — the demo now uses the hosted (containerized) agent so the
    conversation in the UI is the same agent the Foundry portal manages, with
    its own per-agent managed identity and the Foundry-managed runtime.

    The SSE event shape is unchanged so the React `ReasoningPanel` works
    identically.
    """
    return await _proxy_hosted_chat(
        agent_name="inventory-concierge-hosted",
        ui_label="InventoryConcierge",
        message=body.message,
    )


# ---------------------------------------------------------------------------
# Chat (SSE) — AnalyticsAdvisor (Fabric Data Agent)
# ---------------------------------------------------------------------------


@app.get("/api/analytics/health")
async def analytics_health() -> dict[str, Any]:
    """Light probe so the Analytics page can show a setup banner if needed."""
    return fabric_data_agent_tools.health()


@app.post("/api/analytics/chat")
async def analytics_chat(body: ChatBody) -> StreamingResponse:
    """Proxy to the **Foundry hosted** AnalyticsAdvisor container.

    The previous in-process ChatAgent that calls a Fabric Data Agent service
    tool variant has been removed; the hosted agent uses the same Fabric Data
    Agent + AI Search tools but runs inside the Foundry data plane.
    """
    return await _proxy_hosted_chat(
        agent_name="analytics-advisor-hosted",
        ui_label="AnalyticsAdvisor",
        message=body.message,
    )


# ---------------------------------------------------------------------------
# Policy chat (SSE) + raw policy doc serving for citations
# ---------------------------------------------------------------------------


@app.get("/api/policy/docs")
async def policy_docs() -> dict[str, Any]:
    return {
        "docs": [
            {"name": name, "url": f"/api/policy/docs/{name}"}
            for name in sorted(POLICY_DOC_NAMES)
        ]
    }


@app.get("/api/policy/docs/{doc_name}")
async def policy_doc(doc_name: str) -> PlainTextResponse:
    path = _resolve_policy_doc_path(doc_name)
    try:
        content = path.read_text(encoding="utf-8")
    except OSError:
        raise HTTPException(status_code=404, detail="Policy document not found")
    return PlainTextResponse(content, media_type="text/markdown")


@app.post("/api/policy/chat")
async def policy_chat(body: ChatBody) -> StreamingResponse:
    """Foundry PromptAgent v1 with the built-in Azure AI Search tool."""
    async def gen() -> AsyncIterator[str]:
        await store.log_activity(
            kind="policy_chat",
            agent="PolicyAdvisor",
            message=f"Policy question: {body.message[:120]}",
        )
        yield _sse({
            "type": "start",
            "agent": "PolicyAdvisor",
            "trace_url": FOUNDRY_PORTAL_TRACE_URL,
        })
        try:
            result = await policy_advisor.ask_policy_advisor(body.message)
            if result.trace_url:
                yield _sse({"type": "trace", "trace_url": result.trace_url})
            # Word-stream the answer so the UI shows progressive output even
            # though the PromptAgent returns its final text in one shot.
            words = result.text.split(" ")
            for i in range(0, len(words), 18):
                yield _sse({
                    "type": "chunk",
                    "delta": " ".join(words[i:i + 18]) + (" " if i + 18 < len(words) else ""),
                })
                await asyncio.sleep(0)
            yield _sse({
                "type": "done",
                "text": result.text,
                "citations": result.citations,
                "thread_id": result.thread_id,
                "run_id": result.run_id,
                "run_status": result.run_status,
                "trace_url": result.trace_url or FOUNDRY_PORTAL_TRACE_URL,
                "source": result.source,
            })
            await store.log_activity(
                kind="policy_chat_done",
                agent="PolicyAdvisor",
                message=f"PolicyAdvisor replied ({len(result.text)} chars)",
                meta={"citations": result.citations, "thread_id": result.thread_id, "source": result.source},
            )
        except Exception as e:
            yield _sse({"type": "error", "message": str(e), "trace_url": FOUNDRY_PORTAL_TRACE_URL})

    return StreamingResponse(gen(), media_type="text/event-stream")


# ---------------------------------------------------------------------------
# Memory chat (SSE) — PersonalSupplyAssistant
# ---------------------------------------------------------------------------


@app.post("/api/memory/chat")
async def memory_chat(body: MemoryChatBody) -> StreamingResponse:
    agent = _get_personal_assistant()

    async def gen() -> AsyncIterator[str]:
        await store.log_activity(
            kind="memory_chat",
            agent="PersonalSupplyAssistant",
            message=f"Memory chat: {body.message[:120]}",
            meta={"user_id": body.user_id},
        )
        yield _sse({"type": "start", "agent": "PersonalSupplyAssistant"})
        final_text = ""
        try:
            async for event in agent.stream_chat(body.message, user_id=body.user_id):
                if event.get("type") == "done":
                    final_text = event.get("text") or ""
                yield _sse(event)
            await store.log_activity(
                kind="memory_chat_done",
                agent="PersonalSupplyAssistant",
                message=f"Memory replied ({len(final_text)} chars)",
                meta={"user_id": body.user_id},
            )
        except Exception as e:
            yield _sse({"type": "error", "message": str(e)})

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.get("/api/memory/list")
async def memory_list(user_id: str = "maria") -> dict[str, Any]:
    return {"user_id": user_id, "memories": memory_store.all_for_user(user_id)}


@app.post("/api/memory/clear")
async def memory_clear(body: MemoryClearBody) -> dict[str, Any]:
    deleted = memory_store.clear(body.user_id)
    await store.log_activity(
        kind="memory_cleared",
        agent="PersonalSupplyAssistant",
        message=f"Cleared {deleted} memories for {body.user_id}",
        meta={"user_id": body.user_id, "deleted": deleted},
    )
    return {"ok": True, "user_id": body.user_id, "deleted": deleted}


# ---------------------------------------------------------------------------
# Reorder workflow (SSE) + HITL gate
# ---------------------------------------------------------------------------


class WorkflowBody(BaseModel):
    prompt: str
    triggered_by: str | None = "chat"


@app.post("/api/workflows/reorder")
async def workflows_reorder(body: WorkflowBody) -> StreamingResponse:
    """Multi-agent workflow built with WorkflowBuilder, plus a HITL gate."""
    s = get_settings()

    async def gen() -> AsyncIterator[str]:
        await store.log_activity(
            kind="workflow_start",
            agent="SupplyOpsRouter",
            message=f"Reorder workflow started — {body.prompt[:120]}",
        )
        yield _sse({"type": "workflow_start", "prompt": body.prompt})
        try:
            async for ev in supply_ops_router.stream_reorder_plan(body.prompt):
                yield _sse(ev)
                if ev["type"] == "agent_done":
                    await store.log_activity(
                        kind="agent_done",
                        agent=ev["agent"],
                        message=f"{ev['agent']} produced {len(ev['output'])} chars",
                    )
                if ev["type"] == "workflow_done":
                    plan = ev.get("plan")
                    if plan:
                        total = float(plan.get("total_usd") or 0)
                        # HITL gate — anything over the threshold needs a human
                        # decision. The UI shows the plan + Approve/Reject.
                        needs_hitl = bool(
                            plan.get("requires_human_approval")
                            or total > s.hitl_threshold_usd
                        )
                        plan["requires_human_approval"] = needs_hitl
                        if needs_hitl:
                            approval = await store.create_approval(
                                plan=plan,
                                raw=ev.get("raw") or "",
                                triggered_by=body.triggered_by or "chat",
                            )
                            await store.log_activity(
                                kind="hitl_open",
                                agent="SupplyOpsRouter",
                                message=f"HITL approval requested for plan {plan.get('plan_id')} (${total:,.0f})",
                                meta={"approval_id": approval["approval_id"]},
                            )
                            yield _sse({
                                "type": "hitl_required",
                                "approval_id": approval["approval_id"],
                                "plan": plan,
                            })
                        else:
                            await store.log_activity(
                                kind="auto_approved",
                                agent="SupplyOpsRouter",
                                message=f"Plan {plan.get('plan_id')} (${total:,.0f}) auto-approved (under ${s.hitl_threshold_usd:,.0f})",
                            )
                            yield _sse({"type": "auto_approved", "plan": plan})
        except Exception as e:
            yield _sse({"type": "error", "message": str(e)})

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.post("/api/workflows/reorder/dispatch")
async def workflows_reorder_dispatch(body: WorkflowBody) -> dict[str, Any]:
    """Synchronous companion to /api/workflows/reorder.

    Drives the same SupplyOpsRouter (analyst → forecaster → planner) chain
    end-to-end, runs the HITL gate, and returns a single JSON payload the
    caller can describe to a user. Used by the hosted InventoryConcierge
    agent's `dispatch_reorder_workflow` tool so a chat prompt like "build
    me a reorder plan for Chicago" actually fires the multi-agent workflow
    instead of being answered conversationally from inventory data alone.

    Response shape:
        {
          "status": "auto_approved" | "hitl_pending" | "no_plan" | "error",
          "plan": {...} | null,
          "approval_id": "...",        # only if hitl_pending
          "approval_url": "https://..." # link to the Approvals page
          "hitl_threshold_usd": 20000,
          "triggered_by": "chat",
          "agent_outputs": {...},      # per-agent text summaries
          "error": "...",              # only if status == "error"
        }
    """
    s = get_settings()
    agent_outputs: dict[str, str] = {}
    plan: dict[str, Any] | None = None
    raw: str = ""

    await store.log_activity(
        kind="workflow_start",
        agent="SupplyOpsRouter",
        message=f"Reorder workflow started [dispatch] — {body.prompt[:120]}",
        meta={"triggered_by": body.triggered_by or "chat"},
    )

    try:
        async for ev in supply_ops_router.stream_reorder_plan(body.prompt):
            if ev["type"] == "agent_done":
                agent_outputs[ev["agent"]] = ev.get("output") or ""
                await store.log_activity(
                    kind="agent_done",
                    agent=ev["agent"],
                    message=f"[dispatch] {ev['agent']} produced {len(ev.get('output') or '')} chars",
                )
            elif ev["type"] == "workflow_done":
                plan = ev.get("plan")
                raw = ev.get("raw") or ""
    except Exception as exc:
        await store.log_activity(
            kind="error",
            agent="SupplyOpsRouter",
            message=f"[dispatch] workflow failed: {exc}",
        )
        return {
            "status": "error",
            "error": f"{type(exc).__name__}: {exc}",
            "triggered_by": body.triggered_by or "chat",
            "hitl_threshold_usd": s.hitl_threshold_usd,
        }

    if not plan:
        return {
            "status": "no_plan",
            "plan": None,
            "agent_outputs": agent_outputs,
            "raw_planner_output": raw,
            "triggered_by": body.triggered_by or "chat",
            "hitl_threshold_usd": s.hitl_threshold_usd,
        }

    total = float(plan.get("total_usd") or 0)
    needs_hitl = bool(plan.get("requires_human_approval") or total > s.hitl_threshold_usd)
    plan["requires_human_approval"] = needs_hitl

    if needs_hitl:
        approval = await store.create_approval(
            plan=plan, raw=raw, triggered_by=body.triggered_by or "chat"
        )
        approval_id = approval["approval_id"]
        await store.log_activity(
            kind="hitl_open",
            agent="SupplyOpsRouter",
            message=f"[dispatch] HITL approval requested for plan {plan.get('plan_id')} (${total:,.0f})",
            meta={"approval_id": approval_id, "triggered_by": body.triggered_by or "chat"},
        )
        approval_url = f"{s.frontend_url.rstrip('/')}/approvals" if s.frontend_url else "/approvals"
        return {
            "status": "hitl_pending",
            "plan": plan,
            "approval_id": approval_id,
            "approval_url": approval_url,
            "hitl_threshold_usd": s.hitl_threshold_usd,
            "triggered_by": body.triggered_by or "chat",
            "agent_outputs": agent_outputs,
        }

    await store.log_activity(
        kind="auto_approved",
        agent="SupplyOpsRouter",
        message=f"[dispatch] Plan {plan.get('plan_id')} (${total:,.0f}) auto-approved (under ${s.hitl_threshold_usd:,.0f})",
        meta={"triggered_by": body.triggered_by or "chat"},
    )
    return {
        "status": "auto_approved",
        "plan": plan,
        "hitl_threshold_usd": s.hitl_threshold_usd,
        "triggered_by": body.triggered_by or "chat",
        "agent_outputs": agent_outputs,
    }


# ---------------------------------------------------------------------------
# Approvals
# ---------------------------------------------------------------------------


@app.get("/api/approvals")
async def approvals_list(status: str | None = None) -> dict[str, Any]:
    return {"approvals": await store.list_approvals(status=status)}


@app.get("/api/approvals/{approval_id}")
async def approval_get(approval_id: str) -> dict[str, Any]:
    rec = await store.get_approval(approval_id)
    if not rec:
        raise HTTPException(404, "approval not found")
    return rec


class DecisionBody(BaseModel):
    action: str  # "approve" | "reject"
    decided_by: str | None = None
    notes: str | None = None


async def _execute_decision(approval_id: str, action: str, decided_by: str, notes: str | None) -> dict[str, Any]:
    rec = await store.get_approval(approval_id)
    if not rec:
        raise HTTPException(404, "approval not found")
    if rec["status"] != "pending":
        return rec

    placed: list[dict[str, Any]] = []
    if action == "approve":
        plan = rec.get("plan") or {}
        for line in plan.get("lines", []):
            try:
                loc_id = (line.get("location_id") or "")
                if loc_id.startswith("LOC-"):
                    parts = loc_id.split("-")
                    dest_dc = f"DC-{parts[1]}" if len(parts) > 1 else "DC-CHI"
                else:
                    dest_dc = "DC-CHI"
                resp = await supplier_tools.place_supplier_order.invoke(
                    sku_id=line.get("sku_id"),
                    qty_cases=int(line.get("qty_cases") or 0),
                    destination_dc=dest_dc,
                    rush=bool(line.get("rush")),
                    approved_by=decided_by,
                )
                placed.append(json.loads(resp))
            except Exception as e:
                placed.append({"sku_id": line.get("sku_id"), "ok": False, "error": str(e)})

    rec = await store.decide_approval(
        approval_id, action=action, decided_by=decided_by, notes=notes, placed_orders=placed
    )
    await store.log_activity(
        kind=f"hitl_{rec['status']}",
        agent="SupplyOpsRouter",
        message=f"Plan {rec['plan'].get('plan_id')} {rec['status']} by {decided_by}",
        meta={"approval_id": approval_id, "placed_orders": placed},
    )
    return rec


@app.post("/api/approvals/{approval_id}/decision")
async def approval_decide(approval_id: str, body: DecisionBody) -> dict[str, Any]:
    return await _execute_decision(
        approval_id, body.action, body.decided_by or "demo-user", body.notes
    )


@app.get("/approvals/{approval_id}/decision")
async def approval_decide_get(
    approval_id: str, action: str = "approve", decided_by: str = "external-user"
) -> JSONResponse:
    """GET path so external link buttons (email, ticketing system) work without auth."""
    rec = await _execute_decision(approval_id, action, decided_by, "via external link")
    return JSONResponse({
        "ok": True,
        "approval_id": approval_id,
        "status": rec["status"],
        "decided_by": rec["decided_by"],
        "placed_orders_count": len(rec.get("placed_orders") or []),
    })


# ---------------------------------------------------------------------------
# IoT events (Logic App / Event Grid → here, or local simulator)
# ---------------------------------------------------------------------------


class IoTEventBody(BaseModel):
    location_id: str
    sku_id: str
    on_hand_units: float | None = None
    safety_stock_units: float | None = None
    sensor_id: str | None = None
    severity: str | None = "LOW"
    note: str | None = None


@app.post("/api/events/iot")
async def events_iot(body: IoTEventBody, request: Request) -> dict[str, Any]:
    """Process-triggered workflow entry point.

    Real deployments point an Event Grid system topic at this URL so an
    Azure IoT Hub / Logic App alert wakes up the reorder workflow with
    zero manual interaction.
    """
    alert = body.model_dump()
    alert["received_ts"] = time.time()
    await store.log_iot_alert(alert)

    prompt = (
        f"IoT bin-weight alert at {body.location_id} for SKU {body.sku_id} "
        f"(severity={body.severity}). On-hand={body.on_hand_units}, "
        f"safety_stock={body.safety_stock_units}. "
        "Build a reorder plan that covers this location plus any peers in the same market with corroborating shortfalls."
    )
    workflow_id = f"WF-{int(time.time())}"
    await store.log_activity(
        kind="iot_alert",
        agent="EventGrid",
        message=f"IoT alert at {body.location_id} / {body.sku_id} (severity={body.severity})",
        meta={"workflow_id": workflow_id},
    )

    asyncio.create_task(_run_iot_triggered_workflow(prompt, workflow_id))

    return {
        "accepted": True,
        "alert_id": alert.get("alert_id") or "pending",
        "workflow_id": workflow_id,
    }


async def _run_iot_triggered_workflow(prompt: str, workflow_id: str) -> None:
    """Background workflow run for an IoT-triggered reorder."""
    s = get_settings()
    plan = None
    raw = ""
    try:
        async for ev in supply_ops_router.stream_reorder_plan(prompt):
            if ev["type"] == "agent_done":
                await store.log_activity(
                    kind="agent_done",
                    agent=ev["agent"],
                    message=f"[IoT-triggered] {ev['agent']} done ({len(ev['output'])} chars)",
                    meta={"workflow_id": workflow_id},
                )
            if ev["type"] == "workflow_done":
                plan = ev.get("plan")
                raw = ev.get("raw") or ""
        if plan:
            total = float(plan.get("total_usd") or 0)
            needs_hitl = bool(
                plan.get("requires_human_approval") or total > s.hitl_threshold_usd
            )
            plan["requires_human_approval"] = needs_hitl
            if needs_hitl:
                approval = await store.create_approval(
                    plan=plan, raw=raw, triggered_by="iot"
                )
                await store.log_activity(
                    kind="hitl_open",
                    agent="SupplyOpsRouter",
                    message=f"[IoT] HITL needed for {plan.get('plan_id')} (${total:,.0f})",
                    meta={"approval_id": approval["approval_id"], "workflow_id": workflow_id},
                )
            else:
                await store.log_activity(
                    kind="auto_approved",
                    agent="SupplyOpsRouter",
                    message=f"[IoT] Plan {plan.get('plan_id')} auto-approved (${total:,.0f})",
                    meta={"workflow_id": workflow_id},
                )
    except Exception as e:
        await store.log_activity(
            kind="error",
            agent="SupplyOpsRouter",
            message=f"[IoT] workflow failed: {e}",
            meta={"workflow_id": workflow_id},
        )


@app.post("/api/events/iot/simulate")
async def events_iot_simulate() -> dict[str, Any]:
    """One-button trigger that posts a believable LOW alert at the hero location.

    Useful for the workflow page demo when no real IoT hub is wired up.
    """
    body = IoTEventBody(
        location_id="LOC-CHI-4521",
        sku_id="BEEF-10-1",
        on_hand_units=799,
        safety_stock_units=6400,
        sensor_id="BIN-WEIGHT-04521-BEEF-10-1",
        severity="LOW",
        note="Bin weight dropped 47% in last 6 hours — high-traffic weekend lift",
    )
    req = Request(scope={"type": "http", "headers": []})
    return await events_iot(body, req)


# ---------------------------------------------------------------------------
# Agent activity / IoT alert feeds
# ---------------------------------------------------------------------------


@app.get("/api/agents/activity")
async def agents_activity(limit: int = 50) -> dict[str, Any]:
    return {"activity": await store.recent_activity(limit=limit)}


@app.get("/api/iot/alerts")
async def iot_alerts(limit: int = 50) -> dict[str, Any]:
    return {"alerts": await store.recent_alerts(limit=limit)}


@app.get("/api/agents/status")
async def agents_status() -> dict[str, Any]:
    """Single source of truth for the agent catalog.

    One row per *logical* agent. Most agents are surfaced as their Foundry
    hosted / PromptAgent form (Foundry owns the runtime, identity, traces,
    and versioning). A subset stays in-process inside the FastAPI backend
    on purpose — they need to work directly with application code (share
    the DB session, persist into the app's own memory store, route HITL
    decisions through the app's REST surface, stream rich per-step events
    over the same client connection). The `runtime_note` on those entries
    explains the WHY so the UI can render a non-apologetic "this runs in
    your app for a reason" explainer card.
    """
    s = get_settings()
    return {
        "agents": [
            {
                "name": "InventoryConcierge",
                "agent_name": "inventory-concierge-hosted",
                "kind": "Foundry hosted (containerized) agent",
                "pattern": "Hosted container + Databricks SQL + AI Search + workflow dispatch",
                "tools": [
                    "databricks_tools (in-container)",
                    "ai_search_tools (in-container)",
                    "dispatch_reorder_workflow (callback → in-process SupplyOpsRouter)",
                ],
                "model": s.foundry_model,
                "used_by": ["ChatPage", "AgentsPage (control plane)"],
                "foundry_url": _foundry_agent_url("inventory-concierge-hosted"),
            },
            {
                "name": "AnalyticsAdvisor",
                "agent_name": "analytics-advisor-hosted",
                "kind": "Foundry hosted (containerized) agent",
                "pattern": "Hosted container + Fabric Data Agent",
                "tools": ["ai_search_tools (in-container)", "fabric_data_agent (optional)"],
                "model": s.foundry_model,
                "fabric_data_agent_configured": s.fabric_data_agent_live,
                "used_by": ["AnalyticsPage", "AgentsPage (control plane)"],
                "foundry_url": _foundry_agent_url("analytics-advisor-hosted"),
            },
            {
                "name": "PolicyAdvisor",
                "kind": "Foundry PromptAgent v1",
                "pattern": "PromptAgent + built-in AI Search tool",
                "tools": ["azure-ai-search (built-in)"],
                "agent_name": s.policy_advisor_agent_name,
                "configured": bool(s.policy_advisor_agent_name),
                "used_by": ["PolicyPage"],
                "foundry_url": _foundry_agent_url(s.policy_advisor_agent_name or "PolicyAdvisor"),
            },
            {
                "name": "PersonalSupplyAssistant",
                "kind": "in-process ChatAgent + memory store",
                "pattern": "In-process ChatAgent + long-term memory",
                "tools": ["databricks_tools", "ai_search_tools", "supplier_tools"],
                "model": s.foundry_model,
                "used_by": ["MemoryPage"],
                "runtime_note": (
                    "Embedded in-process so it can read and write the same per-user "
                    "memory store the rest of the app uses — durable preferences, facts, "
                    "and recurring report defaults stay in the application's own SQLite "
                    "store alongside the orders and approvals tables."
                ),
            },
            {
                "name": "SupplyOpsRouter",
                "kind": "in-process Agent Framework WorkflowBuilder",
                "pattern": "In-process multi-agent workflow + HITL gate",
                "nodes": ["InventoryAnalyst", "DemandForecaster", "ProcurementPlanner"],
                "used_by": [
                    "WorkflowPage",
                    "IoT-triggered automation",
                    "InventoryConcierge dispatch_reorder_workflow callback",
                ],
                "runtime_note": (
                    "Embedded in-process so it can stream per-agent events back to the "
                    "React UI on the same SSE connection, share the FastAPI DB session, "
                    "and route plans through the app's own approvals queue — letting it "
                    "pause mid-flow on the HITL gate and then resume into the same "
                    "supplier-orders code path the rest of the app uses."
                ),
            },
        ]
    }


# ---------------------------------------------------------------------------
# Foundry hosted (containerized) agents
# ---------------------------------------------------------------------------


@app.get("/api/hosted/agents")
async def hosted_agents_list() -> dict[str, Any]:
    """Return the static catalog merged with live Foundry status (version, MIs, image).

    The UI uses this both for the agent picker and to detect "not deployed yet"
    so it can show a helpful banner instead of a cryptic 404.
    """
    rows = await hosted_agents_proxy.list_status()
    # Decorate each row with a deep-link into the new Foundry portal so the
    # UI can show an "Open in Foundry" button per agent.
    for row in rows:
        row["foundry_url"] = _foundry_agent_url(row.get("name"))
    return {"agents": rows}


@app.post("/api/hosted/{agent_name}/chat")
async def hosted_agent_chat(agent_name: str, body: ChatBody) -> StreamingResponse:
    """Invoke a Foundry hosted agent and stream SSE events to the UI.

    Proxies through the project's data-plane Responses endpoint with the
    backend's managed identity, then translates the single JSON output into
    the same SSE event shape (`tool_call` / `tool_result` / `chunk` / `done`)
    that the in-process agents emit, so the React `ReasoningPanel` works
    unchanged across all six patterns.
    """

    async def gen() -> AsyncIterator[str]:
        await store.log_activity(
            kind="chat",
            agent=agent_name,
            message=f"Hosted: {body.message[:120]}",
        )
        text_acc: list[str] = []
        async for event in hosted_agents_proxy.invoke_stream(agent_name, body.message):
            if event.get("type") == "chunk":
                text_acc.append(event.get("delta") or "")
            yield _sse(event)
        await store.log_activity(
            kind="chat",
            agent=agent_name,
            message=f"Hosted replied ({sum(len(t) for t in text_acc)} chars)",
        )

    return StreamingResponse(gen(), media_type="text/event-stream")

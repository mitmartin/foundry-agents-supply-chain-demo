"""OpenAPI router exposing in-process tools to Foundry PromptAgents.

These endpoints are mounted at `/agent-tools/*` and exposed to the
Foundry PromptAgents through an `OpenApiTool` registration
(see `prompt_agents/`). They are intentionally **separate** from the
React-frontend endpoints in `main.py`:

* Stable, narrow shape (single-purpose JSON in / out)
* No hyphenated paths, no auth; `operationId` values are model-friendly
  snake_case so the LLM picks them confidently from the tool list
* Each endpoint maps 1:1 to an `agent_framework` tool used by the
  in-process agents — same tool, same data, just exposed via REST so
  the Foundry PromptAgent can call it from the Foundry portal
  Playground or from any other Foundry-orchestrated context.

Why this exists
---------------
We want **one canonical implementation** behind both surfaces:

* In-process agents (FastAPI `/api/chat` → `inventory_concierge.py`)
  call the Python tools directly.
* PromptAgents in the Foundry portal call the same logic over HTTPS
  via `OpenApiTool(spec=…/openapi.json)`.

Both paths land on identical code paths, so the demo story
"this is one agent, two surfaces" stays honest.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from backend.tools import ai_search_tools, databricks_tools, fabric_data_agent_tools, supplier_tools

router = APIRouter(prefix="/agent-tools", tags=["agent-tools"])


def _tool_text(value: Any) -> str:
    """Coerce an `agent_framework` tool result into a JSON string.

    Tool functions return strings, but `tool.invoke(...)` may return a
    `ToolResult` envelope or MCP-style content blocks
    (`[{"type": "text", "text": "..."}, ...]`) depending on the framework
    version. This helper normalizes all shapes so the routes below can
    `json.loads()` safely.
    """
    if isinstance(value, str):
        return value
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")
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
    return json.dumps(value, default=str)


# ----------------------------------------------------------------------------
# Operational data — Databricks (or local DuckDB fallback)
# ----------------------------------------------------------------------------


@router.get(
    "/inventory_snapshot",
    operation_id="get_inventory_snapshot",
    summary="Current inventory levels (Databricks)",
    description=(
        "Returns current on-hand units per (location, SKU) from the Databricks "
        "operational schema. `location_id` may be a full ID like 'LOC-CHI-4521' "
        "or a market prefix like 'LOC-CHI-' (trailing dash). `sku_id` may be a "
        "single SKU or 'CRITICAL_EIGHT' for the bundle of high-velocity SKUs."
    ),
)
async def inventory_snapshot(
    location_id: str = "LOC-CHI-",
    sku_id: str = "CRITICAL_EIGHT",
    hours_lookback: int = 24,
) -> dict[str, Any]:
    raw = await databricks_tools.get_inventory_snapshot.invoke(
        location_id=location_id, sku_id=sku_id, hours_lookback=hours_lookback
    )
    return json.loads(_tool_text(raw))


@router.get(
    "/demand_forecast",
    operation_id="get_demand_forecast",
    summary="Forecast demand (Databricks)",
)
async def demand_forecast(
    location_id: str = "LOC-CHI-",
    sku_id: str = "CRITICAL_EIGHT",
    days_ahead: int = 7,
) -> dict[str, Any]:
    raw = await databricks_tools.get_demand_forecast.invoke(
        location_id=location_id, sku_id=sku_id, days_ahead=days_ahead
    )
    return json.loads(_tool_text(raw))


@router.get(
    "/recent_orders",
    operation_id="get_recent_orders",
    summary="Recent supplier purchase orders (Databricks)",
)
async def recent_orders(supplier: str = "ALL", days: int = 30) -> dict[str, Any]:
    raw = await databricks_tools.get_recent_orders.invoke(supplier=supplier, days=days)
    return json.loads(_tool_text(raw))


@router.get(
    "/iot_readings",
    operation_id="get_iot_readings",
    summary="Recent IoT sensor readings (Databricks)",
)
async def iot_readings(location_id: str = "ALL", hours: int = 6) -> dict[str, Any]:
    raw = await databricks_tools.get_iot_readings.invoke(
        location_id=location_id, hours=hours
    )
    return json.loads(_tool_text(raw))


# ----------------------------------------------------------------------------
# Analytics — Fabric Data Agent
# ----------------------------------------------------------------------------


class AnalyticsQuestion(BaseModel):
    question: str = Field(..., description="Natural-language analytics question")


@router.post(
    "/analytics_query",
    operation_id="query_analytics",
    summary="Ask the Fabric Data Agent a natural-language analytics question",
    description=(
        "Forwards the question to the Fabric Data Agent. Returns a JSON "
        "envelope with `ok`, `answer`, and `thread_id`. Requires "
        "FABRIC_WORKSPACE_ID and FABRIC_DATA_AGENT_ID to be set — see "
        "FABRIC_DATA_AGENT_SETUP.md."
    ),
)
async def analytics_query(body: AnalyticsQuestion) -> dict[str, Any]:
    raw = await fabric_data_agent_tools.query_analytics.invoke(question=body.question)
    return json.loads(_tool_text(raw))


# ----------------------------------------------------------------------------
# Knowledge — Azure AI Search (or local markdown fallback)
# ----------------------------------------------------------------------------


@router.get(
    "/search_knowledge",
    operation_id="search_knowledge",
    summary="Search the policy + ops knowledge corpus (Azure AI Search)",
    description=(
        "Search Contoso Logistics' curated knowledge base — supplier SLAs, "
        "customer specs, recall procedures, ops handbook, seasonal playbooks."
    ),
)
async def search_knowledge(query: str, top_k: int = 4) -> dict[str, Any]:
    raw = await ai_search_tools.search_knowledge.invoke(query=query, top_k=top_k)
    return json.loads(_tool_text(raw))


# ----------------------------------------------------------------------------
# Supplier — quote (read) + place (write)
# ----------------------------------------------------------------------------


class SupplierQuoteRequest(BaseModel):
    sku_id: str = Field(..., description="SKU to quote, e.g. 'BEEF-10-1'")
    qty_cases: int = Field(..., ge=1, description="Quantity in cases")
    rush: bool = Field(False, description="True for rush / expedited delivery")


@router.post(
    "/supplier_quote",
    operation_id="get_supplier_quote",
    summary="Get a supplier quote (price + ETA)",
)
async def supplier_quote(body: SupplierQuoteRequest) -> dict[str, Any]:
    raw = await supplier_tools.get_supplier_quote.invoke(
        sku_id=body.sku_id, qty_cases=body.qty_cases, rush=body.rush
    )
    return json.loads(_tool_text(raw))

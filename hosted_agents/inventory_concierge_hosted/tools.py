"""Tools for the InventoryConcierge hosted agent.

This is the **standalone, hosted-runtime equivalent** of the same tools
defined in `backend/tools/databricks_tools.py` and
`backend/tools/ai_search_tools.py`. The shape is identical (same
`@tool`-decorated callables, same SQL templates, same return contract)
but adapted for the Foundry hosted runtime:

* No DuckDB fallback — hosted agents always run in the cloud, so we
  bake-in the Databricks REST path and make it required.
* No `backend.config.Settings` import — settings come straight from
  `os.environ` so the container has no dependency on the rest of the
  repo.
* No file-system scan for local Markdown — search always goes through
  Azure AI Search (the hosted runtime never has the `knowledge/*.md`
  files mounted).

Customers comparing this folder to the in-process version should see
that the *agent definition shape* is the same (two `@tool` callables on
both sides), only the deployment story differs.
"""

from __future__ import annotations

import functools
import json
import logging
import os
import re
import time
import traceback
from functools import lru_cache
from typing import Annotated, Any

import requests
from agent_framework import tool
from azure.identity import DefaultAzureCredential
from pydantic import Field

_LOGGER = logging.getLogger("inventory_concierge_hosted.tools")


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
# Auth helpers — single shared credential for both Databricks + AI Search.
# ----------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _credential() -> DefaultAzureCredential:
    """Return a cached `DefaultAzureCredential`.

    Inside Foundry's hosted-agent runtime this resolves to the per-agent
    Managed Identity that Foundry minted when the agent was created.
    Locally (during development) it falls through to the Azure CLI.
    """
    return DefaultAzureCredential(exclude_interactive_browser_credential=True)


# Azure Databricks resource ID — same in every tenant.
# Tokens minted for this audience are accepted by the Databricks REST API.
_AZURE_DATABRICKS_RESOURCE_ID = "2ff814a6-3304-4ab8-85cb-cd0e6f879c1d"


def _databricks_bearer() -> str:
    """Mint an Entra ID bearer token for the Databricks REST API.

    Auth strategy:
    1. `DATABRICKS_TOKEN` (PAT) if explicitly set — convenient for local
       development against a workspace that doesn't have your dev MI
       added yet.
    2. Otherwise, an Entra ID access token from the per-agent MI. The MI
       must be added as a Databricks workspace user with appropriate
       Unity Catalog grants (the deploy hook `scripts/postdeploy.ps1`
       handles that for you when it creates the hosted agent).
    """
    pat = os.environ.get("DATABRICKS_TOKEN")
    if pat:
        return f"Bearer {pat}"
    token = _credential().get_token(f"{_AZURE_DATABRICKS_RESOURCE_ID}/.default")
    return f"Bearer {token.token}"


# ----------------------------------------------------------------------------
# Databricks Statement Execution REST client
# (https://docs.databricks.com/api/workspace/statementexecution)
# ----------------------------------------------------------------------------


def _databricks_query(sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    """Run a parameterized SQL statement against the configured warehouse.

    Translates DB-API style `?` placeholders into Databricks named
    `:p0`, `:p1`, ... parameters, then polls the Statement Execution API
    until the statement succeeds or times out at 90 seconds.
    """
    host = os.environ["DATABRICKS_HOST"].removeprefix("https://").removeprefix("http://").rstrip("/")
    warehouse_id = os.environ["DATABRICKS_WAREHOUSE_ID"]
    catalog = os.environ.get("DATABRICKS_CATALOG", "contoso_logistics")
    schema = os.environ.get("DATABRICKS_SCHEMA", "operational")

    statement, statement_params = _rewrite_params(sql, params)

    payload: dict[str, Any] = {
        "warehouse_id": warehouse_id,
        "statement": statement,
        "wait_timeout": "30s",
        "on_wait_timeout": "CONTINUE",
        "catalog": catalog,
        "schema": schema,
    }
    if statement_params:
        payload["parameters"] = statement_params

    base_url = f"https://{host}/api/2.0/sql/statements"
    headers = {
        "Authorization": _databricks_bearer(),
        "Content-Type": "application/json",
    }

    response = requests.post(base_url, json=payload, headers=headers, timeout=60)
    if response.status_code != 200:
        raise RuntimeError(
            f"Databricks query failed: HTTP {response.status_code} {response.text}"
        )

    data = response.json()
    statement_id = data.get("statement_id")
    state = data.get("status", {}).get("state")
    deadline = time.time() + 90
    while state in {"PENDING", "RUNNING"} and statement_id and time.time() < deadline:
        time.sleep(0.5)
        poll = requests.get(f"{base_url}/{statement_id}", headers=headers, timeout=30)
        if poll.status_code != 200:
            raise RuntimeError(
                f"Databricks query poll failed: HTTP {poll.status_code} {poll.text}"
            )
        data = poll.json()
        state = data.get("status", {}).get("state")

    if state != "SUCCEEDED":
        msg = data.get("status", {}).get("error", {}).get("message", state)
        raise RuntimeError(f"Databricks query did not succeed (state={state}): {msg}")

    manifest = data.get("manifest", {})
    columns = [c["name"] for c in manifest.get("schema", {}).get("columns", [])]
    rows: list[list[Any]] = data.get("result", {}).get("data_array") or []
    return [dict(zip(columns, row)) for row in rows]


def _rewrite_params(sql: str, params: tuple[Any, ...]) -> tuple[str, list[dict[str, str]]]:
    """Rewrite `?` markers as `:pN` and build the API parameters payload."""
    if not params:
        return sql, []
    index = 0

    def next_marker(_: re.Match[str]) -> str:
        nonlocal index
        marker = f":p{index}"
        index += 1
        return marker

    statement = re.sub(r"\?", next_marker, sql, count=len(params))
    if index != len(params):
        raise RuntimeError(
            f"Databricks parameter mismatch: {index} markers for {len(params)} values"
        )
    api_params: list[dict[str, str]] = []
    for i, value in enumerate(params):
        if isinstance(value, bool):
            param_type = "BOOLEAN"
        elif isinstance(value, int):
            param_type = "INT"
        elif isinstance(value, float):
            param_type = "DOUBLE"
        else:
            param_type = "STRING"
        api_params.append({"name": f"p{i}", "value": str(value), "type": param_type})
    return statement, api_params


# ----------------------------------------------------------------------------
# Critical Eight SKU expansion helper
# ----------------------------------------------------------------------------


# Identical list to the one in `backend/tools/databricks_tools.py`. When
# the user (or model) asks about the "Critical Eight", we expand the
# sentinel string to this concrete SKU list.
CRITICAL_EIGHT_SKUS = (
    "BEEF-10-1",
    "BEEF-4-1",
    "BUN-TRIPLE",
    "BUN-REG",
    "CHIX-MCC",
    "CHIX-NUG",
    "CUP-COLD-16",
    "FRY-SHOE",
)


# Natural-language -> SKU ID alias map. The LLM sometimes calls the tool
# with `sku_filter="beef patties"` instead of `BEEF-10-1`; without this
# mapping the WHERE clause becomes `sku_id = 'beef patties'` and we get
# zero rows even though Databricks has the data. Each value is a comma-
# separated list of SKU IDs (so "buns" expands to both bun variants).
_NL_SKU_ALIASES: dict[str, str] = {
    "beef": "BEEF-10-1,BEEF-4-1",
    "beef patty": "BEEF-10-1,BEEF-4-1",
    "beef patties": "BEEF-10-1,BEEF-4-1",
    "10-1 beef": "BEEF-10-1",
    "4-1 beef": "BEEF-4-1",
    "10:1 beef": "BEEF-10-1",
    "4:1 beef": "BEEF-4-1",
    "patty": "BEEF-10-1,BEEF-4-1",
    "patties": "BEEF-10-1,BEEF-4-1",
    "bun": "BUN-REG,BUN-TRIPLE",
    "buns": "BUN-REG,BUN-TRIPLE",
    "regular bun": "BUN-REG",
    "regular buns": "BUN-REG",
    "big mac bun": "BUN-TRIPLE",
    "big mac buns": "BUN-TRIPLE",
    "chicken nugget": "CHIX-NUG",
    "chicken nuggets": "CHIX-NUG",
    "nugget": "CHIX-NUG",
    "nuggets": "CHIX-NUG",
    "mcchicken": "CHIX-MCC",
    "chicken patty": "CHIX-MCC",
    "fry": "FRY-SHOE",
    "fries": "FRY-SHOE",
    "shoestring fries": "FRY-SHOE",
    "shoestring fry": "FRY-SHOE",
    "cup": "CUP-COLD-16",
    "cups": "CUP-COLD-16",
    "cold cup": "CUP-COLD-16",
    "cold cups": "CUP-COLD-16",
    "16oz cup": "CUP-COLD-16",
    "napkin": "NAPKIN",
    "napkins": "NAPKIN",
    "lettuce": "LETTUCE",
    "hash brown": "HASH-BROWN",
    "hash browns": "HASH-BROWN",
}


def _expand_skus(sku_filter: str | None) -> tuple[str, ...]:
    """Expand `sku_filter` into concrete SKU IDs the WHERE clause can use.

    Resolution order (each rule, in turn, returns if it matches):
      1. Empty / None / "ALL"               -> () (no filter)
      2. "CRITICAL_EIGHT"                   -> the watchlist tuple
      3. Looks like a real SKU pattern       -> use as-is, comma-split
         (uppercase letters/digits/dashes only)
      4. Natural-language exact alias       -> mapped SKU IDs
      5. Natural-language substring alias    -> union of all matched SKU IDs
      6. Fallback                           -> pass through (may return 0 rows)

    The substring rule is the safety net for prompts like
    "beef-patty exposure" where the model passes "beef patties" or
    "beef-patty" verbatim.
    """
    if not sku_filter:
        return ()
    sf = sku_filter.strip()
    sf_upper = sf.upper()
    if sf_upper in ("ALL", ""):
        return ()
    if sf_upper == "CRITICAL_EIGHT":
        return CRITICAL_EIGHT_SKUS
    parts = [p.strip() for p in sf.split(",") if p.strip()]
    # SKU-ID pattern: BEEF-10-1, BUN-REG, CHIX-MCC, etc. — uppercase only.
    if all(re.match(r"^[A-Z0-9][A-Z0-9-]*$", p) for p in parts):
        return tuple(parts)
    # Natural-language: try exact match first, then substring.
    sf_lower = sf.lower()
    if sf_lower in _NL_SKU_ALIASES:
        return tuple(_NL_SKU_ALIASES[sf_lower].split(","))
    matched: set[str] = set()
    for alias, sku_csv in _NL_SKU_ALIASES.items():
        if alias in sf_lower:
            matched.update(sku_csv.split(","))
    if matched:
        return tuple(sorted(matched))
    # Last resort: pass through unchanged so the SQL still runs (and the
    # surfaced error/empty-row response gives the model a hint to retry).
    return tuple(parts)


# ----------------------------------------------------------------------------
# Agent-facing tools
# ----------------------------------------------------------------------------


@tool(approval_mode="never_require")
@_surface_errors
def get_inventory_snapshot(
    location_prefix: Annotated[
        str,
        Field(
            description=(
                "Location ID or prefix to filter on. Use a single location ID "
                "(`LOC-CHI-1`) for one DC, or a metro prefix with a trailing "
                "dash (`LOC-CHI-`) to cover every DC in that metro. Empty string "
                "returns all locations."
            )
        ),
    ] = "",
    sku_filter: Annotated[
        str,
        Field(
            description=(
                "Comma-separated SKU IDs, or the literal string `CRITICAL_EIGHT` "
                "to query the Critical Eight watchlist. Empty string returns all SKUs."
            )
        ),
    ] = "",
) -> str:
    """Current on-hand units vs safety stock per (location, SKU).

    Returns JSON with `rows` ordered by deficit (most under safety stock
    first) so the model can call out the riskiest positions immediately.
    """
    skus = _expand_skus(sku_filter)
    where = []
    params: list[Any] = []
    if location_prefix:
        if location_prefix.endswith("-"):
            where.append("location_id LIKE ?")
            params.append(f"{location_prefix}%")
        else:
            where.append("location_id = ?")
            params.append(location_prefix)
    if skus:
        placeholders = ",".join("?" for _ in skus)
        where.append(f"sku_id IN ({placeholders})")
        params.extend(skus)
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    # inventory_history is a time-series table — we want the *latest* row per
    # (location, sku). Use a CTE to find the max ts per pair and join back.
    sql = f"""
        WITH latest AS (
            SELECT location_id, sku_id, MAX(ts) AS max_ts
            FROM inventory_history
            {where_sql}
            GROUP BY location_id, sku_id
        )
        SELECT ih.location_id, ih.sku_id, ih.on_hand_units, ih.safety_stock_units,
               (ih.on_hand_units - ih.safety_stock_units) AS surplus_units,
               ih.ts AS as_of_ts
        FROM inventory_history ih
        JOIN latest l
          ON l.location_id = ih.location_id
         AND l.sku_id = ih.sku_id
         AND l.max_ts = ih.ts
        ORDER BY surplus_units ASC
        LIMIT 200
    """
    # The CTE inlines ? placeholders inside the WHERE clause, so we pass the
    # params once for the CTE; the outer SELECT has no placeholders.
    rows = _databricks_query(sql, tuple(params))
    return json.dumps({"rows": rows, "row_count": len(rows)}, default=str, indent=2)


@tool(approval_mode="never_require")
@_surface_errors
def get_iot_readings(
    location_prefix: Annotated[
        str, Field(description="Location ID or `LOC-XXX-` prefix. Empty = all locations.")
    ] = "",
    minutes: Annotated[
        int, Field(description="Lookback window in minutes (default 240).")
    ] = 240,
) -> str:
    """Recent IoT cooler-temperature + bin-weight readings with alert flags.

    Returns JSON `{rows: [...], row_count}`. Rows include `alert` booleans
    so the model can summarize anomalies directly.
    """
    # iot_readings columns: ts, location_id, sensor_id, sensor_type, sku_id,
    # value, unit, alert.
    #
    # Two Databricks-specific gotchas this query has to handle:
    #   1) Databricks rejects parameter markers inside an INTERVAL clause
    #      ("UNEXPECTED_USE_OF_PARAMETER_MARKER") -- the integer must be
    #      inlined as a literal. `int(minutes)` is trusted (it's typed),
    #      so this is safe.
    #   2) The synthetic demo data has fixed timestamps from when the
    #      seed was generated, so anchoring the lookback to
    #      `current_timestamp()` would always return zero rows. Anchor to
    #      `(SELECT MAX(ts) FROM iot_readings)` so the same query keeps
    #      returning data months after the seed was loaded.
    minutes_lit = int(minutes)
    where = [f"ts >= (SELECT MAX(ts) FROM iot_readings) - INTERVAL {minutes_lit} MINUTES"]
    params: list[Any] = []
    if location_prefix:
        if location_prefix.endswith("-"):
            where.append("location_id LIKE ?")
            params.append(f"{location_prefix}%")
        else:
            where.append("location_id = ?")
            params.append(location_prefix)
    sql = f"""
        SELECT location_id, sensor_id, sensor_type, ts AS reading_ts,
               value, unit, alert
        FROM iot_readings
        WHERE {' AND '.join(where)}
        ORDER BY ts DESC
        LIMIT 200
    """
    rows = _databricks_query(sql, tuple(params))
    return json.dumps({"rows": rows, "row_count": len(rows)}, default=str, indent=2)


@tool(approval_mode="never_require")
@_surface_errors
def get_recent_orders(
    days: Annotated[
        int, Field(description="Lookback window in days (default 14).")
    ] = 14,
) -> str:
    """Supplier purchase orders placed in the last N days, newest first."""
    # Same Databricks INTERVAL-marker + stale-anchor pitfalls as
    # get_iot_readings -- inline the int and anchor on MAX(ordered_ts).
    days_lit = int(days)
    sql = f"""
        SELECT po_id AS order_id, sku_id, supplier AS supplier_id,
               destination_dc AS location_id,
               qty_cases AS order_units, status,
               ordered_ts AS placed_ts,
               expected_delivery_ts AS eta_ts
        FROM supplier_orders
        WHERE ordered_ts >= (SELECT MAX(ordered_ts) FROM supplier_orders) - INTERVAL {days_lit} DAYS
        ORDER BY ordered_ts DESC
        LIMIT 200
    """
    rows = _databricks_query(sql)
    return json.dumps({"rows": rows, "row_count": len(rows)}, default=str, indent=2)


@tool(approval_mode="never_require")
@_surface_errors
def get_demand_forecast(
    location_prefix: Annotated[
        str, Field(description="Location ID or prefix. Empty = all locations.")
    ] = "",
    sku_filter: Annotated[
        str,
        Field(
            description=(
                "Comma-separated SKU IDs, or `CRITICAL_EIGHT`. Empty = all SKUs."
            )
        ),
    ] = "",
) -> str:
    """Forecasted unit demand per (location, SKU) for the next 7 days."""
    skus = _expand_skus(sku_filter)
    where = []
    params: list[Any] = []
    if location_prefix:
        if location_prefix.endswith("-"):
            where.append("location_id LIKE ?")
            params.append(f"{location_prefix}%")
        else:
            where.append("location_id = ?")
            params.append(location_prefix)
    if skus:
        placeholders = ",".join("?" for _ in skus)
        where.append(f"sku_id IN ({placeholders})")
        params.extend(skus)
    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    # demand_forecast columns: forecast_ts (timestamp), location_id, sku_id,
    # forecast_units, confidence, model_version. We expose `forecast_date` as
    # a calendar-day projection on top of forecast_ts so callers don't worry
    # about hour granularity.
    sql = f"""
        SELECT location_id, sku_id, CAST(forecast_ts AS DATE) AS forecast_date,
               forecast_units
        FROM demand_forecast
        {where_sql}
        ORDER BY forecast_date ASC, location_id ASC, sku_id ASC
        LIMIT 400
    """
    rows = _databricks_query(sql, tuple(params))
    return json.dumps({"rows": rows, "row_count": len(rows)}, default=str, indent=2)


# ----------------------------------------------------------------------------
# Azure AI Search — the same `search_knowledge` tool the in-process
# variant exposes, but reading config straight from os.environ.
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
    """Search Contoso's policy + SOP corpus and return ranked passages.

    Returns JSON `{ query, results: [{doc, heading, content, score}, ...] }`.
    Citations include `doc` so the calling UI can deep-link back to the
    source markdown in the repo.
    """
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


TOOLS = [
    get_inventory_snapshot,
    get_iot_readings,
    get_recent_orders,
    get_demand_forecast,
    search_knowledge,
    # Action tool — see definition below.
    # (Actually appended after dispatch_reorder_workflow is defined.)
]


# ----------------------------------------------------------------------------
# Action tool — calls back to the FastAPI backend's SupplyOpsRouter so a
# user-facing chat prompt like "Build me a reorder plan for Chicago" can
# actually fire the multi-agent workflow (InventoryAnalyst →
# DemandForecaster → ProcurementPlanner) and trigger the HITL gate.
#
# The hosted agent runs in its own Foundry-managed container, so it cannot
# call the in-process workflow directly. The backend exposes a synchronous
# companion endpoint, /api/workflows/reorder/dispatch, which drives the
# same router and returns a single JSON payload describing the plan and
# (if applicable) the approval the reviewer needs to act on.
# ----------------------------------------------------------------------------


def _backend_base_url() -> str | None:
    url = os.environ.get("BACKEND_URL") or os.environ.get("FASC_BACKEND_URL")
    return url.rstrip("/") if url else None


@tool(approval_mode="never_require")
@_surface_errors
def dispatch_reorder_workflow(
    prompt: Annotated[
        str,
        Field(
            description=(
                "A short natural-language instruction describing the reorder "
                "the workflow should plan. Be explicit about the market or "
                "location prefix, the SKUs (or 'Critical Eight'), and any "
                "time horizon, e.g. \"Build a reorder plan for the Chicago "
                "Burger House market (LOC-CHI-) covering the Critical Eight "
                "SKUs for the next 7 days.\""
            )
        ),
    ],
) -> str:
    """Dispatch the multi-agent SupplyOpsRouter reorder workflow.

    Runs InventoryAnalyst → DemandForecaster → ProcurementPlanner end-to-end
    on the backend, applies the dollar-threshold human-in-the-loop policy,
    and returns the resulting plan plus its approval status.

    Returns JSON with the shape:
      {
        "status": "auto_approved" | "hitl_pending" | "no_plan" | "error",
        "plan": { plan_id, total_usd, lines: [...], requires_human_approval, ... },
        "approval_id": "...",        # only when status == "hitl_pending"
        "approval_url": "https://.../approvals",
        "hitl_threshold_usd": 20000,
        "agent_outputs": { "InventoryAnalyst": "...", "DemandForecaster": "...", ... },
      }

    Use this tool when the user explicitly asks to build, run, dispatch, or
    kick off a reorder plan. For purely diagnostic questions (e.g. "what is
    our beef exposure"), use the read-only inventory + forecast tools and do
    NOT call this one.
    """
    base = _backend_base_url()
    if not base:
        return json.dumps(
            {
                "error": (
                    "BACKEND_URL is not configured for this hosted agent. "
                    "Set BACKEND_URL on agent.yaml and redeploy so the tool "
                    "can call /api/workflows/reorder/dispatch."
                ),
                "tool": "dispatch_reorder_workflow",
            },
            indent=2,
        )

    url = f"{base}/api/workflows/reorder/dispatch"
    payload = {"prompt": prompt, "triggered_by": "chat"}

    _LOGGER.info("dispatch_reorder_workflow → POST %s", url)
    started = time.time()
    try:
        # The chained agent run can legitimately take 30-90 seconds.
        resp = requests.post(url, json=payload, timeout=180)
    except requests.RequestException as exc:
        return json.dumps(
            {
                "error": f"HTTP request to backend failed: {type(exc).__name__}: {exc}",
                "tool": "dispatch_reorder_workflow",
                "backend_url": url,
            },
            indent=2,
        )
    elapsed_ms = int((time.time() - started) * 1000)
    _LOGGER.info(
        "dispatch_reorder_workflow ← %s in %dms (%d bytes)",
        resp.status_code,
        elapsed_ms,
        len(resp.content or b""),
    )

    if resp.status_code >= 400:
        return json.dumps(
            {
                "error": f"Backend returned HTTP {resp.status_code}: {resp.text[:500]}",
                "tool": "dispatch_reorder_workflow",
            },
            indent=2,
        )

    try:
        body = resp.json()
    except ValueError:
        return json.dumps(
            {
                "error": "Backend response was not JSON",
                "raw": resp.text[:500],
                "tool": "dispatch_reorder_workflow",
            },
            indent=2,
        )

    body["dispatch_latency_ms"] = elapsed_ms
    return json.dumps(body, default=str, indent=2)


TOOLS = [
    get_inventory_snapshot,
    get_iot_readings,
    get_recent_orders,
    get_demand_forecast,
    search_knowledge,
    dispatch_reorder_workflow,
]

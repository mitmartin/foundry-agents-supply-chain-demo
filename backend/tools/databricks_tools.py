"""Databricks SQL tools for the InventoryConcierge.

What this is
------------
Four read-only tools that query the operational supply-chain tables
(`skus`, `locations`, `inventory_history`, `iot_readings`,
`supplier_orders`, `demand_forecast`). The same SQL runs against either
backend so a developer can iterate locally without an Azure account:

* **Local** — DuckDB file at `data/state/contoso_logistics.db` populated
  by `python data/load_to_local_duckdb.py`.
* **Azure** — Databricks SQL Statements REST API
  (https://docs.databricks.com/api/workspace/statementexecution).

Pattern demonstrated
--------------------
Direct database tools using the **Databricks SDK / REST API**. Compare
with `fabric_data_agent_tools.py`, which delegates natural-language
questions to a Fabric Data Agent for analytics-style data — there's no
single right answer, just two patterns suited to different workloads.

When to use this pattern
------------------------
* The query shape is known ahead of time (SQL templates with parameters).
* You need predictable latency and tight cost control.
* The data is operational (small, frequent reads).

Related files
-------------
* `data/load_to_local_duckdb.py`         — builds the DuckDB file.
* `data/load_to_databricks.py`           — uploads the same CSVs to a
                                           Databricks Unity Catalog schema.
* `backend/tools/fabric_data_agent_tools.py` — the alternate pattern.
"""

from __future__ import annotations

import json
import re
import time
from functools import lru_cache
from typing import Annotated, Any

import duckdb
from agent_framework import tool
from pydantic import Field

from backend.config import get_settings


# ---------------------------------------------------------------------------
# Connection layer
# ---------------------------------------------------------------------------


@lru_cache(maxsize=1)
def _duck() -> duckdb.DuckDBPyConnection:
    """Open (and cache) a connection to the local DuckDB file.

    `lru_cache(maxsize=1)` keeps a single shared connection for the process,
    which is fine because DuckDB allows concurrent reads from one handle.
    The local file is a drop-in stand-in for the Databricks tables — the
    table names and columns are identical to the Unity Catalog schema, so
    the SQL emitted below works against either backend.
    """
    s = get_settings()
    db_path = s.repo_root / "data" / "state" / "contoso_logistics.db"
    if not db_path.exists():
        raise RuntimeError(
            f"Local DuckDB database not found at {db_path}. "
            "Run: python data/load_to_local_duckdb.py"
        )
    return duckdb.connect(str(db_path), read_only=True)


def data_plane() -> str:
    """Return a label describing which backend the tools are using.

    Surfaced on the `/healthz` endpoint so the UI can display the active
    data plane (`databricks-rest` vs. `duckdb`) without leaking secrets.
    """
    return "databricks-rest" if get_settings().databricks_live else "duckdb"


# Azure Databricks resource ID (a fixed application ID in every tenant).
# Tokens issued for this audience are accepted by the Databricks REST API.
_AZURE_DATABRICKS_RESOURCE_ID = "2ff814a6-3304-4ab8-85cb-cd0e6f879c1d"


@lru_cache(maxsize=1)
def _aad_credential():
    """Return a cached DefaultAzureCredential for Databricks AAD auth."""
    from azure.identity import DefaultAzureCredential

    return DefaultAzureCredential(exclude_interactive_browser_credential=True)


def _databricks_bearer() -> str:
    """Return the ``Authorization`` header value for Databricks REST.

    Prefers ``DATABRICKS_TOKEN`` (PAT) when set; otherwise falls back to
    an Entra ID access token issued for the Azure Databricks resource.
    """
    s = get_settings()
    if s.databricks_token:
        return f"Bearer {s.databricks_token}"
    token = _aad_credential().get_token(f"{_AZURE_DATABRICKS_RESOURCE_ID}/.default")
    return f"Bearer {token.token}"


def _query(sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    """Run a parameterized SQL statement against the active backend."""
    if get_settings().databricks_live:
        return _query_databricks(sql, params)
    return _query_duck(sql, params)


def _query_duck(sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    cur = _duck().execute(sql, params)
    cols = [d[0] for d in cur.description] if cur.description else []
    return [dict(zip(cols, row)) for row in cur.fetchall()]


def _databricks_statement(sql: str, params: tuple[Any, ...]) -> tuple[str, list[dict[str, str]]]:
    """Translate `?` positional markers into Databricks named parameters.

    The Databricks Statement Execution API only supports `:name`
    parameters. This helper rewrites `?` placeholders in declaration order
    so the rest of the file can use DB-API style SQL.
    """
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


def _query_databricks(sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    """Execute SQL via the Databricks SQL Statements REST API.

    This uses the same call shape the Databricks SDK wraps — a plain HTTPS
    POST to `/api/2.0/sql/statements` with bearer-token auth. We poll the
    statement until SUCCEEDED or until the 90-second deadline.

    Auth strategy (in order):
    1. ``DATABRICKS_TOKEN`` (Personal Access Token) — easiest for local dev.
    2. ``DefaultAzureCredential`` against the Azure Databricks resource ID
       — used by the deployed backend Container App via its managed
       identity. The MI must be added to the Databricks workspace as a
       user (``scripts/bootstrap_databricks.py`` handles that during
       ``azd up``).
    """
    import requests

    s = get_settings()
    if not (s.databricks_host and s.databricks_warehouse_id):
        raise RuntimeError(
            "Databricks REST mode requires DATABRICKS_HOST and "
            "DATABRICKS_WAREHOUSE_ID. See .env.sample for details."
        )

    host = s.databricks_host.removeprefix("https://").removeprefix("http://").rstrip("/")
    base_url = f"https://{host}/api/2.0/sql/statements"
    headers = {
        "Authorization": _databricks_bearer(),
        "Content-Type": "application/json",
    }
    statement, statement_params = _databricks_statement(sql, params)
    payload: dict[str, Any] = {
        "warehouse_id": s.databricks_warehouse_id,
        "statement": statement,
        "wait_timeout": "30s",
        "on_wait_timeout": "CONTINUE",
        "catalog": s.databricks_catalog,
        "schema": s.databricks_schema,
    }
    if statement_params:
        payload["parameters"] = statement_params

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
        error = data.get("status", {}).get("error", {})
        message = error.get("message") or json.dumps(data.get("status", {}), default=str)
        raise RuntimeError(f"Databricks query failed: {state} {message}")

    result = data.get("result") or {}
    rows = result.get("data_array") or []
    manifest = data.get("manifest") or result.get("manifest") or {}
    schema = manifest.get("schema") or {}
    cols = [col["name"] for col in schema.get("columns", [])]
    return [dict(zip(cols, row)) for row in rows]


# ---------------------------------------------------------------------------
# Helpers for SQL dialect differences (DuckDB vs Databricks)
# ---------------------------------------------------------------------------


def _interval_clause(amount: int, unit: str, anchor_sql: str) -> str:
    """Return a SQL fragment that subtracts `amount unit` from `anchor_sql`.

    DuckDB requires the form `anchor - INTERVAL (?) UNIT` with a parameter,
    Databricks accepts `anchor - INTERVAL N UNIT` with the literal value.
    Returns the literal-value form (works on both since the value is from
    a trusted int parameter).
    """
    return f"{anchor_sql} - INTERVAL {int(amount)} {unit}"


# ---------------------------------------------------------------------------
# SKU-name fuzzy resolver
#
# The hosted LLM occasionally calls these tools with `sku_id="beef patties"`
# instead of `sku_id="BEEF-10-1"` even when the catalog is in the prompt.
# Without this, the WHERE clause becomes `sku_id = 'beef patties'` and the
# tool returns zero rows -- which the model then summarizes as "no data".
# Mirrors the alias map in `hosted_agents/inventory_concierge_hosted/tools.py`.
# ---------------------------------------------------------------------------

CRITICAL_EIGHT_SKUS: tuple[str, ...] = (
    "BEEF-10-1",
    "BEEF-4-1",
    "BUN-TRIPLE",
    "BUN-REG",
    "CHIX-MCC",
    "CHIX-NUG",
    "CUP-COLD-16",
    "FRY-SHOE",
)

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


def _resolve_sku(sku_id: str | None) -> tuple[str, ...]:
    """Resolve a single `sku_id` argument to a tuple of concrete SKU IDs.

    Resolution order:
      1. None / empty / "ALL"            -> () meaning "no SKU filter"
      2. "CRITICAL_EIGHT"                -> the watchlist tuple
      3. SKU-ID pattern (uppercase + dashes) -> use as-is
      4. Exact natural-language alias    -> mapped SKU IDs
      5. Substring natural-language alias -> union of all matched SKU IDs
      6. Fallback                        -> pass through (may return 0 rows)
    """
    if not sku_id:
        return ()
    sf = sku_id.strip()
    if sf.upper() in ("ALL", ""):
        return ()
    if sf.upper() == "CRITICAL_EIGHT":
        return CRITICAL_EIGHT_SKUS
    if re.match(r"^[A-Z0-9][A-Z0-9-]*$", sf):
        return (sf,)
    sf_lower = sf.lower()
    if sf_lower in _NL_SKU_ALIASES:
        return tuple(_NL_SKU_ALIASES[sf_lower].split(","))
    matched: set[str] = set()
    for alias, sku_csv in _NL_SKU_ALIASES.items():
        if alias in sf_lower:
            matched.update(sku_csv.split(","))
    if matched:
        return tuple(sorted(matched))
    return (sf,)


# ---------------------------------------------------------------------------
# Agent-facing tools — these are what the model can call
# ---------------------------------------------------------------------------


@tool(approval_mode="never_require")
def get_inventory_snapshot(
    location_id: Annotated[
        str,
        Field(description="Exact location ID like 'LOC-CHI-4521'. Use 'ALL' for every location, or a market prefix like 'LOC-CHI-' (trailing dash) to scope to one metro."),
    ],
    sku_id: Annotated[
        str,
        Field(description="SKU ID like 'BEEF-10-1'. Use 'CRITICAL_EIGHT' for the bundle of high-velocity SKUs, or 'ALL' for everything."),
    ],
    hours_lookback: Annotated[
        int,
        Field(description="How many hours of recent history to consider for the trend (default 24)."),
    ] = 24,
) -> str:
    """Return current on-hand units, safety stock, and a 24-hour trend per (location, SKU).

    Always returns the latest timestamp per (location, SKU) plus the delta
    versus the rolling average over `hours_lookback`. Output is JSON so the
    model can cite specific numbers in its answer.
    """
    where = []
    params: list[Any] = []
    if location_id and location_id.upper() != "ALL":
        loc = location_id.strip()
        if loc.endswith("-") or loc.endswith("%") or loc.endswith("*"):
            prefix = loc.rstrip("-%*") + "-"
            where.append("ih.location_id LIKE ?")
            params.append(prefix + "%")
        else:
            where.append("ih.location_id = ?")
            params.append(loc)

    sku_filter = ""
    if sku_id and sku_id.upper() == "CRITICAL_EIGHT":
        sku_filter = " AND s.is_critical_eight = 1"
    elif sku_id and sku_id.upper() != "ALL":
        # Fuzzy-resolve the SKU; "beef patties" -> ("BEEF-10-1","BEEF-4-1") etc.
        skus = _resolve_sku(sku_id)
        if skus:
            placeholders = ",".join("?" for _ in skus)
            where.append(f"ih.sku_id IN ({placeholders})")
            params.extend(skus)

    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    prior_window_sql = _interval_clause(hours_lookback, "HOUR", "l.latest_ts")

    sql = f"""
        WITH latest AS (
            SELECT ih.location_id, ih.sku_id,
                   MAX(ih.ts) AS latest_ts
            FROM inventory_history ih
            JOIN skus s ON s.sku_id = ih.sku_id
            {where_sql} {sku_filter}
            GROUP BY ih.location_id, ih.sku_id
        ),
        latest_rows AS (
            SELECT ih.location_id, ih.sku_id, ih.ts, ih.on_hand_units, ih.safety_stock_units
            FROM inventory_history ih
            JOIN latest l
              ON l.location_id = ih.location_id
             AND l.sku_id = ih.sku_id
             AND l.latest_ts = ih.ts
        ),
        prior AS (
            SELECT ih.location_id, ih.sku_id,
                   AVG(ih.on_hand_units) AS avg_units_window
            FROM inventory_history ih
            JOIN latest l
              ON l.location_id = ih.location_id
             AND l.sku_id = ih.sku_id
            WHERE ih.ts >= {prior_window_sql}
              AND ih.ts <  l.latest_ts
            GROUP BY ih.location_id, ih.sku_id
        )
        SELECT lr.location_id,
               loc.name AS location_name,
               lr.sku_id,
               s.name AS sku_name,
               s.is_critical_eight,
               s.supplier,
               lr.ts AS as_of,
               lr.on_hand_units,
               lr.safety_stock_units,
               COALESCE(p.avg_units_window, lr.on_hand_units) AS avg_units_window,
               (lr.on_hand_units - COALESCE(p.avg_units_window, lr.on_hand_units)) AS delta_vs_window,
               CASE
                   WHEN lr.on_hand_units < lr.safety_stock_units * 0.5 THEN 'CRITICAL'
                   WHEN lr.on_hand_units < lr.safety_stock_units       THEN 'LOW'
                   ELSE 'OK'
               END AS status
        FROM latest_rows lr
        JOIN locations loc ON loc.location_id = lr.location_id
        JOIN skus s ON s.sku_id = lr.sku_id
        LEFT JOIN prior p
          ON p.location_id = lr.location_id
         AND p.sku_id = lr.sku_id
        ORDER BY CASE status WHEN 'CRITICAL' THEN 0 WHEN 'LOW' THEN 1 ELSE 2 END,
                 lr.location_id, lr.sku_id
        LIMIT 200
    """
    rows = _query(sql, tuple(params))
    summary = {
        "as_of": rows[0]["as_of"] if rows else None,
        "row_count": len(rows),
        "critical": sum(1 for r in rows if r["status"] == "CRITICAL"),
        "low": sum(1 for r in rows if r["status"] == "LOW"),
        "rows": rows[:50],
    }
    return json.dumps(summary, default=str, indent=2)


@tool(approval_mode="never_require")
def get_iot_readings(
    location_id: Annotated[
        str,
        Field(description="Exact location ID like 'LOC-CHI-4521', 'ALL', or a market prefix like 'LOC-CHI-' (trailing dash) for an entire metro."),
    ],
    hours: Annotated[
        int, Field(description="How many hours of recent IoT data to return (default 6).")
    ] = 6,
) -> str:
    """Return recent IoT sensor readings (cooler temps + bin weights) with alert flags."""
    where = [f"ts >= (SELECT MAX(ts) FROM iot_readings) - INTERVAL {int(hours)} HOUR"]
    params: list[Any] = []
    if location_id and location_id.upper() != "ALL":
        loc = location_id.strip()
        if loc.endswith("-") or loc.endswith("%") or loc.endswith("*"):
            where.append("location_id LIKE ?")
            params.append(loc.rstrip("-%*") + "-%")
        else:
            where.append("location_id = ?")
            params.append(loc)

    sql = f"""
        SELECT ts, location_id, sensor_id, sensor_type, sku_id, value, unit, alert
        FROM iot_readings
        WHERE {' AND '.join(where)}
        ORDER BY ts DESC, location_id, sensor_id
        LIMIT 500
    """
    rows = _query(sql, tuple(params))
    out = {
        "lookback_hours": int(hours),
        "row_count": len(rows),
        "alerts": sum(1 for r in rows if str(r.get("alert", "")).upper() not in ("OK", "NONE", "")),
        "rows": rows,
    }
    return json.dumps(out, default=str, indent=2)


@tool(approval_mode="never_require")
def get_recent_orders(
    supplier: Annotated[
        str,
        Field(description="Supplier name (contains-match), or 'ALL' for every supplier."),
    ] = "ALL",
    days: Annotated[int, Field(description="Lookback window in days (default 30).")] = 30,
) -> str:
    """Return supplier purchase orders placed in the lookback window with status."""
    where = [f"ordered_ts >= (SELECT MAX(ordered_ts) FROM supplier_orders) - INTERVAL {int(days)} DAY"]
    params: list[Any] = []
    if supplier and supplier.upper() != "ALL":
        where.append("LOWER(supplier) LIKE LOWER(?)")
        params.append(f"%{supplier}%")

    sql = f"""
        SELECT po_id, supplier, sku_id, qty_cases, unit_cost_usd, extended_usd,
               ordered_ts, expected_delivery_ts, status, destination_dc
        FROM supplier_orders
        WHERE {' AND '.join(where)}
        ORDER BY ordered_ts DESC
        LIMIT 200
    """
    rows = _query(sql, tuple(params))
    total_open = sum(
        float(r["extended_usd"]) for r in rows if str(r["status"]).upper() == "OPEN"
    )
    return json.dumps(
        {
            "row_count": len(rows),
            "open_value_usd": round(total_open, 2),
            "rows": rows,
        },
        default=str,
        indent=2,
    )


@tool(approval_mode="never_require")
def get_demand_forecast(
    location_id: Annotated[str, Field(description="Exact location ID, 'ALL', or a market prefix like 'LOC-CHI-' (trailing dash).")],
    sku_id: Annotated[
        str,
        Field(description="SKU ID, or 'CRITICAL_EIGHT' / 'ALL'."),
    ],
    days_ahead: Annotated[int, Field(description="Forecast horizon in days (default 7).")] = 7,
) -> str:
    """Return forecasted units per (location, SKU) for the next N days."""
    where = ["forecast_ts >= (SELECT MIN(forecast_ts) FROM demand_forecast)"]
    where.append(f"forecast_ts <  (SELECT MIN(forecast_ts) FROM demand_forecast) + INTERVAL {int(days_ahead)} DAY")
    params: list[Any] = []

    if location_id and location_id.upper() != "ALL":
        loc = location_id.strip()
        if loc.endswith("-") or loc.endswith("%") or loc.endswith("*"):
            where.append("df.location_id LIKE ?")
            params.append(loc.rstrip("-%*") + "-%")
        else:
            where.append("df.location_id = ?")
            params.append(loc)

    sku_filter = ""
    if sku_id and sku_id.upper() == "CRITICAL_EIGHT":
        sku_filter = " AND s.is_critical_eight = 1"
    elif sku_id and sku_id.upper() != "ALL":
        # Fuzzy-resolve the SKU; same alias map as get_inventory_snapshot.
        skus = _resolve_sku(sku_id)
        if skus:
            placeholders = ",".join("?" for _ in skus)
            where.append(f"df.sku_id IN ({placeholders})")
            params.extend(skus)

    sql = f"""
        SELECT df.location_id, loc.name AS location_name,
               df.sku_id, s.name AS sku_name,
               SUM(df.forecast_units) AS forecast_units_total,
               AVG(df.confidence) AS avg_confidence,
               MIN(df.forecast_ts) AS window_start,
               MAX(df.forecast_ts) AS window_end
        FROM demand_forecast df
        JOIN skus s ON s.sku_id = df.sku_id
        JOIN locations loc ON loc.location_id = df.location_id
        WHERE {' AND '.join(where)} {sku_filter}
        GROUP BY df.location_id, loc.name, df.sku_id, s.name
        ORDER BY forecast_units_total DESC
        LIMIT 100
    """
    rows = _query(sql, tuple(params))
    return json.dumps(
        {"days_ahead": int(days_ahead), "row_count": len(rows), "rows": rows},
        default=str,
        indent=2,
    )


# Tools the agent gets attached to. Order doesn't matter — the model picks
# from this list based on the function names + docstrings + arg descriptions.
TOOLS = [
    get_inventory_snapshot,
    get_iot_readings,
    get_recent_orders,
    get_demand_forecast,
]

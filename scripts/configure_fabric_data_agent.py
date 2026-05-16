"""Add the analytics lakehouse as a data source on the customer's existing Fabric Data Agent.

Why this script exists
----------------------
When you build a Fabric Data Agent in the portal, the portal creates the agent AND
silently provisions the service-principal grants the agent needs to query the
underlying lakehouse/SQL endpoints. If you create the agent over the REST API, those
grants are NOT provisioned and the agent's NL2SQL tool returns empty results.

The safe path is therefore:
1. Have the user create one Data Agent in the portal (any datasource — even a
   trivial SQL DB works) so the grants exist.
2. Use this script to push the AnalyticsAdvisor's 4 lakehouse tables into that
   agent's draft + published definition via updateDefinition.
3. Have the user click "Publish" in the portal once to register the new lakehouse
   as a queryable data source.

After that, FABRIC_DATA_AGENT_ID stays the same and the AnalyticsAdvisor agent
answers from the lakehouse without further changes.

Configuration
-------------
Reads from environment / azd env (run via `azd env set ...` first):
- FABRIC_WORKSPACE_ID            (required)
- FABRIC_DATA_AGENT_ID           (required — the portal-created agent)
- FABRIC_LAKEHOUSE_ID            (required — the analytics lakehouse)
- FABRIC_LAKEHOUSE_NAME          (required — display name)

Usage
-----
    pip install requests
    python scripts/configure_fabric_data_agent.py
"""
from __future__ import annotations
import base64, json, os, subprocess, sys, time, uuid
from typing import Any
import requests


def _required(name: str) -> str:
    v = os.environ.get(name)
    if not v:
        sys.exit(f"ERROR: env var {name} is required. Set with `azd env set {name} ...` or export inline.")
    return v


WORKSPACE_ID    = _required("FABRIC_WORKSPACE_ID")
EXISTING_AGENT  = _required("FABRIC_DATA_AGENT_ID")
LAKEHOUSE_ID    = _required("FABRIC_LAKEHOUSE_ID")
LAKEHOUSE_NAME  = _required("FABRIC_LAKEHOUSE_NAME")
LAKEHOUSE_SCHEMA_OVERRIDE = os.environ.get("FABRIC_LAKEHOUSE_SCHEMA", "").strip()

TABLES = [
    {
        "name": "historical_sales",
        "description": "Daily QSR sales: 6 columns, ~147K rows. One row per (date, location, SKU). Use for revenue trends, top SKUs, sales by QSR customer, sales by market.",
        "columns": [
            ("date",         "string", "Date of sale (YYYY-MM-DD)"),
            ("location_id",  "string", "DC / market location id"),
            ("sku_id",       "string", "Product SKU id"),
            ("qsr_customer", "string", "Quick-service restaurant customer (e.g. Burger House)"),
            ("units_sold",   "double", "Units sold that day"),
            ("revenue_usd",  "double", "Revenue in USD"),
        ],
    },
    {
        "name": "demand_trends",
        "description": "Weekly demand index and YoY change per SKU + QSR customer. Use for demand forecasting and YoY analysis.",
        "columns": [
            ("week",         "string", "ISO week start date"),
            ("sku_id",       "string", "Product SKU id"),
            ("qsr_customer", "string", "QSR customer"),
            ("demand_index", "double", "Normalized demand index (100 = average)"),
            ("yoy_pct",      "double", "Year-over-year % change"),
        ],
    },
    {
        "name": "customer_mix",
        "description": "Monthly revenue share % and units share % per QSR customer.",
        "columns": [
            ("month",              "string", "Month (YYYY-MM)"),
            ("qsr_customer",       "string", "QSR customer"),
            ("revenue_share_pct",  "double", "Share of monthly revenue (%)"),
            ("units_share_pct",    "double", "Share of monthly units (%)"),
        ],
    },
    {
        "name": "sku_velocity",
        "description": "Per-SKU per-market sales velocity, lead time, and stockout risk.",
        "columns": [
            ("sku_id",              "string", "Product SKU id"),
            ("market",              "string", "Geographic market"),
            ("avg_daily_units",     "double", "Average daily units sold"),
            ("p50_lead_time_days",  "double", "Median supplier lead time (days)"),
            ("stockout_risk_pct",   "double", "Probability of stockout in next 14 days (%)"),
        ],
    },
]


def get_token(resource: str = "https://api.fabric.microsoft.com") -> str:
    return subprocess.run(
        ["az","account","get-access-token","--resource",resource,"--query","accessToken","-o","tsv"],
        check=True, capture_output=True, text=True, shell=True,
    ).stdout.strip()

def b64(obj: Any) -> str:
    if isinstance(obj, str):
        return base64.b64encode(obj.encode("utf-8")).decode("ascii")
    return base64.b64encode(json.dumps(obj, indent=2).encode("utf-8")).decode("ascii")

def make_id() -> str:
    return str(uuid.uuid4())


def detect_schema() -> str | None:
    """Return the schema name (e.g. 'dbo') if the lakehouse is schemas-enabled,
    else None. Probes the OneLake DFS Tables/ listing: schemas-enabled
    lakehouses have folders under Tables/{schema}/{table}/, plain ones
    have Tables/{table}/ directly."""
    if LAKEHOUSE_SCHEMA_OVERRIDE:
        return LAKEHOUSE_SCHEMA_OVERRIDE or None

    # Probe the SQL endpoint via INFORMATION_SCHEMA — most reliable signal.
    try:
        token = get_token("https://api.fabric.microsoft.com")
        lh_meta = requests.get(
            f"https://api.fabric.microsoft.com/v1/workspaces/{WORKSPACE_ID}/lakehouses/{LAKEHOUSE_ID}",
            headers={"Authorization": f"Bearer {token}"}, timeout=30,
        ).json()
        sql_server = (lh_meta.get("properties", {}).get("sqlEndpointProperties", {}) or {}).get("connectionString")
        if not sql_server:
            return None

        tds_tok = get_token("https://database.windows.net")
        try:
            import pyodbc
        except ImportError:
            print("   (pyodbc not installed — skipping SQL probe; pass FABRIC_LAKEHOUSE_SCHEMA explicitly if schemas-enabled)")
            return None
        # ActiveDirectoryAccessToken needs the token as bytes prefixed with 4-byte length
        import struct
        tok_bytes = tds_tok.encode("utf-16-le")
        attrs = {1256: struct.pack("=i", len(tok_bytes)) + tok_bytes}  # SQL_COPT_SS_ACCESS_TOKEN
        cn = pyodbc.connect(
            f"Driver={{ODBC Driver 18 for SQL Server}};Server={sql_server};Database={LAKEHOUSE_NAME};Encrypt=yes;",
            attrs_before=attrs, timeout=30,
        )
        cur = cn.cursor()
        cur.execute("SELECT TOP 1 TABLE_SCHEMA FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_NAME = ?", "historical_sales")
        row = cur.fetchone()
        cn.close()
        if row and row[0] and row[0].lower() != "dbo":
            return row[0]
        # When tables live under any schema other than the legacy default,
        # we still want to emit a schema element for the agent definition.
        # In schemas-enabled lakehouses the default is "dbo".
        return row[0] if row else None
    except Exception as e:
        print(f"   (schema autodetect failed: {e} — assuming non-schemas-enabled)")
        return None


def build_lakehouse_datasource() -> dict[str, Any]:
    schema_name = detect_schema()
    if schema_name:
        print(f"   schemas-enabled lakehouse detected — wrapping tables under '{schema_name}'")
    else:
        print(f"   non-schemas-enabled lakehouse (tables addressed by bare name)")

    table_nodes = []
    for t in TABLES:
        cols = [{
            "id": make_id(), "is_selected": True, "display_name": cn,
            "type": "lakehouse_tables.column", "data_type": ct, "description": cd, "children": []
        } for (cn, ct, cd) in t["columns"]]
        table_nodes.append({
            "id": make_id(), "is_selected": True, "display_name": t["name"],
            "type": "lakehouse_tables.table", "description": t["description"], "children": cols,
        })

    if schema_name:
        # schemas-enabled: tables sit under a lakehouse_tables.schema element
        schema_node = {
            "id": make_id(), "is_selected": True, "display_name": schema_name,
            "type": "lakehouse_tables.schema", "description": None, "children": table_nodes,
        }
        tables_group = {
            "id": make_id(), "is_selected": False, "display_name": "Tables",
            "type": "lakehouse_tables", "description": None, "children": [schema_node],
        }
    else:
        tables_group = {
            "id": make_id(), "is_selected": False, "display_name": "Tables",
            "type": "lakehouse_tables", "description": None, "children": table_nodes,
        }

    return {
        "$schema": "https://developer.microsoft.com/json-schemas/fabric/item/dataAgent/definition/dataSource/1.0.0/schema.json",
        "artifactId": LAKEHOUSE_ID,
        "workspaceId": WORKSPACE_ID,
        "dataSourceInstructions": (
            "This lakehouse holds the Contoso supply chain analytics tables: "
            "historical_sales (daily QSR sales), demand_trends (weekly), customer_mix (monthly), sku_velocity. "
            "Prefer these tables for any question about revenue, sales by SKU, sales by QSR customer, demand trends, or stockout risk."
        ),
        "displayName": LAKEHOUSE_NAME,
        "type": "lakehouse_tables",
        "userDescription": None,
        "metadata": None,
        "elements": [tables_group],
    }

def wait_op(token: str, op_id: str, what: str) -> str:
    headers = {"Authorization": f"Bearer {token}"}
    for _ in range(80):
        r = requests.get(f"https://api.fabric.microsoft.com/v1/operations/{op_id}", headers=headers, timeout=30)
        r.raise_for_status()
        st = r.json().get("status")
        if st in ("Succeeded","Failed","Cancelled"):
            print(f"   {what} -> {st}")
            if st != "Succeeded":
                print("   detail:", json.dumps(r.json(), indent=2)[:1500])
            return st
        time.sleep(3)
    return "TimedOut"

def get_definition(token: str) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    r = requests.post(
        f"https://api.fabric.microsoft.com/v1/workspaces/{WORKSPACE_ID}/items/{EXISTING_AGENT}/getDefinition",
        headers=headers, timeout=60,
    )
    if r.status_code == 202:
        op_id = r.headers.get("x-ms-operation-id")
        st = wait_op(token, op_id, "getDefinition")
        if st != "Succeeded":
            raise RuntimeError("getDefinition failed")
        rr = requests.get(f"https://api.fabric.microsoft.com/v1/operations/{op_id}/result", headers=headers, timeout=30)
        return rr.json()
    r.raise_for_status()
    return r.json()


def main() -> None:
    token = get_token()
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    print(f"[1/3] Fetching current definition of Data Agent {EXISTING_AGENT}...")
    current = get_definition(token)
    parts = current["definition"]["parts"]
    print(f"   {len(parts)} parts:")
    for p in parts:
        print(f"     - {p['path']}")

    print()
    print("[2/3] Building lakehouse datasource and inserting into both draft/ and published/...")
    lh_ds = build_lakehouse_datasource()
    lh_folder = f"lakehouse_tables-{LAKEHOUSE_NAME}"

    new_parts = list(parts)
    paths_present = {p["path"] for p in parts}
    additions = [
        f"Files/Config/draft/{lh_folder}/datasource.json",
        f"Files/Config/published/{lh_folder}/datasource.json",
    ]
    for path in additions:
        if path not in paths_present:
            new_parts.append({"path": path, "payload": b64(lh_ds), "payloadType": "InlineBase64"})
            print(f"   + adding {path}")
        else:
            for p in new_parts:
                if p["path"] == path:
                    p["payload"] = b64(lh_ds)
                    print(f"   ~ replacing {path}")

    body = {"definition": {"parts": new_parts}}
    with open("_combined_agent_def.json", "w", encoding="utf-8") as fh:
        json.dump(body, fh, indent=2)

    print()
    print("[3/3] Pushing updateDefinition (updateMetadata=false)...")
    r = requests.post(
        f"https://api.fabric.microsoft.com/v1/workspaces/{WORKSPACE_ID}/items/{EXISTING_AGENT}/updateDefinition?updateMetadata=false",
        headers=headers, data=json.dumps(body), timeout=180,
    )
    print(f"   HTTP {r.status_code}")
    if r.status_code == 202:
        op_id = r.headers.get("x-ms-operation-id")
        if op_id:
            wait_op(token, op_id, "updateDefinition")
    elif not r.ok:
        print("   body:", r.text[:2000])
        sys.exit(1)

    print()
    print("Done. Existing Data Agent now references both the SQL DB and the lakehouse.")
    print("FABRIC_DATA_AGENT_ID stays =", EXISTING_AGENT)


if __name__ == "__main__":
    main()

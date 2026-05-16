"""Load all seed CSVs into a Databricks SQL warehouse.

What this is
------------
A clean, dependency-light loader that:
1. Reads every CSV in `data/seed/` and `data/seed/analytics/`.
2. Recreates each table in the configured catalog/schema.
3. Inserts the rows in batches via the Databricks SQL **Statements REST
   API** — the same API the running app uses for queries
   (`backend/tools/databricks_tools.py`). No `databricks-sql-connector`
   needed, no JDBC driver, no ODBC, no native deps. Just `requests`.

Authentication
--------------
* Personal Access Token (PAT) via `DATABRICKS_TOKEN` (recommended for dev),
  *or*
* `DATABRICKS_AAD_TOKEN` if you want to bring your own Entra ID token.

Run:
    pip install -r requirements.txt
    azd env set DATABRICKS_HOST       https://adb-xxxxxxxxxxxxx.azuredatabricks.net
    azd env set DATABRICKS_TOKEN      dapi...
    azd env set DATABRICKS_WAREHOUSE_ID 1234567890abcdef
    azd env set DATABRICKS_CATALOG    contoso_logistics
    azd env set DATABRICKS_SCHEMA     operational
    python data/load_to_databricks.py
"""

from __future__ import annotations

import csv
import os
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
SEED_DIR = ROOT / "seed"
ANALYTICS_DIR = SEED_DIR / "analytics"

OPERATIONAL_TABLES = [
    (SEED_DIR / "01_skus.csv", "skus"),
    (SEED_DIR / "02_locations.csv", "locations"),
    (SEED_DIR / "03_inventory_history.csv", "inventory_history"),
    (SEED_DIR / "04_iot_readings.csv", "iot_readings"),
    (SEED_DIR / "05_supplier_orders.csv", "supplier_orders"),
    (SEED_DIR / "06_demand_forecast.csv", "demand_forecast"),
]

ANALYTICS_TABLES = [
    (ANALYTICS_DIR / "historical_sales.csv", "historical_sales"),
    (ANALYTICS_DIR / "demand_trends.csv", "demand_trends"),
    (ANALYTICS_DIR / "customer_mix.csv", "customer_mix"),
    (ANALYTICS_DIR / "sku_velocity.csv", "sku_velocity"),
]

BATCH_SIZE = 200  # rows per INSERT (legacy fallback for small tables)
VOLUME_NAME = "demo_uploads"  # UC Volume used for staging CSVs before COPY INTO


def _ensure_volume(host: str, token_hdr: dict[str, str], catalog: str, schema: str) -> str:
    """Create a UC Volume (if missing) and return the /Volumes path prefix.

    Bulk loads stage their CSV in this volume and then COPY INTO from it.
    Far faster than 200-row REST INSERT batches for 100K+ row tables.
    """
    full = f"{catalog}.{schema}.{VOLUME_NAME}"
    base = host.rstrip("/")
    # Check if it already exists.
    r = requests.get(
        f"{base}/api/2.1/unity-catalog/volumes/{full}",
        headers=token_hdr,
        timeout=30,
    )
    if r.status_code == 200:
        return f"/Volumes/{catalog}/{schema}/{VOLUME_NAME}"
    if r.status_code != 404:
        raise RuntimeError(f"GET volume failed: {r.status_code} {r.text}")
    # Create as MANAGED so it lives inside the catalog's storage root.
    r = requests.post(
        f"{base}/api/2.1/unity-catalog/volumes",
        headers={**token_hdr, "Content-Type": "application/json"},
        json={
            "name": VOLUME_NAME,
            "catalog_name": catalog,
            "schema_name": schema,
            "volume_type": "MANAGED",
        },
        timeout=60,
    )
    if r.status_code not in (200, 201):
        raise RuntimeError(f"POST volume failed: {r.status_code} {r.text}")
    return f"/Volumes/{catalog}/{schema}/{VOLUME_NAME}"


def _upload_to_volume(
    host: str, token_hdr: dict[str, str], volume_path: str, file_path: Path
) -> str:
    """PUT a local file into the UC Volume via the Files API."""
    target = f"{volume_path}/{file_path.name}"
    base = host.rstrip("/")
    with file_path.open("rb") as f:
        # Files API streams raw bytes; no JSON envelope.
        r = requests.put(
            f"{base}/api/2.0/fs/files{target}?overwrite=true",
            headers={**token_hdr, "Content-Type": "application/octet-stream"},
            data=f,
            timeout=600,  # large CSVs may take a few minutes
        )
    if r.status_code not in (200, 204):
        raise RuntimeError(f"PUT files failed: {r.status_code} {r.text}")
    return target


def _required_env(name: str) -> str:
    val = os.environ.get(name)
    if not val:
        print(f"ERROR: env var {name} is not set", file=sys.stderr)
        sys.exit(1)
    return val


def _auth_header() -> dict[str, str]:
    """Resolve a bearer token for the Databricks REST API.

    Order:
    1. ``DATABRICKS_TOKEN`` — Personal Access Token. Easiest path for dev.
    2. ``DATABRICKS_AAD_TOKEN`` — Bring your own Entra ID access token.
    3. ``DefaultAzureCredential`` against the Azure Databricks resource ID.
       Works with az-cli / managed identity / federated credentials.
    """
    if token := os.environ.get("DATABRICKS_TOKEN"):
        return {"Authorization": f"Bearer {token}"}
    if token := os.environ.get("DATABRICKS_AAD_TOKEN"):
        return {"Authorization": f"Bearer {token}"}
    try:
        from azure.identity import DefaultAzureCredential
    except ImportError as exc:
        print(
            "ERROR: set DATABRICKS_TOKEN (PAT) or DATABRICKS_AAD_TOKEN, "
            "or install azure-identity for managed-identity auth.",
            file=sys.stderr,
        )
        raise SystemExit(1) from exc
    credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
    # Azure Databricks resource ID — the same in every tenant.
    token = credential.get_token("2ff814a6-3304-4ab8-85cb-cd0e6f879c1d/.default")
    return {"Authorization": f"Bearer {token.token}"}


def _execute(host: str, warehouse_id: str, catalog: str | None, schema: str | None, sql: str) -> None:
    """Run a SQL statement via Statements API and wait for SUCCEEDED."""
    base = f"{host.rstrip('/')}/api/2.0/sql/statements"
    headers = {**_auth_header(), "Content-Type": "application/json"}
    payload: dict[str, object] = {
        "warehouse_id": warehouse_id,
        "statement": sql,
        "wait_timeout": "30s",
        "on_wait_timeout": "CONTINUE",
    }
    # Only include catalog/schema when set — CREATE CATALOG runs at the
    # workspace root and rejects the catalog/schema fields.
    if catalog:
        payload["catalog"] = catalog
    if schema:
        payload["schema"] = schema
    r = requests.post(base, json=payload, headers=headers, timeout=60)
    if r.status_code != 200:
        raise RuntimeError(f"POST /sql/statements failed: {r.status_code} {r.text}")
    data = r.json()
    state = data.get("status", {}).get("state")
    sid = data.get("statement_id")
    # COPY INTO on 100K+ row CSVs can take a few minutes on a 2X-Small.
    deadline = time.time() + 900
    while state in {"PENDING", "RUNNING"} and sid and time.time() < deadline:
        time.sleep(2)
        p = requests.get(f"{base}/{sid}", headers=headers, timeout=30)
        if p.status_code != 200:
            raise RuntimeError(f"GET poll failed: {p.status_code} {p.text}")
        data = p.json()
        state = data.get("status", {}).get("state")
    if state != "SUCCEEDED":
        err = data.get("status", {}).get("error", {})
        raise RuntimeError(f"Statement failed: {state} {err}")


def _quote(val: str) -> str:
    """Escape a single text value for inline INSERT."""
    return "'" + val.replace("'", "''") + "'"


def _load_csv(
    host: str,
    warehouse_id: str,
    catalog: str,
    schema: str,
    csv_path: Path,
    table: str,
) -> None:
    """Load a CSV via Volume + COPY INTO (fast path) with INSERT fallback."""
    if not csv_path.exists():
        print(f"  ! skipping {csv_path.name} — not found")
        return

    # Cheap row count from the file (no need to materialize the whole list).
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        next(reader)  # header
        row_count = sum(1 for _ in reader)

    qualified = f"{catalog}.{schema}.{table}"
    print(f"  loading {table} ({row_count} rows)")

    token_hdr = _auth_header()
    volume_path = _ensure_volume(host, token_hdr, catalog, schema)
    print(f"    -> staging to {volume_path}/{csv_path.name}")
    _upload_to_volume(host, token_hdr, volume_path, csv_path)

    # Use CTAS with read_files() so Databricks auto-infers proper column types
    # (INT/DOUBLE/TIMESTAMP/STRING) from the CSV instead of leaving everything
    # as STRING. This is what makes downstream numeric and date arithmetic work.
    # CREATE OR REPLACE atomically swaps the table so reruns are safe.
    print("    -> CREATE OR REPLACE TABLE AS SELECT (with schema inference)")
    ctas_sql = (
        f"CREATE OR REPLACE TABLE {qualified} USING DELTA AS "
        f"SELECT * FROM read_files("
        f"'{volume_path}/{csv_path.name}', "
        f"format => 'csv', "
        f"header => true, "
        f"inferSchema => true, "
        f"nullValue => ''"
        f")"
    )
    _execute(host, warehouse_id, catalog, schema, ctas_sql)


def _ensure_catalog(host: str, warehouse_id: str, catalog: str) -> None:
    # The catalog is created up front by scripts/bootstrap_databricks.py via
    # the Unity Catalog REST API (it knows how to use Default Storage). This
    # function is a no-op now but kept for backward-compat with manual reruns.
    pass


def _ensure_schemas(
    host: str, warehouse_id: str, catalog: str, schemas: list[str]
) -> None:
    for sch in schemas:
        _execute(
            host,
            warehouse_id,
            catalog,
            sch,
            f"CREATE SCHEMA IF NOT EXISTS {catalog}.{sch}",
        )


def _grant_backend_perms(
    host: str,
    warehouse_id: str,
    catalog: str,
    schemas: list[str],
) -> None:
    """Grant the backend MI's service principal Unity Catalog read access.

    Bootstrap already adds the SP to the workspace and grants CAN_USE on the
    warehouse, but Unity Catalog has its own permission tree. Without these
    grants the backend would get NO_SUCH_CATALOG / PERMISSION_DENIED.
    """
    backend_app_id = os.environ.get("BACKEND_APPLICATION_ID")
    if not backend_app_id:
        print("(skipping catalog grants — BACKEND_APPLICATION_ID not set)")
        return
    principal = f"`{backend_app_id}`"
    print(f"Granting Unity Catalog read access on {catalog} to {backend_app_id}")
    _execute(
        host, warehouse_id, None, None,
        f"GRANT USE CATALOG ON CATALOG {catalog} TO {principal}",
    )
    for sch in schemas:
        _execute(
            host, warehouse_id, None, None,
            f"GRANT USE SCHEMA ON SCHEMA {catalog}.{sch} TO {principal}",
        )
        _execute(
            host, warehouse_id, None, None,
            f"GRANT SELECT ON SCHEMA {catalog}.{sch} TO {principal}",
        )


def main() -> None:
    host = _required_env("DATABRICKS_HOST")
    warehouse_id = _required_env("DATABRICKS_WAREHOUSE_ID")
    catalog = os.environ.get("DATABRICKS_CATALOG", "contoso_logistics")
    operational_schema = os.environ.get("DATABRICKS_SCHEMA", "operational")
    analytics_schema = os.environ.get("DATABRICKS_ANALYTICS_SCHEMA", "analytics")

    print(f"Loading into {catalog}.{operational_schema} + {catalog}.{analytics_schema}")
    print(f"  warehouse_id = {warehouse_id}")
    print(f"  host         = {host}")
    print()

    _ensure_catalog(host, warehouse_id, catalog)
    _ensure_schemas(host, warehouse_id, catalog, [operational_schema, analytics_schema])

    print("Operational tables:")
    for csv_path, table in OPERATIONAL_TABLES:
        _load_csv(host, warehouse_id, catalog, operational_schema, csv_path, table)

    print()
    print("Analytics tables:")
    for csv_path, table in ANALYTICS_TABLES:
        _load_csv(host, warehouse_id, catalog, analytics_schema, csv_path, table)

    print()
    _grant_backend_perms(
        host, warehouse_id, catalog, [operational_schema, analytics_schema]
    )

    print()
    print("Done.")


if __name__ == "__main__":
    main()

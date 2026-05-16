"""Load all seed CSVs into a local DuckDB file.

Why this exists
---------------
Lets a developer run the entire app offline — no Azure account, no
Databricks workspace, no Fabric tenant. Both the operational tables (used
by `InventoryConcierge`) and the analytics tables (used by
`AnalyticsAdvisor` *if you swap its tool for the local DuckDB query
function*) end up in one file:

    data/state/contoso_logistics.db

The operational table names match the Databricks Unity Catalog schema,
so the same SQL the agents emit at runtime works against either backend
without code changes.

Run:
    python data/load_to_local_duckdb.py
"""

from __future__ import annotations

import csv
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent
SEED_DIR = ROOT / "seed"
ANALYTICS_DIR = SEED_DIR / "analytics"
STATE_DIR = ROOT / "state"
DB_PATH = STATE_DIR / "contoso_logistics.db"

# (csv_path, table_name) — we load CSVs as TEXT first then CAST in views to
# stay schema-agnostic. The Databricks loader uses the same approach.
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


def _columns_from_header(csv_path: Path) -> list[str]:
    """Read the first CSV row to know the column names."""
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        return next(reader)


def _load_csv(con: duckdb.DuckDBPyConnection, csv_path: Path, table: str) -> int:
    """(Re)create `table` from `csv_path` using DuckDB's read_csv_auto."""
    if not csv_path.exists():
        print(f"  ! skipping {csv_path.name} — not found")
        return 0
    con.execute(f"DROP TABLE IF EXISTS {table}")
    con.execute(
        f"""
        CREATE TABLE {table} AS
        SELECT * FROM read_csv_auto('{csv_path.as_posix()}', header=True)
        """
    )
    count = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    print(f"  + {table:24s} {count:>6} rows")
    return count


def main() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    if DB_PATH.exists():
        DB_PATH.unlink()
    print(f"Building DuckDB at {DB_PATH}")
    con = duckdb.connect(str(DB_PATH))
    try:
        print("\nOperational tables:")
        for csv_path, table in OPERATIONAL_TABLES:
            _load_csv(con, csv_path, table)
        print("\nAnalytics tables:")
        for csv_path, table in ANALYTICS_TABLES:
            _load_csv(con, csv_path, table)
    finally:
        con.close()
    print("\nDone. Set DATABRICKS_HOST etc. in your .env to switch the agents")
    print("from this local DuckDB to a real Databricks SQL warehouse.")


if __name__ == "__main__":
    main()

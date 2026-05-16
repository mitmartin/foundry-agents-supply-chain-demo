# `data/` — Synthetic seed data + loaders

The repo ships with a synthetic data generator so the demo is
self-contained. No real Burger House data exists.

## Layout

```
data/
├── generate_synthetic_data.py        Generates 10 CSVs into seed/operational + seed/analytics
├── load_to_local_duckdb.py            Loads them into data/state/contoso_logistics.db
├── load_to_databricks.py              Loads them into a Databricks SQL warehouse via Statements REST
├── load_to_fabric_lakehouse.py        Uploads the analytics CSVs to a Fabric Lakehouse
├── seed/
│   ├── operational/                   Used by InventoryConcierge
│   │   ├── skus.csv                   Critical Eight SKUs
│   │   ├── locations.csv              Burger House DCs
│   │   ├── inventory_history.csv      6 months of hourly snapshots
│   │   ├── iot_readings.csv           Recent IoT shelf-sensor readings
│   │   ├── supplier_orders.csv        Open POs
│   │   └── demand_forecast.csv        7-day forecasts
│   └── analytics/                     Used by AnalyticsAdvisor (Fabric Data Agent)
│       ├── historical_sales.csv       3 yrs daily by SKU/location/customer
│       ├── demand_trends.csv          Weekly demand index + YoY
│       ├── customer_mix.csv           Monthly revenue/units share by QSR brand
│       └── sku_velocity.csv           Per-market velocity + stockout risk
├── supplier_ledger.json               Used by the supplier mock tool
└── state/                             (gitignored) Local DuckDB lives here
```

## Refreshing the synthetic data

```pwsh
$env:PYTHONIOENCODING = "utf-8"        # Windows console — required for ✓ chars
python data/generate_synthetic_data.py
```

Re-running is safe; it overwrites existing CSVs deterministically (the
random seed is hardcoded for reproducibility).

## Loading

| Loader | Target | Run when |
|---|---|---|
| `load_to_local_duckdb.py` | `data/state/contoso_logistics.db` | Local quickstart (Path A) |
| `load_to_databricks.py` | Databricks SQL warehouse | After `azd up` (Paths B and C) |
| `load_to_fabric_lakehouse.py` | OneLake DFS endpoint | Once, before creating the Fabric Data Agent |

All three are idempotent — they `DROP TABLE IF EXISTS` then `CREATE
TABLE` then batch INSERT.

## Schema notes

- All Databricks tables are `STRING` for portability — the agent code
  casts as needed. Add typed columns later if you want.
- `inventory_history` is partitioned by `as_of` date in the CSV but not
  in the loader (warehouse has no partitions on Serverless). For
  large-scale, switch to a Delta + partitioned write.

"""Supplier tools — mock supplier API + a `place_supplier_order` write tool.

The mock supplier API simulates capacity, lead-time, and pricing per supplier
based on the seed CSVs, with deterministic surcharges so the demo always
produces the same totals on stage. `place_supplier_order` writes to a JSON
ledger at `data/supplier_ledger.json` so the OpsDashboard can read it back.
"""

from __future__ import annotations

import csv
import json
import random
import string
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Any

from agent_framework import tool
from pydantic import Field

from backend.config import get_settings


_NOW = datetime(2026, 5, 4, 14, 0, tzinfo=timezone.utc)


def _ledger_path() -> Path:
    s = get_settings()
    return s.repo_root / "data" / "supplier_ledger.json"


def _load_skus() -> dict[str, dict[str, str]]:
    s = get_settings()
    out: dict[str, dict[str, str]] = {}
    with (s.seed_dir / "01_skus.csv").open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            out[row["sku_id"]] = row
    return out


def _supplier_capacity_state() -> dict[str, dict[str, Any]]:
    """Static demo capacity/lead-time profile per supplier."""
    return {
        "Prairie Proteins":       {"capacity_pct": 0.85, "lead_time_h": 24, "rush_surcharge_pct": 0.07},
        "Plainview Foods":           {"capacity_pct": 1.00, "lead_time_h": 48, "rush_surcharge_pct": 0.05},
        "Sunhill Bakery Co.": {"capacity_pct": 0.95, "lead_time_h": 36, "rush_surcharge_pct": 0.04},
        "Frostline Frozen":      {"capacity_pct": 1.00, "lead_time_h": 48, "rush_surcharge_pct": 0.03},
        "Polar Spud Co.":       {"capacity_pct": 0.90, "lead_time_h": 72, "rush_surcharge_pct": 0.06},
        "Crescent Beverages":         {"capacity_pct": 1.00, "lead_time_h": 48, "rush_surcharge_pct": 0.02},
        "PaperFresh":          {"capacity_pct": 0.70, "lead_time_h": 96, "rush_surcharge_pct": 0.10},  # constrained
        "Prairie Proteins":             {"capacity_pct": 0.85, "lead_time_h": 24, "rush_surcharge_pct": 0.07},
    }


@tool(approval_mode="never_require")
def get_supplier_quote(
    sku_id: Annotated[str, Field(description="SKU ID, e.g. 'BEEF-10-1'.")],
    qty_cases: Annotated[int, Field(description="Quantity in cases.")],
    rush: Annotated[bool, Field(description="True for rush/expedited delivery.")] = False,
) -> str:
    """Return a quote for `qty_cases` of `sku_id` from the SKU's primary supplier.

    Includes unit cost, supplier capacity check, lead time, and any rush surcharge.
    """
    skus = _load_skus()
    if sku_id not in skus:
        return json.dumps({"error": f"unknown sku {sku_id}"})
    sku = skus[sku_id]
    supplier = sku["supplier"]
    profile = _supplier_capacity_state().get(supplier, {"capacity_pct": 1.0, "lead_time_h": 48, "rush_surcharge_pct": 0.05})
    base_unit = float(sku["unit_cost_usd"])
    surcharge = profile["rush_surcharge_pct"] if rush else 0.0
    unit = round(base_unit * (1 + surcharge), 4)
    units_per_case = int(sku.get("pack_size") or 1)
    extended = round(unit * units_per_case * qty_cases, 2)

    fillable = int(qty_cases * profile["capacity_pct"])
    lead = profile["lead_time_h"] - (8 if rush else 0)
    eta = (_NOW + timedelta(hours=max(8, lead))).isoformat()

    return json.dumps(
        {
            "sku_id": sku_id,
            "supplier": supplier,
            "qty_requested": qty_cases,
            "qty_fillable": fillable,
            "unit_cost_usd": unit,
            "extended_usd": extended,
            "lead_time_hours": lead,
            "expected_delivery_ts": eta,
            "rush": rush,
            "capacity_note": (
                f"{supplier} is at {int(profile['capacity_pct']*100)}% of standard capacity"
                if profile["capacity_pct"] < 1.0
                else f"{supplier} at full capacity"
            ),
        },
        default=str,
        indent=2,
    )


@tool(approval_mode="never_require")
def place_supplier_order(
    sku_id: Annotated[str, Field(description="SKU ID to order.")],
    qty_cases: Annotated[int, Field(description="Quantity in cases.")],
    destination_dc: Annotated[str, Field(description="Destination DC, e.g. 'DC-CHI', 'DC-IND', 'DC-DET'.")],
    rush: Annotated[bool, Field(description="True for rush.")] = False,
    approved_by: Annotated[str, Field(description="Approver name or 'AUTO' if under HITL threshold.")] = "AUTO",
) -> str:
    """Place a supplier order — writes to the demo ledger and returns the PO record.

    Only call AFTER `get_supplier_quote` has been used to size the order and AFTER
    any required HITL approval has been obtained.
    """
    skus = _load_skus()
    if sku_id not in skus:
        return json.dumps({"error": f"unknown sku {sku_id}"})
    sku = skus[sku_id]
    supplier = sku["supplier"]
    profile = _supplier_capacity_state().get(supplier, {"capacity_pct": 1.0, "lead_time_h": 48, "rush_surcharge_pct": 0.05})
    base_unit = float(sku["unit_cost_usd"])
    unit = round(base_unit * (1 + (profile["rush_surcharge_pct"] if rush else 0.0)), 4)
    units_per_case = int(sku.get("pack_size") or 1)
    extended = round(unit * units_per_case * qty_cases, 2)
    lead = profile["lead_time_h"] - (8 if rush else 0)
    eta = (_NOW + timedelta(hours=max(8, lead))).isoformat()

    po_id = "PO-" + "".join(random.choices(string.digits, k=5))
    record = {
        "po_id": po_id,
        "supplier": supplier,
        "sku_id": sku_id,
        "qty_cases": int(qty_cases),
        "unit_cost_usd": unit,
        "extended_usd": extended,
        "destination_dc": destination_dc,
        "rush": bool(rush),
        "approved_by": approved_by,
        "ordered_ts": _NOW.isoformat(),
        "expected_delivery_ts": eta,
        "status": "OPEN",
    }

    p = _ledger_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    ledger = []
    if p.exists():
        try:
            ledger = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            ledger = []
    ledger.append(record)
    p.write_text(json.dumps(ledger, indent=2), encoding="utf-8")

    return json.dumps({"placed": True, **record}, default=str, indent=2)


TOOLS = [get_supplier_quote, place_supplier_order]

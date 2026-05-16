"""Generate believable synthetic Contoso Logistics supply-chain data.

Produces six CSVs in data/seed/:
    01_skus.csv               ~30 SKUs with cost / supplier / pack info
    02_locations.csv          ~28 restaurants (Chicago / Detroit / Indianapolis)
    03_inventory_history.csv  90 days hourly snapshots per location × Critical-Eight
    04_iot_readings.csv       Temperature + bin-weight readings
    05_supplier_orders.csv    Open + recent POs
    06_demand_forecast.csv    14-day forecast per location × SKU

The data is *internally consistent*: forecasts roughly match historical demand,
IoT temperature drops correlate with detected stockouts, and one location
(Burger House #4521 in Chicago) is engineered to be the demo's "hot spot" — beef
patties trending toward safety stock with the youth-soccer tournament weekend
ahead.

Run:
    python data/generate_synthetic_data.py
"""

from __future__ import annotations

import csv
import math
import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ----------------------------------------------------------------------------
# Configuration
# ----------------------------------------------------------------------------

SEED = 4521  # for repeatability — and a nod to the demo's hero location
DAYS_HISTORY = 90
DAYS_FORECAST = 14
HOURS_PER_DAY = 24
NOW = datetime(2026, 5, 4, 14, 0, 0, tzinfo=timezone.utc)

OUT = Path(__file__).resolve().parent / "seed"
OUT.mkdir(parents=True, exist_ok=True)

random.seed(SEED)

# ----------------------------------------------------------------------------
# SKU catalog
# ----------------------------------------------------------------------------

@dataclass
class Sku:
    sku_id: str
    name: str
    category: str
    pack_size: int
    pack_uom: str
    unit_cost_usd: float
    supplier: str
    lead_time_h: int
    is_critical_eight: bool
    daily_unit_demand_per_mega: float  # avg units consumed at a Mega-tier store


SKUS: list[Sku] = [
    # Proteins
    Sku("BEEF-10-1",  "Beef patty 10:1 (1.6 oz)",     "protein", 80, "case", 0.42, "Prairie Proteins",  48, True,  3200),
    Sku("BEEF-4-1",   "Beef patty 4:1 (4 oz)",        "protein", 40, "case", 1.05, "Prairie Proteins",  48, True,  900),
    Sku("BEEF-QP",    "Quarter-pound patty (premium)",        "protein", 40, "case", 1.18, "Plainview Foods",      72, False, 700),
    Sku("CHIX-NUG",   "Breaded chicken nugget (4-pc)",     "protein", 100,"case", 0.85, "Prairie Proteins",  48, True,  1100),
    Sku("CHIX-MCC",   "Chicken sandwich patty",              "protein", 60, "case", 0.62, "Prairie Proteins",  48, True,  650),
    Sku("BACON",      "Hardwood bacon",               "protein", 200,"case", 0.18, "Maplewood Pork Co.",   72, False, 380),
    Sku("SAUSAGE",    "Pork sausage patty",           "protein", 120,"case", 0.32, "Maplewood Pork Co.",   72, False, 420),
    Sku("EGG-FOLD",   "Folded egg",                   "protein", 144,"case", 0.28, "Plainview Foods",      72, False, 510),
    # Bakery
    Sku("BUN-REG",    "Regular bun",                  "bakery",  144,"case", 0.11, "Sunhill Bakery Co.",24, True,  3100),
    Sku("BUN-TRIPLE", "Triple-stack bun (3-piece)",        "bakery",  120,"case", 0.21, "Sunhill Bakery Co.",24, True,  900),
    Sku("BUN-QP",     "Quarter-pound bun",          "bakery",  120,"case", 0.16, "Northstar Bakery",     24, False, 700),
    Sku("BUN-BFAST",  "Breakfast biscuit / English muffin", "bakery",  144,"case", 0.13, "Northstar Bakery",     24, False, 850),
    # Frozen
    Sku("FRY-SHOE",   "Shoestring fry",               "frozen",  6,  "case", 8.40, "Frostline Frozen",  72, True,  650),
    Sku("FRY-THICK",  "Thick-cut fry",                "frozen",  6,  "case", 9.10, "Cascade Potato Co.",  96, False, 110),
    Sku("HASH-BROWN", "Hash brown patty",             "frozen",  240,"case", 0.16, "Frostline Frozen",  72, True,  720),
    Sku("PIE-APPLE",  "Apple pie (frozen)",           "frozen",  48, "case", 0.32, "Frostline Frozen",  72, False, 140),
    # Beverage (BIB syrup = bag-in-box)
    Sku("BIB-COLA",   "BIB syrup — Cola",              "beverage",4,  "case", 78.0, "Crescent Beverages",     24, True,  4),
    Sku("BIB-DIET",   "BIB syrup — Diet Cola",        "beverage",4,  "case", 78.0, "Crescent Beverages",     24, True,  3),
    Sku("BIB-SPRITE", "BIB syrup — Citrus Soda",           "beverage",4,  "case", 78.0, "Crescent Beverages",     24, False, 2.5),
    Sku("BIB-FANTA",  "BIB syrup — Orange Soda",     "beverage",4,  "case", 80.0, "Crescent Beverages",     24, False, 1.8),
    Sku("MILK",       "1% milk (8 oz)",               "beverage",60, "case", 0.55, "Pearlview Dairy",    48, False, 220),
    # Paper / packaging
    Sku("CUP-COLD-12","Cold cup 12 oz",               "paper",   1000,"case",0.06, "Clearco Cup",      48, False, 950),
    Sku("CUP-COLD-16","Cold cup 16 oz",               "paper",   1000,"case",0.07, "Clearco Cup",      48, True,  1400),
    Sku("CUP-COLD-21","Cold cup 21 oz",               "paper",   600, "case",0.09, "Clearco Cup",      48, False, 1100),
    Sku("CUP-COLD-30","Cold cup 30 oz",               "paper",   500, "case",0.12, "Clearco Cup",      48, False, 800),
    Sku("CUP-HOT-12", "Hot cup 12 oz",                "paper",   1000,"case",0.08, "Atlas Paper",         48, False, 480),
    Sku("LID-COLD",   "Cold cup lid (universal)",     "paper",   2000,"case",0.03, "Clearco Cup",      48, False, 4200),
    Sku("STRAW",      "Paper straw",                  "paper",   2400,"case",0.02, "PaperFresh",      72, False, 4200),
    Sku("NAPKIN",     "Napkin (8x9)",                 "paper",   6000,"case",0.01, "Forestworks Paper",48, True, 6500),
    Sku("BAG-PAPER",  "Carryout bag (medium)",        "paper",   500, "case",0.08, "Forestworks Paper",48, False, 950),
    Sku("WRAPPER",    "Sandwich wrapper",             "paper",   2000,"case",0.02, "Atlas Paper",         48, False, 3100),
]

# ----------------------------------------------------------------------------
# Locations
# ----------------------------------------------------------------------------

@dataclass
class Location:
    location_id: str
    customer: str
    store_number: str
    name: str
    city: str
    state: str
    market: str
    tier: str  # mega / high / standard / low
    weekly_transactions: int
    lat: float
    lon: float


def _make_locations() -> list[Location]:
    locs: list[Location] = []

    # Hero location — engineered for the demo's "hot spot"
    locs.append(Location("LOC-CHI-4521", "Burger House", "4521", "Burger House #4521 — Chicago Loop",
                         "Chicago", "IL", "Chicago", "mega", 9200, 41.8819, -87.6278))

    # Other Chicago Burger House
    locs.extend([
        Location(f"LOC-CHI-{n}", "Burger House", str(n), f"Burger House #{n} — Chicago",
                 "Chicago", "IL", "Chicago", t, vol, 41.85 + random.uniform(-0.15, 0.15), -87.65 + random.uniform(-0.15, 0.15))
        for n, t, vol in [
            (2118, "mega", 8800),
            (5512, "high", 5400),
            (3344, "high", 4800),
            (6601, "standard", 3100),
            (7710, "standard", 2400),
            (8810, "low", 1300),
            (9101, "standard", 2700),
            (9242, "high", 4200),
            (9988, "standard", 3300),
        ]
    ])

    # Detroit market
    locs.extend([
        Location(f"LOC-DET-{n}", "Burger House", str(n), f"Burger House #{n} — Detroit",
                 "Detroit", "MI", "Detroit", t, vol, 42.33 + random.uniform(-0.2, 0.2), -83.05 + random.uniform(-0.2, 0.2))
        for n, t, vol in [
            (6072, "mega", 8500),
            (6121, "high", 5200),
            (6244, "high", 4500),
            (6377, "standard", 3000),
            (6488, "standard", 2600),
            (6512, "low", 1100),
            (6699, "standard", 3400),
        ]
    ])

    # Indianapolis market
    locs.extend([
        Location(f"LOC-IND-{n}", "Burger House", str(n), f"Burger House #{n} — Indianapolis",
                 "Indianapolis", "IN", "Indianapolis", t, vol, 39.77 + random.uniform(-0.2, 0.2), -86.16 + random.uniform(-0.2, 0.2))
        for n, t, vol in [
            (3344, "high", 5100),
            (3401, "standard", 3000),
            (3528, "standard", 2700),
            (3702, "standard", 2300),
            (3811, "low", 1200),
            (3922, "high", 4400),
        ]
    ])

    # A few non-Burger House customers for variety
    locs.extend([
        Location("LOC-CHI-BK01", "Royal Burger Co.",     "01", "Royal Burger Co. #01 — Chicago",
                 "Chicago", "IL", "Chicago", "standard", 2900, 41.88, -87.63),
        Location("LOC-CHI-WN01", "Frosty's Diner",         "01", "Frosty's Diner #01 — Chicago",
                 "Chicago", "IL", "Chicago", "standard", 2400, 41.89, -87.62),
        Location("LOC-IND-CFA01","Cluck Express",     "01", "Cluck Express #01 — Indianapolis",
                 "Indianapolis", "IN", "Indianapolis", "high", 4900, 39.77, -86.16),
    ])

    return locs


LOCATIONS = _make_locations()

# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------

TIER_DEMAND_MULT = {"mega": 1.0, "high": 0.55, "standard": 0.30, "low": 0.12}
DOW_MULT = [0.92, 0.90, 0.97, 1.02, 1.12, 1.18, 1.05]  # Mon..Sun
HOUR_MULT = (
    [0.05] * 5            # 0-4
    + [0.20, 0.35, 0.55, 0.65, 0.55, 0.50, 0.65, 1.10, 1.20, 0.95, 0.75, 0.80,
       0.95, 1.10, 0.85, 0.50, 0.30, 0.20, 0.10]   # 5-23
)


_HOUR_MULT_SUM = sum(HOUR_MULT)


def _demand_per_hour(sku: Sku, loc: Location, dt: datetime, *, lift: float = 1.0) -> float:
    base = sku.daily_unit_demand_per_mega * TIER_DEMAND_MULT[loc.tier]
    base *= DOW_MULT[dt.weekday()]
    base *= HOUR_MULT[dt.hour] / _HOUR_MULT_SUM  # normalize so daily total ≈ base
    base *= lift
    base *= random.uniform(0.85, 1.15)
    return max(0.0, base)


def _safety_stock(sku: Sku, loc: Location) -> float:
    """2 days of demand at this tier."""
    daily = sku.daily_unit_demand_per_mega * TIER_DEMAND_MULT[loc.tier]
    return round(daily * 2 / sku.pack_size, 2)


# Hero adjustments — engineer the "hot spot" demo moment.
HERO_LOCATION = "LOC-CHI-4521"
HERO_SKUS = {"BEEF-10-1", "BUN-REG", "CUP-COLD-16"}
# Tournament-affected Chicago Burger House stores beyond the headline hero.
# These also dip on the same 3 SKUs (less severely) so the reorder plan
# spans multiple stores and the dollar total clears the $50k HITL gate.
HERO_RIPPLE_LOCATIONS = {"LOC-CHI-2118", "LOC-CHI-5512", "LOC-CHI-3344"}


def _lift_for(loc: Location, sku: Sku, dt: datetime) -> float:
    """Apply demo-specific lifts: weekend tournament around 'now' for hero."""
    # Soccer tournament Sat/Sun bumps Chicago demand 1.25x for Critical Eight
    if loc.market == "Chicago" and sku.is_critical_eight and dt.weekday() in (5, 6):
        if (NOW - dt).days < 14:
            return 1.25
    # Hero location runs ~1.10 baseline above peers (always-busy)
    if loc.location_id == HERO_LOCATION:
        return 1.10
    return 1.0


# ----------------------------------------------------------------------------
# Writers
# ----------------------------------------------------------------------------

def write_skus() -> None:
    fp = OUT / "01_skus.csv"
    with fp.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["sku_id", "name", "category", "pack_size", "pack_uom",
                    "unit_cost_usd", "supplier", "lead_time_h", "is_critical_eight"])
        for s in SKUS:
            w.writerow([s.sku_id, s.name, s.category, s.pack_size, s.pack_uom,
                        f"{s.unit_cost_usd:.2f}", s.supplier, s.lead_time_h,
                        int(s.is_critical_eight)])
    print(f"  ✓ {fp.name:30s} {len(SKUS):>4} rows")


def write_locations() -> None:
    fp = OUT / "02_locations.csv"
    with fp.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["location_id", "customer", "store_number", "name", "city",
                    "state", "market", "tier", "weekly_transactions", "lat", "lon"])
        for L in LOCATIONS:
            w.writerow([L.location_id, L.customer, L.store_number, L.name, L.city,
                        L.state, L.market, L.tier, L.weekly_transactions,
                        f"{L.lat:.4f}", f"{L.lon:.4f}"])
    print(f"  ✓ {fp.name:30s} {len(LOCATIONS):>4} rows")


def write_inventory_history() -> None:
    """Hourly snapshots for past DAYS_HISTORY days for Critical Eight × all locations.
    Simulates: starting inventory → consumption per hour → daily restock at 02:00.
    Hero engineering: in the final 6h before NOW, the 3 HERO_SKUS at HERO_LOCATION
    are forced down to ~15-25% of safety stock so the demo has a clear hot spot."""
    fp = OUT / "03_inventory_history.csv"
    crit = [s for s in SKUS if s.is_critical_eight]
    rows_written = 0
    with fp.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ts", "location_id", "sku_id", "on_hand_units", "safety_stock_units"])
        for L in LOCATIONS:
            for s in crit:
                # Start with ~6 days of stock so we don't bottom out in the warm-up
                on_hand = s.daily_unit_demand_per_mega * TIER_DEMAND_MULT[L.tier] * 6
                ss = _safety_stock(s, L) * s.pack_size  # units
                # Iterate from oldest day down to and INCLUDING the current day (d=0).
                for d in range(DAYS_HISTORY, -1, -1):
                    for h in range(HOURS_PER_DAY):
                        dt = NOW - timedelta(days=d, hours=(HOURS_PER_DAY - h))
                        if dt > NOW:
                            continue  # don't write future rows on current day
                        consumed = _demand_per_hour(s, L, dt, lift=_lift_for(L, s, dt))
                        on_hand = max(0, on_hand - consumed)
                        # Daily restock at 02:00 to ~5 days demand — keeps healthy ~2.5x safety.
                        # Skip restock on day 0 so stores show natural draw-down by NOW.
                        if h == 2 and d > 0:
                            target = s.daily_unit_demand_per_mega * TIER_DEMAND_MULT[L.tier] * 5
                            on_hand = max(on_hand, target)
                        # Hero engineering — force the hot spot in the final 6h.
                        # Headline hero: deepest shortage at LOC-CHI-4521 (~15-25% of safety).
                        # Ripple stores: same 3 SKUs at ~30-45% of safety so the plan spans
                        # multiple stores and the dollar total clears the HITL gate.
                        in_window = (NOW - dt) <= timedelta(hours=6)
                        if in_window and s.sku_id in HERO_SKUS:
                            if L.location_id == HERO_LOCATION:
                                target = ss * random.uniform(0.15, 0.25)
                                on_hand = min(on_hand, target)
                            elif L.location_id in HERO_RIPPLE_LOCATIONS:
                                target = ss * random.uniform(0.30, 0.45)
                                on_hand = min(on_hand, target)
                        # Write only every 4 hours to keep file manageable
                        if h % 4 == 0:
                            w.writerow([dt.isoformat(), L.location_id, s.sku_id,
                                        round(on_hand, 1), round(ss, 1)])
                            rows_written += 1
    print(f"  ✓ {fp.name:30s} {rows_written:>4} rows")


def write_iot_readings() -> None:
    """24h of IoT temp + bin-weight readings for every location, plus a clear
    'low stock' signal at the hero location for hero SKUs over the last 6h."""
    fp = OUT / "04_iot_readings.csv"
    rows_written = 0
    with fp.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ts", "location_id", "sensor_id", "sensor_type",
                    "sku_id", "value", "unit", "alert"])
        for L in LOCATIONS:
            for hr in range(72, 0, -1):
                dt = NOW - timedelta(hours=hr)
                # Cooler temp
                temp = round(random.gauss(36.5, 1.2), 2)  # °F
                alert = "OK" if 33 <= temp <= 40 else "WARN"
                w.writerow([dt.isoformat(), L.location_id, f"COOLER-{L.location_id}-01",
                            "temperature", "", temp, "F", alert])
                rows_written += 1
                # Critical-eight bin weights (subset for size)
                for s in [s for s in SKUS if s.is_critical_eight][:6]:
                    base_qty = s.daily_unit_demand_per_mega * TIER_DEMAND_MULT[L.tier] * 1.5
                    qty = max(0, random.gauss(base_qty * (1 - hr / 240), base_qty * 0.05))
                    # Hero injection: tank the hero SKUs for the hero loc in the last 6h
                    if L.location_id == HERO_LOCATION and s.sku_id in HERO_SKUS and hr <= 6:
                        qty = qty * 0.18
                    safety = _safety_stock(s, L) * s.pack_size
                    al = "LOW" if qty < safety else "OK"
                    w.writerow([dt.isoformat(), L.location_id, f"BIN-{L.location_id}-{s.sku_id}",
                                "bin_weight", s.sku_id, round(qty, 1), "units", al])
                    rows_written += 1
    print(f"  ✓ {fp.name:30s} {rows_written:>4} rows")


def write_supplier_orders() -> None:
    """Recent + open POs for the past 30 days + a few open ones."""
    fp = OUT / "05_supplier_orders.csv"
    rows_written = 0
    suppliers = sorted({s.supplier for s in SKUS})
    with fp.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["po_id", "supplier", "sku_id", "qty_cases", "unit_cost_usd",
                    "extended_usd", "ordered_ts", "expected_delivery_ts",
                    "status", "destination_dc"])
        po_seq = 87000
        for d in range(30, 0, -1):
            ordered_ts = NOW - timedelta(days=d, hours=random.randint(8, 17))
            for sup in suppliers:
                if random.random() > 0.55:
                    continue
                po_seq += 1
                # 2-4 lines per PO from this supplier
                lines = random.sample([s for s in SKUS if s.supplier == sup],
                                      k=min(random.randint(2, 4),
                                            len([s for s in SKUS if s.supplier == sup])))
                for s in lines:
                    qty = random.randint(4, 30)
                    ext = round(qty * s.pack_size * s.unit_cost_usd, 2)
                    eta = ordered_ts + timedelta(hours=s.lead_time_h)
                    status = "DELIVERED" if eta < NOW - timedelta(hours=2) else (
                              "IN_TRANSIT" if eta < NOW + timedelta(hours=12) else "OPEN")
                    dc = random.choice(["DC-CHI", "DC-DET", "DC-IND"])
                    w.writerow([f"PO-{po_seq}", sup, s.sku_id, qty,
                                f"{s.unit_cost_usd:.2f}", f"{ext:.2f}",
                                ordered_ts.isoformat(), eta.isoformat(), status, dc])
                    rows_written += 1
    print(f"  ✓ {fp.name:30s} {rows_written:>4} rows")


def write_demand_forecast() -> None:
    """Per location × SKU for the next DAYS_FORECAST days."""
    fp = OUT / "06_demand_forecast.csv"
    rows_written = 0
    with fp.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["forecast_ts", "location_id", "sku_id", "forecast_units",
                    "confidence", "model_version"])
        for L in LOCATIONS:
            for s in SKUS:
                for d in range(DAYS_FORECAST):
                    dt = (NOW + timedelta(days=d)).replace(hour=0, minute=0, second=0, microsecond=0)
                    daily = sum(_demand_per_hour(s, L, dt.replace(hour=h),
                                                 lift=_lift_for(L, s, dt.replace(hour=h)))
                                for h in range(24))
                    confidence = round(random.uniform(0.78, 0.95), 2)
                    if not s.is_critical_eight:
                        confidence = round(random.uniform(0.65, 0.85), 2)
                    w.writerow([dt.isoformat(), L.location_id, s.sku_id,
                                round(daily, 1), confidence, "v2026.04"])
                    rows_written += 1
    print(f"  ✓ {fp.name:30s} {rows_written:>4} rows")


# ----------------------------------------------------------------------------
# Analytics CSVs (consumed by the Fabric Data Agent path)
# ----------------------------------------------------------------------------
#
# These four files live in `data/seed/analytics/` and are uploaded to a
# Microsoft Fabric Lakehouse by `data/load_to_fabric_lakehouse.py`. The
# AnalyticsAdvisor agent never touches them directly — it asks the Fabric
# Data Agent natural-language questions, which translates them to SQL/DAX
# over the Lakehouse semantic layer.
#
# We model three QSR customers so demos can ask "which customer grew
# fastest?" or "what's our customer mix?" and get believable answers.

ANALYTICS_OUT = OUT / "analytics"
QSR_CUSTOMERS = [
    ("Burger House",  0.62),  # name, share-of-revenue weight
    ("Chicken Coop",  0.24),
    ("Pizza Pier",    0.14),
]


def write_historical_sales() -> None:
    """Three years of daily sales aggregated to (date, location, SKU, customer).

    Volume scales with the location tier and the customer's revenue weight.
    A small upward time-trend on Burger House and a downward trend on Pizza
    Pier give the YoY analytics queries something interesting to find.
    """
    ANALYTICS_OUT.mkdir(parents=True, exist_ok=True)
    fp = ANALYTICS_OUT / "historical_sales.csv"
    rows_written = 0
    today = NOW.date()
    start = today - timedelta(days=365 * 3)
    with fp.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "location_id", "sku_id", "qsr_customer",
                    "units_sold", "revenue_usd"])
        for L in LOCATIONS:
            for s in SKUS:
                if not s.is_critical_eight:
                    continue
                base_daily = s.daily_unit_demand_per_mega * TIER_DEMAND_MULT[L.tier]
                for d in range(0, 365 * 3, 7):  # weekly samples to keep file < ~50k rows
                    dt = start + timedelta(days=d)
                    week_units_total = base_daily * 7 * random.uniform(0.85, 1.15)
                    age_years = (today - dt).days / 365.0
                    for customer, weight in QSR_CUSTOMERS:
                        trend = 1.0
                        if customer == "Burger House":
                            trend = 1.0 + (3 - age_years) * 0.04   # gently growing
                        elif customer == "Pizza Pier":
                            trend = 1.0 + (3 - age_years) * -0.03  # gently declining
                        units = round(week_units_total * weight * trend, 1)
                        revenue = round(units * (s.unit_cost_usd * 2.4), 2)  # ~58% GM
                        w.writerow([dt.isoformat(), L.location_id, s.sku_id,
                                    customer, units, revenue])
                        rows_written += 1
    print(f"  ✓ analytics/{fp.name:24s} {rows_written:>5} rows")


def write_demand_trends() -> None:
    """Weekly demand index per SKU × customer, with year-over-year delta."""
    fp = ANALYTICS_OUT / "demand_trends.csv"
    rows_written = 0
    weeks = 52
    with fp.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["week", "sku_id", "qsr_customer", "demand_index", "yoy_pct"])
        for s in SKUS:
            if not s.is_critical_eight:
                continue
            for customer, _ in QSR_CUSTOMERS:
                for wk in range(weeks):
                    dt = NOW.date() - timedelta(weeks=(weeks - wk))
                    season = 1.0 + 0.15 * math.sin(2 * math.pi * wk / 52)  # +/-15% seasonal
                    demand_index = round(100 * season * random.uniform(0.95, 1.05), 1)
                    if customer == "Burger House":
                        yoy = round(random.uniform(2.0, 7.5), 1)
                    elif customer == "Pizza Pier":
                        yoy = round(random.uniform(-6.0, -1.0), 1)
                    else:
                        yoy = round(random.uniform(-1.5, 3.5), 1)
                    w.writerow([dt.isoformat(), s.sku_id, customer, demand_index, yoy])
                    rows_written += 1
    print(f"  ✓ analytics/{fp.name:24s} {rows_written:>5} rows")


def write_customer_mix() -> None:
    """Monthly revenue + units share by QSR customer for the last 24 months."""
    fp = ANALYTICS_OUT / "customer_mix.csv"
    rows_written = 0
    months = 24
    with fp.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["month", "qsr_customer", "revenue_share_pct", "units_share_pct"])
        for m in range(months):
            dt = (NOW.replace(day=1) - timedelta(days=30 * (months - m))).date()
            # Drift weights slightly month-over-month so the trend is visible
            drift = 1.0 + (m - months / 2) * 0.005
            raw_weights = []
            for customer, weight in QSR_CUSTOMERS:
                if customer == "Burger House":
                    raw_weights.append(weight * drift)
                elif customer == "Pizza Pier":
                    raw_weights.append(weight * (2 - drift))
                else:
                    raw_weights.append(weight)
            total = sum(raw_weights)
            for (customer, _), rw in zip(QSR_CUSTOMERS, raw_weights):
                share = round(100 * rw / total, 2)
                units_share = round(share * random.uniform(0.95, 1.05), 2)
                w.writerow([dt.isoformat(), customer, share, units_share])
                rows_written += 1
    print(f"  ✓ analytics/{fp.name:24s} {rows_written:>5} rows")


def write_sku_velocity() -> None:
    """Per SKU × market: avg daily units, p50 lead time, modeled stockout risk."""
    fp = ANALYTICS_OUT / "sku_velocity.csv"
    rows_written = 0
    with fp.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["sku_id", "market", "avg_daily_units", "p50_lead_time_days",
                    "stockout_risk_pct"])
        markets = sorted({L.market for L in LOCATIONS})
        for s in SKUS:
            if not s.is_critical_eight:
                continue
            for market in markets:
                avg_daily = round(
                    s.daily_unit_demand_per_mega * random.uniform(0.4, 0.9),
                    1,
                )
                lead_days = round(s.lead_time_h / 24.0 * random.uniform(0.85, 1.2), 1)
                # Higher stockout risk for shorter shelf-life proteins/bakery
                base_risk = {"protein": 8, "bakery": 12, "frozen": 4,
                             "packaging": 3, "condiment": 2}.get(s.category, 5)
                risk = round(base_risk * random.uniform(0.7, 1.4), 1)
                w.writerow([s.sku_id, market, avg_daily, lead_days, risk])
                rows_written += 1
    print(f"  ✓ analytics/{fp.name:24s} {rows_written:>5} rows")


def main() -> None:
    print("Generating Contoso Logistics synthetic data...")
    print(f"  output dir: {OUT}")
    print()
    print("Operational data (consumed directly by the InventoryConcierge):")
    write_skus()
    write_locations()
    write_inventory_history()
    write_iot_readings()
    write_supplier_orders()
    write_demand_forecast()
    print()
    print("Analytics data (consumed by the Fabric Data Agent / AnalyticsAdvisor):")
    write_historical_sales()
    write_demand_trends()
    write_customer_mix()
    write_sku_velocity()
    print()
    print("✅ Done.")


if __name__ == "__main__":
    main()

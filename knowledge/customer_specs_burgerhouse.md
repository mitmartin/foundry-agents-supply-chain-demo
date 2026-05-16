# Customer Specification — Burger House USA

**Customer:** Burger House USA, LLC
**Account owner:** Contoso Logistics Customer Success — Burger House National Team
**Contract version:** Master Distribution Agreement — Rev. 11
**Stores covered (this demo):** 25 corporate-owned + franchise stores in the
Chicago, Detroit, and Indianapolis DMAs.

## 1. Service standards

| Metric | Commitment | Measurement |
|---|---|---|
| On-time delivery | 99.5% within 30-min window | Per-stop scan |
| In-full delivery | 99.0% line fill at restaurant | Per-PO |
| Outage incidents | < 1 per 1,000 deliveries | "86'd" SKUs reported by store |
| Cold chain compliance | 100% within spec | IoT temperature traces |
| Invoice accuracy | 99.8% | Customer audit |

## 2. Restaurant tier definitions

| Tier | Volume / week | Examples (this demo) |
|---|---|---|
| **Mega** | > 8,000 transactions | #4521 (Chicago Loop), #2118 (O'Hare), #6072 (Detroit DT) |
| **High** | 4,000 – 8,000 | #3344 (Indianapolis Speedway), #5512 (Naperville) |
| **Standard** | 1,500 – 4,000 | most stores |
| **Low** | < 1,500 | #8810 (rural IN) |

Tier drives delivery cadence and on-site safety stock targets.

## 3. SKU mix

Burger House restaurants in this footprint receive ~140 SKUs across the categories:

- **Proteins** — beef patties (10:1, 4:1, Quarter-pound), chicken nugget, Chicken sandwich,
  bacon, sausage, eggs, fish
- **Bakery** — regular bun, Triple-stack bun (3-piece), Breakfast biscuit, English muffin,
  artisan roll
- **Frozen** — fries (shoestring, thick), hash browns, pies
- **Beverage** — BIB syrup (Cola, Diet Cola, Citrus Soda, Orange Soda, Fruit Punch),
  juice, milk
- **Paper / packaging** — cups (12/16/21/30 oz), lids, straws, napkins, bags,
  cartons, wrappers
- **Condiments** — ketchup, mustard, mayo, special sauce packets

Out of those ~140 SKUs, 12 are designated "**Critical Eight**" (yes, 12 — naming
is historical). An outage on any of them triggers a Sev-2 incident:

beef patty 10:1, beef patty 4:1, regular bun, Triple-stack bun, chicken nugget, Chicken sandwich,
shoestring fry, hash brown, BIB cola syrup, BIB Diet Cola, 16-oz cold cup,
napkins.

## 4. On-site safety stock targets

For each Critical Eight SKU at each restaurant, Contoso Logistics maintains the safety stock
formula:

```
safety_stock = max(2 days demand, 1.5 × average daily sigma)
```

The `InventoryAnalyst` agent uses this when reading IoT readings to flag
locations approaching the threshold.

## 5. Order patterns

Burger House restaurants order via the customer's POS-integrated system three times
per week (Mon / Wed / Fri). Contoso Logistics receives the order file via EDI 850 and confirms
within 4 hours.

## 6. Recall handling

Per [`recall_procedures.md`](./recall_procedures.md), all Burger House-impacting
holds escalate immediately to the National Team and the customer's Brand
Protection group. Burger House requires:

- Notification within 1 hour of supplier alert (more aggressive than Contoso Logistics standard)
- Daily executive briefing until closure
- Lot-level traceability report within 24 hours

## 7. Reporting cadence

| Report | Cadence | Recipient |
|---|---|---|
| Daily ops scorecard | Daily 07:00 CT | Customer ops lead |
| Weekly business review | Weekly Tuesday | Customer SC team |
| Monthly business review | Monthly | Customer SC + Contoso Logistics VP |
| Quarterly business review | Quarterly | Joint exec |

The agent platform automates the daily ops scorecard via the `daily_digest_workflow`.

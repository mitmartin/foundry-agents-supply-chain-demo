# Contoso Logistics Supplier Service Level Agreements (SLA)

**Version:** 4.2 — effective FY26 Q1
**Owner:** Contoso Logistics Strategic Sourcing
**Audience:** Supply Operations, Procurement, Customer Success

This document codifies the service levels Contoso Logistics maintains with our Tier 1 protein,
bakery, paper, and beverage suppliers across North America.

## 1. Order acceptance windows

| Supplier | Category | Cutoff (CT) | Lead time | Min order |
|---|---|---|---|---|
| Prairie Proteins | Beef patties (4:1, 10:1) | 14:00 daily | 48 h | 1 pallet (40 cases) |
| Plainview Foods / Excel-Cut | Beef patties (10:1 frozen) | 12:00 daily | 72 h | 2 pallets |
| Prairie Proteins | Chicken (chicken nuggets, Chicken sandwich) | 14:00 daily | 48 h | 1 pallet |
| Sunhill Bakery Co. | Buns (regular, sesame, Triple-stack, brioche) | 16:00 daily | 24 h | 1 rack (24 trays) |
| Northstar Bakery | Buns (regular, Triple-stack) | 16:00 daily | 24 h | 1 rack |
| Frostline Frozen | Frozen fries (shoestring, thick-cut) | 11:00 daily | 72 h | 1 pallet |
| Cascade Potato Co. | Frozen fries (alternate) | 11:00 daily | 96 h | 2 pallets |
| Crescent Beverages | Bag-in-box syrup (cola, diet, lemon-lime, orange) | 10:00 daily | 24 h | 1 case (4 BIBs) |
| Clearco Cup | Cold cups (16/21/30 oz), lids | 17:00 daily | 48 h | 1 pallet |
| Atlas Paper | Hot cups, napkins | 17:00 daily | 48 h | 1 pallet |
| Forestworks Paper | Napkins, towels | 17:00 daily | 48 h | 1 pallet |

> **Cutoff rule.** Orders submitted **after** the supplier cutoff are rolled to the
> next business day. Always include a 4-hour safety buffer when planning.

## 2. Fill rate commitments

| Tier | Commitment | Penalty if missed |
|---|---|---|
| Tier 1 (Prairie Proteins, Sunhill, Frostline, Crescent Beverages) | 99.0% line fill | Credit = 2× shortfall margin |
| Tier 2 (Plainview Foods, Northstar Bakery, Cascade Potato) | 97.5% line fill | Credit = 1× shortfall margin |
| Tier 3 (regional, all others) | 95.0% line fill | Best-effort, no credit |

A "line" = one SKU on one PO. Partial fills count proportionally.

## 3. Quality holds

If a supplier issues a quality hold (FSMA recall, temperature excursion, foreign
object) Contoso Logistics invokes [`recall_procedures.md`](./recall_procedures.md) §2 within
30 minutes of notification. All affected lots must be:

1. Quarantined in DC inventory (status = `HOLD`)
2. Pulled from outbound staging
3. Reported to affected customers within 2 hours

## 4. Pricing change notifications

- **Standard:** 60-day written notice via supplier portal
- **Commodity-linked (beef, wheat, paper):** monthly index update, 7-day notice
- **Force majeure:** immediate, with documented justification

Procurement reviews any single-SKU change > 8% MoM and any basket change > 4% MoM.

## 5. Capacity reservations

For seasonal volume swings (Q2 grilling, Q4 holiday), Contoso Logistics reserves capacity with
Tier 1 suppliers via blanket POs issued **45 days ahead of season start**. The
ProcurementPlanner agent flags any SKU whose 4-week forecast exceeds 110% of the
reserved capacity.

## 6. Escalation contacts

| Issue | First contact | Escalation |
|---|---|---|
| Order acceptance / cutoff | Supplier OCS rep | Contoso Logistics Sourcing Manager |
| Quality hold | Supplier QA hotline | Contoso Logistics VP Quality + Customer SC lead |
| Pricing dispute | Supplier KAM | Contoso Logistics Strategic Sourcing Director |
| Capacity shortfall | Supplier S&OP lead | Contoso Logistics Chief Supply Officer |

## 7. Related documents

- [`recall_procedures.md`](./recall_procedures.md)
- [`customer_specs_burgerhouse.md`](./customer_specs_burgerhouse.md)
- [`contoso_ops_handbook.md`](./contoso_ops_handbook.md)

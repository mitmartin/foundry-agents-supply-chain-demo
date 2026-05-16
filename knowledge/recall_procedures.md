# Contoso Logistics Recall & Quality Hold Procedures

**Version:** 3.1
**Owner:** Contoso Logistics VP Quality
**Regulatory basis:** FSMA §204, USDA-FSIS Directive 8080.1

When a supplier or Contoso Logistics Quality identifies a contaminated, mislabeled, or otherwise
unsellable lot, Contoso Logistics executes the following steps to protect customers and limit
exposure.

## 1. Trigger conditions

A recall or hold is triggered by any of:

- Supplier-issued recall notice (Class I, II, or III)
- USDA / FDA public alert affecting a SKU we distribute
- Internal lab result outside spec (pathogen, allergen, temperature)
- Customer complaint cluster (≥ 3 reports of the same defect within 24 h)
- Cold-chain breach detected by IoT temperature sensor

## 2. First 30 minutes

| Minute | Action | Owner |
|---|---|---|
| 0 | Log incident in Quality Tracker; assign incident ID | DC Quality Lead |
| 5 | Set inventory status = `HOLD` for all affected lots | Inventory Ops |
| 10 | Pull all affected lots from outbound staging | DC Operations |
| 15 | Notify Contoso Logistics Customer Success leads for affected customers | Quality Lead |
| 20 | Open bridge call with supplier QA | VP Quality |
| 30 | First customer notification sent (template QC-N-01) | Customer Success |

## 3. Hours 1 — 4

- Identify all DCs with affected lots (cross-reference lot codes against shipments
  in the last 14 days)
- Compute downstream exposure: which restaurants received affected product, by
  delivery date and shipment ID
- Coordinate with customer to determine recall depth (consumer-level vs.
  restaurant-level vs. DC-only)
- Prepare reverse-logistics plan with the carrier (Contoso Logistics does not run trucks but
  coordinates with the customer's nominated 3PL)

## 4. Day 1 — 7 (containment)

- Daily standup at 09:00 CT until incident closed
- Track recovery rate (% of affected product retrieved or destroyed)
- File initial 7-day report with USDA-FSIS or FDA as applicable
- Document corrective and preventive actions (CAPA) with the supplier

## 5. Closure criteria

A recall is closed when **all** of the following are true:

1. Recovery rate ≥ 95% (or the regulator-approved alternative)
2. Root cause documented and CAPA verified
3. All affected customers have signed acknowledgment
4. Final report filed with the regulator
5. Lessons-learned circulated to Sourcing + Quality

## 6. Roles in a recall

| Role | Person | Responsibilities |
|---|---|---|
| Incident Commander | VP Quality | Owns the bridge, declares closure |
| Customer Liaison | Customer Success Lead | Single point of contact to the customer |
| Supplier Liaison | Strategic Sourcing Manager | Single point of contact to the supplier |
| Ops Lead | DC GM (per DC) | Physical containment |
| Comms Lead | Corporate Affairs | External / press response if needed |

## 7. Agent involvement

The `InventoryConcierge` agent must:

- Refuse to suggest reorders for any SKU with status = `HOLD`
- Surface any active hold on the location/SKU when answering inventory questions
- Cite the incident ID and the time the hold was set

The `ProcurementPlanner` agent must:

- Treat held lots as unavailable inventory (do not net them against forecast demand)
- Add a flag `requires_quality_review = true` on any plan touching an SKU under hold

## 8. Related documents

- [`supplier_sla.md`](./supplier_sla.md)
- [`customer_specs_burgerhouse.md`](./customer_specs_burgerhouse.md)

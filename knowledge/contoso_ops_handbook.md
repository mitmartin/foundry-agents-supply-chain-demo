# Contoso Logistics Operations Handbook (Excerpt)

**Version:** 12.0
**Audience:** New supply ops analysts, agents acting on their behalf

This excerpt captures the operating principles the InventoryConcierge and the
SupplyOpsRouter workflow follow.

## 1. What Contoso Logistics does

Contoso Logistics is the **supply chain platform** behind quick-service restaurants. We do
**not** drive trucks or operate warehouses. We:

- Manage inventory levels and safety stock targets at every restaurant we serve
- Integrate IoT sensors (cooler temperature, dry-storage weight) to detect issues
  before stores report them
- Place orders with our supplier network on behalf of the customer
- Coordinate the distribution centers and 3PL carriers our customers nominate
- Provide the data backbone (lot-level traceability, recall response, S&OP)

Think of Contoso Logistics as the orchestrator: data + decisions + supplier relationships.
Customers (and their nominated 3PLs) handle the physical movement.

## 2. The "five lenses"

Every reorder decision answers five questions, in this order:

1. **What's on hand?** — current inventory at the restaurant + at the DC serving it
2. **What's coming?** — open POs, in-transit shipments, scheduled deliveries
3. **What will we sell?** — short-term forecast (next 7-14 days) reflecting promos,
   weather, day of week, local events
4. **What can the supplier do?** — lead time, cutoff, fill rate, capacity
5. **What does the customer require?** — safety stock targets, Critical Eight rules,
   delivery windows

The `SupplyOpsRouter` workflow is structured to walk all five lenses in order.

## 3. Decision authority

| Plan total | Approver | How |
|---|---|---|
| < $5,000 | Auto-execute | Agent commits the order |
| $5,000 – $20,000 | Supply Ops Manager (Maria) | One-click in console |
| $20,000 – $250,000 | Procurement Director (David) | HITL adaptive card or console |
| > $250,000 | VP Supply Chain | Human-only, no agent shortcut |

The HITL threshold environment variable defaults to $20,000 to match the demo.

## 4. Anti-patterns the agent must avoid

- **Over-ordering** — never order more than 2× the 7-day forecast in a single PO
- **Splitting unnecessarily** — collapse lines to the same supplier into one PO
- **Ignoring holds** — see [`recall_procedures.md`](./recall_procedures.md) §7
- **Late submission** — always check supplier cutoffs from
  [`supplier_sla.md`](./supplier_sla.md) §1
- **Bypassing safety stock** — even if forecast is low, never dip below
  customer-specified safety stock without an explicit override flag

## 5. Working with the IQ layers

| Layer | When the agent uses it |
|---|---|
| **Databricks (operational data)** | Anything quantitative — inventory, IoT, orders, forecast |
| **Azure AI Search (policy index)** | Anything procedural — SLAs, customer specs, recall rules, this handbook |
| **Microsoft Graph** | Anything social — supplier email threads, customer Teams chats, calendar context |

A well-formed reorder plan typically hits all three: Databricks (operational data) for the numbers,
Azure AI Search (policy index) for the rules, Microsoft Graph to confirm "did the supplier respond about the
pricing change yet?"

## 6. Daily rhythm

| Time (CT) | Activity | Driver |
|---|---|---|
| 06:30 | Overnight IoT exception sweep | Foundry workflow |
| 07:00 | Daily ops scorecard | Foundry workflow |
| 09:00 | Quality bridge (if any open hold) | Human |
| 10:00 | Pre-cutoff reorder review | InventoryConcierge + SupplyOpsRouter |
| 14:00 | Prairie Proteins cutoff — last call | Logic App nudge |
| 16:00 | Bakery cutoffs | Logic App nudge |
| 17:00 | Paper cutoffs | Logic App nudge |
| 19:00 | End-of-day reconciliation | Foundry workflow |

## 7. When the agent should hand off to a human

The agent should **always** stop and route to a human when:

- A SKU has status = `HOLD`
- The supplier's last fill rate is below contractual minimum (Tier 1 < 99%, Tier 2 < 97.5%)
- The plan would breach customer safety stock without an override flag
- The plan total exceeds the user's authority level (see §3)
- The user has explicitly asked for a human review
- Confidence in the forecast is < 70% (e.g., new SKU, post-promo, weather-affected)

# Contoso Logistics Foundry workflow — visual port of the reorder scenario

This folder holds the **Foundry visual workflow** version of the same
reorder scenario implemented in code under `backend/agents/supply_ops_router.py`.

Showing both side-by-side is the point of Act 5 in `DEMO_SCRIPT.md`.

## How to recreate the workflow in the portal

1. Foundry portal → **Workflows** → **+ New workflow**.
2. Name: `Contoso Logistics Reorder Plan` · Description: `Multi-agent reorder for the
   Critical Eight SKUs.`
3. Add a **Manual trigger** (or **Schedule** for the daily-digest variant).
4. Add three **Agent** nodes in series, wired to the PromptAgents we deployed
   from `prompt_agents/`:
   - `InventoryAnalyst` (instructions: see `agent-config.yaml`)
   - `DemandForecaster`
   - `ProcurementPlanner`
5. Add a **Decision** node after `ProcurementPlanner` that branches on
   `total_usd > 20000`.
6. On the *true* branch, add a **HITL approval** node (the Foundry built-in)
   pointing at the same Approvals page used by code path
   (`https://your-frontend/approvals`).
7. On the *false* branch, add a **Tool call** node to `place_supplier_order`.
8. Save. Export the workflow JSON and check it in here as `reorder_workflow.json`.

## Why both?

- **Code path** is the production runtime — gives us SSE streaming into the
  React UI, fine-grained control, integration with our FastAPI backend.
- **Visual path** is the *governance* surface — business analysts can
  inspect or tweak the flow without engineering.

The companion doc `docs/01-when-to-use-agent-framework-vs-foundry-workflows.md`
goes deeper on which one to reach for in a given scenario.

## Screenshots

Take and check in:
  - `screenshots/01-overview.png` — the full graph
  - `screenshots/02-agent-node.png` — the InventoryAnalyst agent node config
  - `screenshots/03-decision-node.png` — the HITL gate
  - `screenshots/04-run.png` — a completed run with trace

# Foundry Agents Supply Chain — Reference Application

A complete, deployable reference for building a multi-agent supply-chain
operations app on **Microsoft Foundry**, the **Microsoft Agent
Framework**, and **Azure**. It is designed to be read as a code sample,
forked, and extended — not run as a SaaS product.

The fictional persona is **Contoso Logistics**, a 3PL that runs
distribution centers serving QSR brands like _Burger House_, _Chicken
Coop_, and _Pizza Pier_. The "Critical Eight" SKUs (beef, buns, cups,
napkins, etc.) drive the demo flows.

---

## What's in here

The repo demonstrates **seven distinct agent / orchestration patterns**
side by side, all deployable with one `azd up`:

| Surface | Agent / Workflow | Pattern shown |
|---|---|---|
| **Inventory chat** | `InventoryConcierge` (`backend/agents/inventory_concierge.py`) | Agent Framework `ChatAgent` + Python-function tools that query a Databricks SQL warehouse (or local DuckDB) directly. |
| **Analytics chat** | `AnalyticsAdvisor` (`backend/agents/analytics_advisor.py`) | `ChatAgent` whose only data tool delegates to a **Microsoft Fabric Data Agent** over a Lakehouse — natural-language SQL without writing SQL yourself. |
| **Policy advisor** | `PolicyAdvisor` (`backend/agents/policy_advisor.py`) | Foundry **PromptAgent v1** (modern, versioned surface — *not* the legacy Assistants API) with the built-in **Azure AI Search** tool, grounded in indexed markdown policies. Same wire protocol as the PromptAgents and hosted agents below. |
| **Reorder workflow** | `SupplyOpsRouter` (`backend/agents/supply_ops_router.py`) | Multi-agent orchestration with `WorkflowBuilder`: `InventoryAnalyst → DemandForecaster → ProcurementPlanner` with a human-in-the-loop approval gate. |
| **Personal assistant** | `PersonalSupplyAssistant` (`backend/agents/personal_supply_assistant.py`) | Long-term memory wrapper: retrieve → respond → store, with semantic search when embeddings are available. |
| **PromptAgents** | `prompt_agents/` | Same logic as InventoryConcierge / SupplyOpsRouter, but deployed as **Foundry PromptAgents** with `OpenApiTool` — runnable from the Foundry portal Playground. |
| **Hosted (containerized) agents** | `hosted_agents/` (proxied by `backend/hosted_agents.py`) | Same Agent Framework code as InventoryConcierge / AnalyticsAdvisor, but packaged as Docker images, pushed to ACR, and run by Foundry as `kind: hosted` agents — each with its own per-agent managed identity. |

Around those agents:

- **FastAPI backend** with SSE streaming for every chat surface and an
  approval queue API for the human-in-the-loop step.
- **React + Vite frontend** that visualizes each agent surface, the
  reorder workflow, the approval queue, the Foundry control plane
  (deployments, models, agents), and a memory/SQLite long-term store.
- **Foundry portal-built workflow** (`foundry_workflow/reorder_workflow.json`)
  that mirrors the in-process reorder flow, for comparing the two
  authoring experiences.
- **Foundry batch evaluations** (`eval/`) with two seed datasets and the
  scripts that upload runs to the Foundry **Evaluations** portal page.
- **Bicep + `azd up`** — provisions Foundry, Azure AI Search, Container
  Apps, ACR, Storage, Event Grid, App Insights, and (optionally)
  Databricks in one shot.

---

## Quick links

- 📦 **[DEPLOY.md](./DEPLOY.md)** — three deployment paths (local /
  BYO Databricks / fully provisioned).
- 🏛️ **[ARCHITECTURE.md](./ARCHITECTURE.md)** — components, data flow,
  RBAC.
- 🔌 **[FABRIC_DATA_AGENT_SETUP.md](./FABRIC_DATA_AGENT_SETUP.md)** —
  one-time manual setup for the AnalyticsAdvisor surface.
- 🤖 **[backend/agents/README.md](./backend/agents/README.md)** —
  pattern catalog with code walkthroughs.
- 📦 **[hosted_agents/README.md](./hosted_agents/README.md)** — the
  Foundry hosted (containerized) agent runtime.
- 🛠️ **[backend/tools/README.md](./backend/tools/README.md)** — tool
  pattern catalog (Databricks, Fabric Data Agent, Azure AI Search,
  supplier mock).

---

## How to read this repo

1. Start with **[ARCHITECTURE.md](./ARCHITECTURE.md)** for the system
   diagram.
2. Then **[backend/agents/README.md](./backend/agents/README.md)** —
   each agent file has a docstring explaining the pattern + an
   inline-commented `build()` function.
3. Then **[backend/tools/README.md](./backend/tools/README.md)** to see
   how the agents talk to data and services.
4. Then `frontend/src/pages/` to see how each agent renders.
5. Finally, **[DEPLOY.md](./DEPLOY.md)** when you're ready to run it.

---

## Forking + extending

This repo is meant to be **forked**. Once you have it running, the
fastest way to extend it is with **GitHub Copilot CLI**:

```pwsh
# In your fork
gh copilot
> add a new agent that watches Event Grid for low-stock events and creates a draft purchase order
```

GitHub Copilot in VS Code works the same way against the same codebase
and is great for incremental edits inside a file.

---

## What this repo intentionally is _not_

- **Production-ready memory / approvals.** `memory_store.py` uses
  SQLite and `store.py` uses an in-memory dict. Both are flagged in
  comments as `swap for Cosmos DB / Postgres in prod`.
- **A SaaS app.** There is no auth layer; the demo assumes the deployer
  is the user. Add Entra ID / API Management in front for real use.
- **A complete supply-chain product.** It demonstrates agent patterns;
  real-world supplier integration, IoT device management, and
  optimization solvers are out of scope.

---

## License

MIT — see `LICENSE`. The supply-chain content (Critical Eight SKUs,
Burger House, Contoso Logistics) is fictional.

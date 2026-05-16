# `backend/` — FastAPI host for the in-process agents

This folder is the runtime that ties everything together: it boots the
Microsoft Agent Framework agents, exposes their streams over HTTP/SSE,
hosts the reorder workflow, manages the approval queue, and accepts
Event Grid webhooks.

## Files

| File | Purpose |
|---|---|
| `main.py` | FastAPI app. ~37 routes grouped into chat surfaces, workflow, approvals, events, agent activity, and Foundry control-plane reads. |
| `config.py` | Pydantic `Settings` — every env var the backend reads, with docstrings. |
| `store.py` | In-process state for the demo (approvals queue, IoT alerts, agent activity log). Marked **"swap for Cosmos in prod"**. |
| `memory_store.py` | SQLite-backed long-term memory used by `PersonalSupplyAssistant`. Same swap-out comment. |
| `agent_tools.py` | OpenAPI router (`/agent-tools/*`). Same Python tool functions, exposed over HTTP so Foundry **PromptAgents** in `prompt_agents/` can call them via `OpenApiTool`. |
| `agents/` | The Agent Framework + Foundry SDK agent definitions. See `agents/README.md`. |
| `tools/` | The `@tool`-decorated Python functions the agents call. See `tools/README.md`. |
| `workflows/` | (Reserved) Future home for additional `WorkflowBuilder` orchestrations. |

OpenTelemetry tracing is set up in-line in `main.py` via the `azure-monitor-opentelemetry` package — when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set, every HTTP request, model call, and tool invocation is traced.

## Routes at a glance

```
GET  /api/health                    Liveness
GET  /api/operations/snapshot       Ops dashboard data (DuckDB or Databricks)
POST /api/chat                      InventoryConcierge stream (SSE)
POST /api/analytics/chat            AnalyticsAdvisor stream (SSE)
POST /api/policy/chat               PolicyAdvisor (PromptAgent) stream
POST /api/memory/chat               PersonalSupplyAssistant stream
POST /api/workflows/reorder         SupplyOpsRouter workflow stream
GET  /api/approvals                 List queued approvals
POST /api/approvals/{id}/approve    Approve (resumes workflow)
POST /api/approvals/{id}/reject     Reject
POST /api/events/iot                Event Grid webhook target
GET  /api/agents/activity           Recent tool/agent activity
GET  /api/foundry/agents            Live Foundry agent inventory
GET  /api/foundry/deployments       Live Foundry model deployments
GET  /agent-tools/openapi.json      OpenAPI spec used by PromptAgents
GET  /agent-tools/{tool}            Each Python tool exposed as a route
```

## Running locally

```pwsh
cd ..
. .venv/Scripts/Activate.ps1
$env:PYTHONIOENCODING="utf-8"
uvicorn backend.main:app --reload --port 8000
```

## Reading order

1. `main.py` for the route shape.
2. `config.py` to see what env config is expected.
3. `agents/inventory_concierge.py` — the simplest agent.
4. `tools/databricks_tools.py` — what those agent tools actually do.

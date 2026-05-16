# `frontend/` — React UI

Vite + React + TypeScript. Each agent surface is a page under
`src/pages/` that opens an SSE connection to the backend.

## Pages

| Path | File | Backend route | Agent surface visualized |
|---|---|---|---|
| `/` | `OpsDashboard.tsx` | `/api/operations/snapshot` | Live ops view + app overview |
| `/inventory` | `ChatPage.tsx` | `/api/chat` (SSE) | InventoryConcierge — ChatAgent with Python-function tools |
| `/analytics` | `AnalyticsPage.tsx` | `/api/analytics/chat` (SSE) | AnalyticsAdvisor — ChatAgent that calls a Fabric Data Agent service tool |
| `/policy` | `PolicyPage.tsx` | `/api/policy/chat` (SSE) | PolicyAdvisor — Foundry PromptAgent v1 with built-in AI Search |
| `/memory` | `MemoryPage.tsx` | `/api/memory/chat` (SSE) | Long-term-memory wrapper around a ChatAgent |
| `/workflow` | `WorkflowPage.tsx` | `/api/workflows/reorder` (SSE) | Multi-agent workflow built with WorkflowBuilder |
| `/approvals` | `ApprovalsPage.tsx` | `/api/approvals` (CRUD) | Human-in-the-loop |
| `/agents` | `AgentsPage.tsx` | `/api/foundry/*` | Foundry control-plane reads (deployments, agents) |

## Components

- `components/ReasoningPanel.tsx` — collapsible reasoning trace fed by
  `event: reasoning` SSE events.
- `components/TypingDots.tsx` — animated `…` while a stream is open.

## Story panels

Most pages render a top "story panel" that explains the agent + a
3-prompt walkthrough (sample prompts that actually work against the
seeded data). The panel content lives in the page itself for easy edit.

## Running locally

```pwsh
cd frontend
npm install
npm run dev
# → http://localhost:5173, /api/* proxied to http://localhost:8000
```

## Build

```pwsh
npm run build
```

Outputs to `dist/`. The `Dockerfile.frontend` (in repo root) builds
this then serves with `nginx:alpine`. `nginx.conf` uses
`envsubst` so `${BACKEND_URL}` and `${BACKEND_HOST}` are filled at
container start from Container Apps env vars set by the bicep.

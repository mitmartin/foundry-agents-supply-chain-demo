# Architecture

This page is the system-level view. For agent-pattern detail see
[backend/agents/README.md](./backend/agents/README.md); for tool detail
see [backend/tools/README.md](./backend/tools/README.md).

---

## High-level diagram

```mermaid
flowchart LR
    user([Operator]):::user
    foundryPortal([Foundry portal]):::user

    subgraph "Browser"
        ui["React + Vite UI<br/>(Container App)"]:::ca
    end

    subgraph "Container Apps env"
        api["FastAPI backend<br/>(Container App)"]:::ca
    end

    subgraph "Microsoft Foundry project"
        chatModel["gpt-4.1<br/>chat model"]:::foundry
        reasoningModel["gpt-4.1-mini<br/>reasoning model"]:::foundry
        policyAgent["PolicyAdvisor<br/>(PromptAgent)"]:::foundry
        promptAgents["InventoryConcierge<br/>SupplyOpsRouter<br/>(PromptAgent)"]:::foundry
        hostedAgents["InventoryConciergeHosted<br/>AnalyticsAdvisorHosted<br/>(hosted containers)"]:::foundry
        portalWorkflow["Reorder workflow<br/>(Foundry workflow)"]:::foundry
    end

    subgraph "Operational data"
        databricks[("Databricks SQL<br/>warehouse")]:::data
        duckdb[("DuckDB<br/>local fallback")]:::data
    end

    subgraph "Analytics data"
        fabricDA["Fabric Data Agent<br/>(natural-language SQL)"]:::data
        lakehouse[("Fabric Lakehouse<br/>analytics tables")]:::data
    end

    subgraph "Knowledge"
        search[("Azure AI Search<br/>contoso-policies index")]:::data
        blobs[("Storage<br/>knowledge container")]:::data
    end

    subgraph "Events + ops"
        eg[("Event Grid topic<br/>iot.lowstock")]:::ops
        ai[("App Insights")]:::ops
    end

    user --> ui --> api
    foundryPortal --> promptAgents
    foundryPortal --> portalWorkflow
    foundryPortal --> policyAgent
    foundryPortal --> hostedAgents

    api -->|Agent Framework| chatModel
    api -->|"reasoning trace"| reasoningModel
    api -->|"PromptAgent run"| policyAgent
    api -->|"hosted Responses API"| hostedAgents
    policyAgent -->|"AzureAISearchTool"| search
    hostedAgents -->|"per-agent MI"| databricks
    hostedAgents -->|"per-agent MI"| search

    api -->|"Statements REST"| databricks
    api -->|"local dev"| duckdb
    api -->|"REST: aiassistant/openai"| fabricDA
    fabricDA --> lakehouse

    api -->|"OTel traces"| ai
    eg -->|"webhook"| api

    blobs -.indexed by.-> search

    classDef user fill:#fff,stroke:#666;
    classDef ca fill:#e8f0fe,stroke:#1a73e8;
    classDef foundry fill:#fef7e0,stroke:#f9ab00;
    classDef data fill:#e6f4ea,stroke:#188038;
    classDef ops fill:#fce8e6,stroke:#d93025;
```

---

## Component summary

| Layer | Component | Purpose |
|---|---|---|
| **Frontend** | React + Vite, served by nginx in a Container App | Visualizes 8 surfaces; uses SSE for streaming chat. |
| **Backend** | FastAPI in a Container App | Hosts the in-process Agent Framework agents + the orchestration workflow + the approval queue + IoT event handler. |
| **Models** | Foundry account with two deployments | `gpt-4.1` for chat, `gpt-4.1-mini` for reasoning chain-of-thought (configurable per env). |
| **PromptAgents** | Foundry PromptAgents | `PolicyAdvisor` (built-in Search tool); `InventoryConcierge` + `SupplyOpsRouter` deployed via `prompt_agents/deploy_all.py` with an `OpenApiTool` pointing back at the backend. |
| **Hosted agents** | Foundry hosted (containerized) agents | `InventoryConciergeHosted` (Databricks) + `AnalyticsAdvisorHosted` (AI Search) — Microsoft Agent Framework code packaged as Docker images, pushed to ACR, registered with Foundry as `kind: hosted`. Foundry runs each container with its own per-agent managed identity; the FastAPI backend proxies them via `backend/hosted_agents.py` and the React UI surfaces them at `/hosted`. |
| **Foundry workflow** | A workflow built in the Foundry portal, exported as JSON | `foundry_workflow/reorder_workflow.json` mirrors the in-process reorder flow for comparison. |
| **Operational data** | Databricks SQL warehouse OR local DuckDB | InventoryConcierge runs SQL via Statements REST (Databricks) or in-process DuckDB. |
| **Analytics data** | Microsoft Fabric Data Agent over a Lakehouse | AnalyticsAdvisor delegates natural-language analytics queries to the Fabric Data Agent over the analytics CSVs (historical sales, demand trends, customer mix, SKU velocity). |
| **Knowledge** | Azure AI Search Standard tier + Storage account | `knowledge/policies/*.md` are uploaded to the `knowledge` container and indexed into `contoso-policies`. |
| **Events** | Event Grid topic | Mock IoT devices POST low-stock events here; the backend exposes `/api/events/iot` as a webhook target. |
| **Memory** | Local SQLite (`backend/memory_store.py`) | PersonalSupplyAssistant's long-term memory. Replace with Cosmos DB in prod. |
| **Approvals** | In-memory dict (`backend/store.py`) | Reorder approvals queue. Replace with Cosmos DB / Azure SQL in prod. |
| **Observability** | App Insights via OpenTelemetry | The Agent Framework auto-emits spans for every model call + tool invocation. The Foundry portal's traces view reads from the same instrumentation. |

---

## Request flow — InventoryConcierge chat

```
Browser
  └── POST /api/chat (SSE)
       └── backend.main.chat()
            └── InventoryConcierge.stream_chat(message)
                 └── ChatAgent.run(stream=True)
                      ├── Foundry chat model token stream  ← SSE delta to browser
                      └── Tool calls
                           ├── databricks_tools.get_inventory_snapshot
                           │    └── Statements REST → Databricks SQL warehouse
                           ├── databricks_tools.get_iot_readings
                           ├── ai_search_tools.search_knowledge
                           │    └── Azure AI Search Search() → top-k chunks
                           └── supplier_tools.get_supplier_quote (mock)
```

OpenTelemetry spans:

```
chat.invoke
├── foundry.model.invoke               (gpt-4.1, prompt + tools schema)
├── tool.databricks.get_inventory_snapshot  (sql, row count, latency)
├── tool.ai_search.search_knowledge         (query, k, top-1 score)
└── foundry.model.invoke               (gpt-4.1, tool results → final answer)
```

Trace shows up in App Insights and the Foundry portal Traces view.

---

## Request flow — AnalyticsAdvisor chat

```
Browser
  └── POST /api/analytics/chat (SSE)
       └── backend.main.analytics_chat()
            └── AnalyticsAdvisor.stream_chat(message)
                 └── ChatAgent.run(stream=True)
                      └── Tool call: query_analytics(question)
                           └── fabric_data_agent_tools._run_thread
                                └── DefaultAzureCredential → Fabric API token
                                └── POST aiassistant/openai/threads/runs
                                └── stream events → assemble final answer
```

The Fabric Data Agent does the SQL planning + execution against the
Lakehouse internally. The agent only sees a natural-language answer.

---

## Reorder workflow

```mermaid
sequenceDiagram
    participant User
    participant API as FastAPI
    participant W as SupplyOpsRouter (WorkflowBuilder)
    participant IA as InventoryAnalyst
    participant DF as DemandForecaster
    participant PP as ProcurementPlanner
    participant Q as Approval queue (in-mem)

    User->>API: POST /api/workflows/reorder (location_id)
    API->>W: stream_reorder_plan
    W->>IA: snapshot + at-risk SKUs
    IA-->>W: Critical Eight gaps
    W->>DF: 7-day forecast for those SKUs
    DF-->>W: forecast units + confidence
    W->>PP: build PO recommendations
    PP-->>W: line items + total $
    alt total > $20k threshold
        W->>Q: queue for human review
        Q-->>API: approval_id
        API-->>User: SSE: needs_approval
        User->>API: POST /api/approvals/{id}/approve
        API->>W: resume
        W-->>API: SSE: orders_placed
    else total ≤ $20k
        W-->>API: SSE: orders_placed
    end
```

The `HITL_THRESHOLD_USD` env var controls the gate.

---

## RBAC

`infra/modules/rbac.bicep` grants the backend Container App's
system-assigned managed identity:

| Scope | Role | Why |
|---|---|---|
| Foundry account | Cognitive Services User | Run model + agent calls |
| Foundry account | Cognitive Services OpenAI User | Embeddings + chat completions |
| Foundry account | Azure AI Developer | Manage agents (PromptAgent CRUD) |
| AI Search service | Search Index Data Contributor | Run + write to the policy index |
| Storage account | Storage Blob Data Contributor | Upload knowledge sources |
| ACR | AcrPull | Pull its own image |

The frontend Container App only gets AcrPull.

The deployer's identity (passed via `AZURE_PRINCIPAL_ID`) gets the same
data-plane roles so you can run `scripts/postprovision.ps1` and any
ad-hoc `python data/load_to_databricks.py` commands locally.

---

## Scaling notes

- **Backend ACA**: `minReplicas: 1, maxReplicas: 3` — bump for higher
  RPS or set `minReplicas: 0` for cost-optimized dev.
- **Foundry model**: GlobalStandard 50 TPM is enough for ~5 concurrent
  chat sessions. Bump `chatModelCapacity` in `main.bicep` for more.
- **AI Search**: Standard 1 partition / 1 replica supports ~25 QPS for
  this index. Bump replicaCount for higher availability.
- **Memory store**: SQLite is single-writer. For multi-replica, swap
  `backend/memory_store.py` for a Cosmos DB-backed implementation. The
  function signatures in that file are the entire interface.
- **Approval queue**: In-memory dict is per-replica. For multi-replica,
  swap `backend/store.py` for Cosmos DB or Azure SQL. Same story —
  small interface.

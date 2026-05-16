# Deploying the Foundry Agents Supply Chain reference

Three paths from "I just cloned this" to "it's running":

| Path | When to choose | What you get | What it provisions |
|---|---|---|---|
| **A — Local quickstart** | "I want to read the code and click around in 5 min" | Frontend + backend running locally. InventoryConcierge talks to a local DuckDB. AnalyticsAdvisor + PolicyAdvisor disabled (clearly flagged). | Nothing in Azure. |
| **B — `azd up`, BYO Databricks** | "I have a Databricks workspace already" | Full app on Azure Container Apps. PolicyAdvisor uses Azure AI Search. AnalyticsAdvisor still needs the Fabric Data Agent step. | Foundry + AI Search + Storage + Event Grid + App Insights + Container Apps + ACR. |
| **C — `azd up`, fully provisioned** | "I want everything from scratch in one shot" | Same as B + a fresh Databricks workspace ready for the seed loader. | All of B + a Databricks workspace (you create the SQL warehouse from the portal once). |

In all three paths the **AnalyticsAdvisor** agent (Fabric Data Agent
backed) requires a one-time Fabric portal setup — see
[FABRIC_DATA_AGENT_SETUP.md](./FABRIC_DATA_AGENT_SETUP.md).

---

## Prereqs

| Tool | Version | Path uses |
|---|---|---|
| Python | 3.11+ | A, B, C |
| Node.js | 20+ | A, B, C |
| Azure Developer CLI (`azd`) | 1.10+ | B, C |
| Azure CLI (`az`) | 2.60+ | B, C |
| Bicep | bundled with `az` | B, C |
| Docker | 24+ | B, C (azd builds containers locally then pushes to ACR) |
| Databricks workspace | any | B (BYO) |

You'll also need:

- An Azure subscription with quota for **at least one Foundry model
  deployment** in your chosen region (`gpt-4.1` GlobalStandard 50 TPM
  works for everything in the demo). Run
  `az cognitiveservices usage list --location <region>` to check.
- Owner / User Access Administrator on the subscription so `azd up` can
  create role assignments. (Contributor alone isn't enough — RBAC role
  assignments need the elevated role.)

---

## Path A — Local quickstart

```pwsh
# 1. Clone + Python deps
git clone <your-fork-url> foundry-agents-supply-chain-demo
cd foundry-agents-supply-chain-demo
python -m venv .venv
. .venv/Scripts/Activate.ps1     # PowerShell;  bash:  source .venv/bin/activate
pip install -r requirements.txt

# 2. Generate seed data + load into local DuckDB
python data/generate_synthetic_data.py
python data/load_to_local_duckdb.py
#  → produces data/state/contoso_logistics.db

# 3. Start the backend
$env:PYTHONIOENCODING = "utf-8"
uvicorn backend.main:app --reload --port 8000

# 4. In a second terminal, start the frontend
cd frontend
npm install
npm run dev
#  → http://localhost:5173 proxies /api/* to http://localhost:8000
```

What works in Path A:

- **Operations dashboard** (live snapshot from DuckDB).
- **Inventory chat** with a fake-but-deterministic OpenAI client if you
  set `OPENAI_API_KEY`, OR a local-only stub if you don't (the chat will
  echo its tool results without an LLM in the loop).
- **Reorder workflow** (deterministic — no LLM required).
- **Approvals page** (in-memory queue).

What's _disabled_ in Path A (the UI tells you so):

- **Policy advisor** — needs Azure AI Search.
- **Analytics chat** — needs the Fabric Data Agent.
- **Memory page** — works but uses a local SQLite file.

Switch to Path B when you want the full experience.

---

## Path B — `azd up`, BYO Databricks

```pwsh
git clone <your-fork-url> foundry-agents-supply-chain-demo
cd foundry-agents-supply-chain-demo

# Authenticate
az login
azd auth login

# Configure your env
azd env new contoso-demo                # name your environment
azd env set AZURE_LOCATION  eastus2     # any region with Foundry capacity
azd env set DATABRICKS_HOST          https://adb-xxxxxxxxxxxxx.azuredatabricks.net
azd env set DATABRICKS_TOKEN         dapi...                    # PAT
azd env set DATABRICKS_WAREHOUSE_ID  1234567890abcdef            # SQL warehouse

# (Optional) Pre-set Fabric Data Agent IDs if you have them already
azd env set FABRIC_WORKSPACE_NAME  "Contoso Logistics"
azd env set FABRIC_LAKEHOUSE_NAME  ContosoAnalytics

# Provision + build + deploy everything
azd up
```

What `azd up` does:

1. **provision** — runs `infra/main.bicep` at subscription scope.
   Creates the resource group + Foundry + AI Search + Storage + Event
   Grid + App Insights + ACR + Container Apps env + the two Container
   Apps (backend, frontend).
2. **package** — builds both Docker images locally.
3. **deploy** — pushes to ACR, updates the two Container Apps.
4. **postprovision hook** — runs `scripts/postprovision.ps1` (or `.sh`):
   - Uploads the markdown policy files to AI Search.
   - Creates the `PolicyAdvisor` PromptAgent v1 in Foundry (modern
     versioned PromptAgent surface — the legacy Assistants-API agent
     with the same name, if any, is auto-deleted first).
   - Seeds your Databricks SQL warehouse with the operational tables.
   - If `FABRIC_WORKSPACE_NAME` + `FABRIC_LAKEHOUSE_NAME` are set,
     uploads the analytics CSVs to OneLake.
5. **postdeploy hook** — runs `scripts/postdeploy.ps1` (or `.sh`):
   - Pulls the live OpenAPI spec from the deployed backend's
     `/agent-tools/*` surface.
   - Creates the `InventoryConcierge` and `SupplyOpsRouter` PromptAgents
     in Foundry, each wired with an `OpenApiTool` pointing back at the
     backend so they're runnable from the Foundry portal Playground.
     Skip with `azd env set DEPLOY_PROMPT_AGENTS false`.
   - Builds and pushes the **hosted (containerized) agents** in
     `hosted_agents/` to your ACR, then registers them with Foundry as
     `kind: hosted` agents (`InventoryConciergeHosted`,
     `AnalyticsAdvisorHosted`). Each agent gets its own per-agent
     managed identity, which the script then grants Foundry / Search /
     ACR / Databricks access to.
     Skip with `azd env set DEPLOY_HOSTED_AGENTS false`.

After `azd up` you should see **5 agents in the Foundry portal**:
`PolicyAdvisor`, `InventoryConcierge`, `SupplyOpsRouter` (PromptAgents),
plus `InventoryConciergeHosted` and `AnalyticsAdvisorHosted` (hosted
containers).

Total time: ~20-25 min (mostly Foundry model deployment + ACA cold-create).

The `azd up` output ends with the `FRONTEND_URL`. Open it.

> **Want to update your code?** `azd deploy backend` and
> `azd deploy frontend` are fast (~90 s each) and don't redo provision.

---

## Path C — `azd up`, fully provisioned (with Databricks)

Same as Path B but flip one parameter:

```pwsh
azd env set PROVISION_DATABRICKS true
azd up
```

After `azd up` finishes:

1. Open the new Databricks workspace from the Azure portal output.
2. Compute → **SQL Warehouses** → **Create SQL Warehouse** (Serverless,
   2X-Small is plenty).
3. Generate a **Personal Access Token** (User → Settings → Developer →
   Access tokens).
4. Plug them in:

   ```pwsh
   azd env set DATABRICKS_HOST          https://<your-workspace>.azuredatabricks.net
   azd env set DATABRICKS_TOKEN         dapi...
   azd env set DATABRICKS_WAREHOUSE_ID  <warehouse-id-from-the-portal>
   ```

5. Re-run only the seed step:

   ```pwsh
   python data/load_to_databricks.py
   ```

---

## Wiring up AnalyticsAdvisor (all paths)

Follow [FABRIC_DATA_AGENT_SETUP.md](./FABRIC_DATA_AGENT_SETUP.md), then:

```pwsh
azd env set FABRIC_WORKSPACE_ID  <workspace-guid>
azd env set FABRIC_DATA_AGENT_ID <published-agent-guid>

# Fast path (~30s) — patches FABRIC_* onto the running backend without
# rebuilding the image or re-running bicep:
pwsh scripts/sync_fabric_env.ps1     # or: sh scripts/sync_fabric_env.sh
```

> 💡 `azd deploy backend` alone does **not** push new env vars to the
> running container — it only re-pushes the image. Either run the
> `sync_fabric_env` helper above (recommended, ~30s) or run a full
> `azd provision` (~15min) to re-apply bicep parameters.
>
> If you ALREADY have a Fabric Data Agent and just want to attach the
> demo's analytics lakehouse to it (the common shortcut-driven flow), see
> `scripts/configure_fabric_data_agent.py` — it extends an existing
> portal-created agent via REST `updateDefinition`.

The Analytics chat surface in the UI will go from a yellow "not
configured" banner to live answers.

---

## Tearing it down

```pwsh
azd down --purge --force
```

`--purge` deletes soft-deleted Foundry + AI Search resources too, so
you can re-deploy with the same env name without name conflicts.

---

## Common issues

| Symptom | Cause | Fix |
|---|---|---|
| `azd up` fails on RBAC step with "AuthorizationFailed" | Your account is Contributor only | Get User Access Administrator on the subscription, or pre-create the resource group and grant your principal Owner on it. |
| Backend container restart loop, logs say `DefaultAzureCredential failed` | Container App's managed identity hasn't propagated yet | Wait 60 s, then `azd deploy backend` again. RBAC takes a minute. |
| Foundry deployment fails with "InsufficientQuota" | Region doesn't have GlobalStandard 50 TPM for `gpt-4.1` | `azd env set CHAT_MODEL_NAME gpt-4.1-mini` or pick a different region. |
| Analytics chat returns 503 | `FABRIC_WORKSPACE_ID` / `FABRIC_DATA_AGENT_ID` not set | See [FABRIC_DATA_AGENT_SETUP.md](./FABRIC_DATA_AGENT_SETUP.md). |
| PolicyAdvisor returns "policy grounding unavailable" | Postprovision didn't run / your principal lacks Search Index Data Contributor | Re-run `python knowledge/upload_to_search.py` then `python scripts/create_policy_advisor.py`. |
| PolicyAdvisor returns the question echoed back / no AI Search citations | Foundry project MI doesn't yet have Search RBAC. | The bicep grants `Search Index Data Reader` + `Search Service Contributor` on Search to both the Foundry account & project MIs, plus `Cognitive Services OpenAI User` on Foundry to the Search MI. RBAC propagation takes 1-3 min; Foundry's runtime cache adds another ~3 min. Re-run after 5 min. |
| AI Search query fails with "Query type vector_semantic_hybrid requires a vector field with integrated vectorizer" | Index lacks an `AzureOpenAIVectorizer` | Re-run `python knowledge/upload_to_search.py` — it now adds an integrated vectorizer that points at the Foundry embedding deployment. |
| Workflow `/api/workflows/reorder` errors mid-stream with `'NonRecordingSpan' object has no attribute 'attributes'` | `azure-ai-projects.telemetry._responses_instrumentor` crashes on non-recording spans (open issue against that SDK). | Backend already monkey-patches `ResponsesInstrumentor._append_to_message_attribute` and the gen_ai span processor at startup. If you see this on a fresh deploy, redeploy the backend (`azd deploy backend`) — the patch only runs when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set. |
| `foundry_reasoning_model` shows `gpt-4.1` instead of `gpt-4.1-mini` in `/healthz` | env var name mismatch between bicep and Python config | `backend/config.py` reads both `AZURE_AI_REASONING_MODEL_DEPLOYMENT_NAME` (bicep emits this) and `AZURE_AI_REASONING_MODEL`. Re-deploy backend if the value is wrong. |
| Frontend Container App stays in `Activating` / `HealthState: None` after `azd up`, default Azure "Welcome" page shows | nginx in `Dockerfile.frontend` listens on a port that doesn't match the bicep `targetPort` (ACA's TCP startup probe never succeeds). | The bootstrap placeholder image (`mcr.microsoft.com/azuredocs/containerapps-helloworld:latest`) listens on **80**, so the bicep `targetPort` is **80**. Make sure `frontend/nginx.conf` says `listen 80;` and `Dockerfile.frontend` says `EXPOSE 80`. After fixing, run `azd deploy frontend`. |
| Operations dashboard shows 500s for `/api/inventory`, `/api/orders`, `/api/forecast` | Those endpoints call `databricks_tools.<tool>.invoke(...)`, which returns MCP-style content blocks (`[{"type":"text","text":"<json>"}]`), but the original `_coerce_tool_text` only handled strings and object attributes — the list fell through to `json.dumps(...)` and the route's `dict` type then rejected it. | `_coerce_tool_text` in `backend/main.py` now walks list-of-content-blocks too. If you see this on a fresh deploy, redeploy the backend (`azd deploy backend`). |

---

## What gets created in your subscription (Path B)

```
rg-contoso-demo/
├── fasc-foundry-<token>           Microsoft.CognitiveServices/accounts
│   └── projects/agents              + 2 model deployments (gpt-4.1, gpt-4.1-mini)
├── fasc-search-<token>            Microsoft.Search/searchServices  (Standard)
├── fasc-st<token>                 Microsoft.Storage/storageAccounts (Standard_LRS)
│   └── containers/knowledge
├── fasc-egt-<token>               Microsoft.EventGrid/topics
├── fasc-law-<token> + fasc-ai-<token>  Log Analytics + App Insights
├── fascacr<token>                 Microsoft.ContainerRegistry/registries (Basic)
├── fasc-cae-<token>               Microsoft.App/managedEnvironments
├── fasc-backend-<token>           Microsoft.App/containerApps  (FastAPI, port 8000)
└── fasc-frontend-<token>          Microsoft.App/containerApps  (nginx + React, port 80)
```

Path C also adds:

```
├── fasc-dbx-<token>               Microsoft.Databricks/workspaces (Premium)
└── (managed RG)  fasc-dbx-mrg-<token>
```

Idle estimated cost (Path B, eastus2): ~$50-80/month if you scale the
Container Apps to 0 idle replicas. Foundry pay-per-token is on top.

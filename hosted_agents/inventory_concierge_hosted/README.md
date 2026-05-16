# InventoryConcierge — Foundry hosted-agent variant

The same Microsoft Agent Framework agent that runs in-process inside the
FastAPI backend (`backend/agents/inventory_concierge.py`), repackaged so
**Foundry's hosted-agent runtime** runs the container instead.

| | In-process (`backend/agents/...`) | Hosted (this folder) |
|---|---|---|
| Hosting runtime | Your FastAPI Container App | Foundry hosted-agent runtime |
| Identity | Backend Container App MI | Per-agent MI minted by Foundry |
| Caller protocol | Custom REST (`POST /api/inventory/chat`) | OpenAI Responses (`POST /responses` at the Foundry-managed URL) |
| Settings | `backend/config.py` Settings dataclass | `os.environ.*` directly |
| Tool location | `backend/tools/*.py` | `tools.py` next to `main.py` |
| Tool surface | `databricks_tools` + `ai_search_tools` | Identical (re-implemented standalone) |
| Local fallback | DuckDB stand-in for Databricks | None — always Databricks REST |
| Visible in Foundry portal? | No | Yes (Agents pane) |
| Callable from Teams/Copilot? | No (your app's REST only) | Yes (Foundry Responses API) |
| Eval/trace UI | App Insights only | Foundry Evaluations + App Insights |

## Why both variants

In-process is faster to ship and easier to debug — the agent is just
another module in your service. Hosted is the right shape when you want
Foundry's runtime (not your code) to scale, restart, log, trace, and
version the agent, and when callers from outside your app need to invoke
it through the Foundry Agents API.

The two share **identical instructions and identical tool surfaces** so a
customer comparing the files can see exactly what's different about the
hosting story alone.

## Files

| File | Purpose |
|---|---|
| `main.py` | Builds the `Agent` and starts `ResponsesHostServer` on :8088 |
| `tools.py` | `@tool`-decorated callables for Databricks + AI Search REST |
| `requirements.txt` | Pinned to `agent-framework-foundry-hosting` |
| `Dockerfile` | `python:3.12-slim`, `EXPOSE 8088`, `CMD python main.py` |
| `agent.yaml` | Foundry agent definition (kind, protocols, env vars) |
| `.env.example` | Variables to set for local dev (`python main.py`) |

## Running locally

```pwsh
cd hosted_agents\inventory_concierge_hosted
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
# Edit .env with real values
python main.py
# Server starts on http://localhost:8088
curl -X POST http://localhost:8088/responses `
  -H "Content-Type: application/json" `
  -d '{"input":"What is the on-hand quantity for the Critical Eight at LOC-CHI-1?"}'
```

## Deploying

The `azd up` command **deploys this automatically** via the `postdeploy`
hook (`scripts/postdeploy.ps1` / `.sh`) when `DEPLOY_HOSTED_AGENTS=true`
is set in the azd environment:

```pwsh
azd env set DEPLOY_HOSTED_AGENTS true
azd up   # or: azd hooks run postdeploy
```

The hook does:

1. `az acr build --registry $AZURE_CONTAINER_REGISTRY_NAME --image inventory-concierge-hosted:<timestamp> --platform linux/amd64 --source-acr-auth-id [caller] .`
2. `agent_update` MCP call with `kind: hosted`, the freshly built image,
   and the env vars from `agent.yaml` substituted from azd output.
3. RBAC: assigns `Azure AI User`, `Search Index Data Reader`, and adds
   the per-agent MI as a Databricks workspace user with catalog SELECT.

After the hook succeeds, the agent shows up in the
**Foundry portal Agents pane**, callable from the Playground, the
Foundry Agents API, Teams, Copilot, or any caller that speaks the
OpenAI Responses protocol.

## Manual deployment (after editing this folder)

If you only want to redeploy this one hosted agent (not the rest of the
stack), use:

```pwsh
$tag = (Get-Date -Format "yyyyMMddHHmm")
$reg = (azd env get-value AZURE_CONTAINER_REGISTRY_NAME)
az acr build --registry $reg `
  --image inventory-concierge-hosted:$tag `
  --platform linux/amd64 `
  --source-acr-auth-id "[caller]" `
  -f Dockerfile .
# Then re-run the postdeploy hook to update the agent in Foundry:
azd hooks run postdeploy
```

# AnalyticsAdvisor — Foundry hosted-agent variant

The same Microsoft Agent Framework agent that runs in-process inside the
FastAPI backend (`backend/agents/analytics_advisor.py`), repackaged so
**Foundry's hosted-agent runtime** runs the container instead.

See `hosted_agents/inventory_concierge_hosted/README.md` for the full
in-process vs hosted comparison table — the same trade-offs apply here
verbatim.

## What's different from the inventory hosted agent

This agent's data plane is a **Microsoft Fabric Data Agent** (an
LLM-backed analytics assistant the customer creates manually in the
Fabric portal). Instead of authoring SQL ourselves, we hand the user's
question to the Data Agent over Fabric's OpenAI-compatible REST API and
return the answer.

If `FABRIC_WORKSPACE_ID` / `FABRIC_DATA_AGENT_ID` are unset (i.e. the
customer hasn't completed the Fabric portal setup yet), the
`query_analytics` tool returns a clear "not configured" error instead
of crashing. The agent still loads and at least surfaces the
`search_knowledge` policy-search tool.

## Files

| File | Purpose |
|---|---|
| `main.py` | Builds the `Agent` and starts `ResponsesHostServer` on :8088 |
| `tools.py` | `@tool`-decorated callables for Fabric Data Agent + AI Search REST |
| `requirements.txt` | Pinned to `agent-framework-foundry-hosting` |
| `Dockerfile` | `python:3.12-slim`, `EXPOSE 8088`, `CMD python main.py` |
| `agent.yaml` | Foundry agent definition (kind, protocols, env vars) |
| `.env.example` | Variables to set for local dev (`python main.py`) |

## Running locally

```pwsh
cd hosted_agents\analytics_advisor_hosted
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env
# Edit .env with real values
python main.py
# Server starts on http://localhost:8088
curl -X POST http://localhost:8088/responses `
  -H "Content-Type: application/json" `
  -d '{"input":"What were our top 5 SKUs by revenue last quarter?"}'
```

## Deploying

Deployed automatically by `azd up`'s `postdeploy` hook when
`DEPLOY_HOSTED_AGENTS=true` is set in the azd environment. See
`hosted_agents/inventory_concierge_hosted/README.md` "Deploying" for
the full sequence — both hosted agents are built and registered by the
same hook.

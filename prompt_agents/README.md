# `prompt_agents/` — Foundry PromptAgents defined in YAML

The agents in `backend/agents/` are **in-process** — they run inside
the FastAPI backend. The agents in this folder are the same logical
agents repackaged as **Foundry PromptAgents** that:

- Live in the Foundry project's agent inventory.
- Are runnable from the **Foundry portal Playground**.
- Can be invoked by **Foundry workflows** as nodes.
- Call back into this backend's `/agent-tools/*` OpenAPI surface via
  the built-in **OpenApiTool**.

Use this pattern when you want the agent to be a first-class Foundry
artifact (governed, evaluated, available in workflows) but still backed
by your custom Python tools.

## Layout

```
prompt_agents/
├── deploy_all.py                     Reads each subfolder's agent-config.yaml and creates/updates the agent in Foundry
├── extract_agent_tools_openapi.py    Pulls the live OpenAPI spec from /agent-tools/openapi.json
├── inventory_concierge/
│   └── agent-config.yaml             PromptAgent version of InventoryConcierge
└── supply_ops_router/
    └── agent-config.yaml             PromptAgent version of the SupplyOpsRouter workflow
```

## How it works

1. The backend exposes its tools twice: as Python callables (used by
   the in-process agents) AND as OpenAPI routes at `/agent-tools/*`
   (used by the PromptAgents).
2. `deploy_all.py` reads each `agent-config.yaml`, fetches the live
   OpenAPI spec from `${BACKEND_URL}/agent-tools/openapi.json`, then
   creates or updates a PromptAgent in the Foundry project with an
   `OpenApiTool` pointing back at the backend.
3. The agent shows up in the Foundry portal → Agents.

## Deploying

The `azd up` command **deploys these automatically** via the `postdeploy`
hook (`scripts/postdeploy.ps1` / `.sh`):

1. Wait for `azd deploy` to push the backend so we know its public URL.
2. Run `extract_agent_tools_openapi.py` to subset the live OpenAPI spec
   to only the `/agent-tools/*` paths and rewrite the server URL.
3. Run `deploy_all.py` to create / update each PromptAgent in the
   Foundry project.

Set `DEPLOY_PROMPT_AGENTS=false` in the azd environment to skip this
step (`azd env set DEPLOY_PROMPT_AGENTS false`).

### Manual run (after editing an `agent-config.yaml`)

```pwsh
$env:AZURE_AI_PROJECT_ENDPOINT = "https://<account>.cognitiveservices.azure.com/api/projects/<project>"
$env:BACKEND_URL = "https://<your-backend-fqdn>"
python prompt_agents/extract_agent_tools_openapi.py
python prompt_agents/deploy_all.py
```

## In-process vs. PromptAgent — picking one

| Scenario | Pick |
|---|---|
| The agent is only ever called by your backend | **In-process** |
| Demoing in the Foundry Playground | **PromptAgent** |
| Used as a node in a Foundry workflow | **PromptAgent** |
| Tools need long-running Python with state | **In-process** |
| Tools are HTTP/REST already | Either, but PromptAgent is simpler |
| Agent needs custom Python tools AND has to be a hosted Foundry agent (per-agent MI, callable from Teams/Copilot, visible in the Foundry Agents pane without a backend in the request path) | **Hosted** — see [`hosted_agents/`](../hosted_agents/) |

## See also

- [`hosted_agents/`](../hosted_agents/) — **Foundry hosted (containerized) agents**:
  Microsoft Agent Framework agents run by Foundry's hosted-agent
  runtime. Same in-process code, packaged as a Docker image with its
  own per-agent managed identity. Use when the PromptAgent + OpenApiTool
  shape is too restrictive (e.g., you need direct Databricks SDK access
  inside the agent without a backend hop).
- [`backend/agents/README.md`](../backend/agents/README.md) — full
  agent-shape catalog with code walkthroughs.

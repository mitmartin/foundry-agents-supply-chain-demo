# `hosted_agents/` — Foundry hosted (containerized) agent variants

This folder contains **containerized Microsoft Agent Framework agents
hosted by Foundry's hosted-agent runtime**. Each subfolder is a
self-contained container image source: `main.py`, `tools.py`, a
`Dockerfile`, an `agent.yaml`, and a per-agent README.

## Pattern at a glance

A Foundry **hosted agent** is your Python (or .NET, Node.js, Go, Java)
code packaged as a Docker image, pushed to Azure Container Registry,
and registered with Foundry. Foundry runs the container, mints a
per-agent managed identity for it, exposes it behind the OpenAI
Responses (or Invocations) protocol at a Foundry-managed URL, and
includes it in the project's Agents pane alongside any PromptAgents.

| Surface | What it is | Where it lives |
|---|---|---|
| **In-process agents** | Microsoft Agent Framework `ChatAgent` instances inside our FastAPI backend | `backend/agents/*.py` |
| **PromptAgents** | Declarative agents (YAML + system prompt + Foundry tools) hosted by Foundry's PromptAgent runtime | `prompt_agents/*/` |
| **Hosted agents** | Containerized agents hosted by Foundry's hosted-agent runtime | `hosted_agents/*/` (this folder) |

The same agent persona (e.g. InventoryConcierge) can exist in multiple
flavors. We ship all three patterns side-by-side so customers can see
the trade-offs:

| Aspect | In-process | PromptAgent | Hosted agent |
|---|---|---|---|
| Container we own | Backend FastAPI | None — Foundry's | This folder's |
| Identity | Backend MI | Project MI | Per-agent MI |
| Tool model | Python `@tool` callables | Foundry built-in + `OpenApiTool` | Python `@tool` callables |
| Eval/trace UI | App Insights | Foundry portal | Foundry portal + App Insights |
| Callable from Teams/Copilot? | No (your REST only) | Yes | Yes |
| Visible in Foundry Agents pane? | No | Yes | Yes |
| Best for | Tight UI integration | Declarative, no-code agents | Containerized agents callable from anywhere |

## Agents in this folder

| Folder | In-process twin | Data tools |
|---|---|---|
| `inventory_concierge_hosted/` | `backend/agents/inventory_concierge.py` | Databricks Statement Execution REST + AI Search REST |
| `analytics_advisor_hosted/` | `backend/agents/analytics_advisor.py` | Fabric Data Agent REST + AI Search REST |

Both share **identical instructions and identical tool surfaces** with
their in-process twins, so a customer comparing the files can see that
only the hosting story is different.

## Deployment

Deployed automatically by `azd up`'s `postdeploy` hook when
`DEPLOY_HOSTED_AGENTS=true` is set in the azd environment:

```pwsh
azd env set DEPLOY_HOSTED_AGENTS true
azd up
```

The hook (`scripts/postdeploy.ps1` / `.sh`) does:

1. Reads `azd env get-values` for endpoints, the ACR name, and per-agent
   env-var values.
2. For each hosted agent folder:
   - `az acr build --registry <acr> --image <name>:<timestamp> --platform linux/amd64 --source-acr-auth-id [caller] -f Dockerfile .`
3. Calls `agent_update` (Foundry MCP / Python SDK) with `kind: hosted`,
   the freshly built image, and the env vars from `agent.yaml` substituted.
4. Captures the per-agent MI and assigns RBAC:
   - `Azure AI User` on the Cognitive Services account.
   - `Search Index Data Reader` on the AI Search service.
   - For the inventory hosted agent: adds the per-agent MI as a
     Databricks workspace user with catalog SELECT.
5. Smoke-tests `agent_invoke` and prints the Foundry portal URL.

Set `DEPLOY_HOSTED_AGENTS=false` to skip this step (for example if you
want to redeploy only the FastAPI app without rebuilding hosted agent
containers).

## Adding a new hosted agent

1. Copy one of the existing folders to `hosted_agents/<your-agent>/`.
2. Edit `main.py` instructions and `tools.py` tool list.
3. Edit `agent.yaml` — set `name`, `description`, and the
   `environment_variables` your tools need.
4. Add the folder name to the deploy list in
   `scripts/deploy_hosted_agents.py` (or just leave it — the script
   discovers any folder containing an `agent.yaml`).
5. `azd hooks run postdeploy` to deploy without re-running provision.

## UI surface

The React frontend exposes hosted agents on the **Hosted agents** page
(`/hosted`). That page hits two backend routes:

| Route | What it does |
|---|---|
| `GET /api/hosted/agents` | Returns the static catalog merged with live Foundry status (version, container status, image digest, per-agent MI principal IDs). The page polls this every 15s so you can see a freshly deployed agent come online. |
| `POST /api/hosted/{name}/chat` (SSE) | Backend proxy that POSTs to `<project>/agents/<name>/endpoint/protocols/openai/responses?api-version=v1` using `DefaultAzureCredential` for the `https://ai.azure.com/.default` audience, then translates the single Foundry response into the same SSE event shape (`tool_call` / `tool_result` / `chunk` / `done`) the in-process agents emit. |

The proxy lives in [`backend/hosted_agents.py`](../backend/hosted_agents.py).
That keeps the React component identical across in-process, PromptAgent,
and hosted variants — which is the most important thing to demo: same UX,
three different runtime models.

## Common gotchas

When extending or troubleshooting hosted agents, keep these in mind:

- **`agent_update` (POST /agents/{name}/versions) replaces env vars completely.**
  If you POST a new version without `environment_variables`, the new
  container starts with NO env vars and crashes on `os.environ[...]`
  lookups, which surfaces as a **424 FailedDependency** on the next
  invocation. Always include the full `environment_variables` block. Our
  `scripts/deploy_hosted_agents.py` reads them from `agent.yaml` on every
  deploy so this is automatic.
- **Three managed identities matter, not one.** The Foundry **account** MI
  exists but doesn't pull images. The Foundry **project** MI is the one
  that needs `AcrPull` on the registry — it's the one that pulls
  hosted-agent images. Each per-agent **instance_identity** and
  **blueprint** MI executes tool calls and needs the data-plane roles
  (Azure AI User, OpenAI User, Search Index Data Reader, Databricks
  workspace user, etc.).
- **Failed versions are sticky.** Once a version enters `status=failed`,
  you can't rehabilitate it with RBAC fixes alone — POST a new version
  (with a new image tag).
- **Endpoint host translation.** The `AZURE_AI_PROJECT_ENDPOINT` from
  `azd env` may be the control-plane `cognitiveservices.azure.com` host;
  hosted-agent invocation only works on the data-plane
  `services.ai.azure.com` host. The proxy translates this transparently.
- **Databricks SCIM + warehouse + catalog grants are three separate
  steps.** Granting catalog SELECT alone is not enough — the per-agent MI
  also needs to be a Databricks workspace user (SCIM POST) and have
  CAN_USE on the SQL warehouse. The deploy script handles all three.

## References

- [Foundry hosted-agents docs](https://learn.microsoft.com/azure/ai-foundry/agents/concepts/hosted-agents)
- [Foundry agent runtime components](https://learn.microsoft.com/azure/ai-foundry/agents/concepts/runtime-components)
- [Microsoft Agent Framework](https://github.com/microsoft/agent-framework)
- Canonical sample we patterned these on:
  [`samples/python/hosted-agents/agent-framework/responses/02-tools`](https://github.com/microsoft-foundry/foundry-samples/tree/main/samples/python/hosted-agents/agent-framework/responses/02-tools)

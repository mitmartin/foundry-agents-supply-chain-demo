# `backend/agents/` — Agent pattern catalog

Each file in this folder demonstrates **one agent shape**. They are
intentionally small so you can read each in 5 minutes.

| Agent shape | File | How it works | When to use |
|---|---|---|---|
| **ChatAgent with Python-function tools** | `inventory_concierge.py` | Agent Framework `ChatAgent` over Foundry chat model. Tools are local Python functions. | The default. Use whenever your tools are SDKs, REST clients, or quick functions. Easiest to debug. |
| **ChatAgent that calls a Fabric Data Agent service tool** | `analytics_advisor.py` | Same `ChatAgent` shape, but the only data tool delegates to a Microsoft Fabric Data Agent for natural-language SQL over a Lakehouse. | When you have analytics data in Fabric and don't want your agent to hand-write SQL. |
| **Foundry PromptAgent v1 + built-in tool** | `policy_advisor.py` | Foundry **PromptAgent v1** (versioned, modern surface — *not* the legacy Assistants/threads API) with the built-in `AzureAISearchTool`. The backend invokes it via the OpenAI Responses protocol at `{project}/agents/{name}/endpoint/protocols/openai/responses`. | When you want grounding + citations and don't need custom Python in the loop. Same wire protocol as Foundry PromptAgents defined in YAML and Foundry hosted (containerized) agents — only the agent definition differs. |
| **Long-term-memory wrapper around a ChatAgent** | `personal_supply_assistant.py` | Wraps an in-process `ChatAgent` with retrieve-respond-store against `memory_store.py`. | When the agent should remember across sessions (preferences, routines). |
| **Multi-agent workflow built with WorkflowBuilder** | `supply_ops_router.py` | `WorkflowBuilder` chains `inventory_analyst → demand_forecaster → procurement_planner` with a human-in-the-loop gate. | When the task naturally breaks into sequential specialists with optional approval. |
| **Foundry PromptAgent (defined in YAML) + OpenApiTool** | (`prompt_agents/inventory_concierge/`, `prompt_agents/supply_ops_router/`) | Same logic as the in-process ChatAgent or WorkflowBuilder versions, but deployed as a **Foundry PromptAgent** that calls back into this backend's `/agent-tools/*` OpenAPI surface. | When you want the agent runnable from the Foundry portal Playground (or Foundry workflow nodes) without your code in the request path. |
| **Foundry hosted (containerized) agent** | (`hosted_agents/inventory_concierge_hosted/`, `hosted_agents/analytics_advisor_hosted/`, proxied by `backend/hosted_agents.py`) | Same Agent Framework code as the ChatAgent variants, but packaged as a Docker image, pushed to ACR, and registered with Foundry as a `kind: hosted` agent. Foundry runs the container, mints a per-agent MI, and exposes the OpenAI Responses protocol at a Foundry-managed URL. | When you want full Agent Framework expressiveness (custom Python tools) AND the hosted-runtime story (per-agent MI, scaling, callable from Teams/Copilot, visible in Foundry Agents pane). |

## File-by-file

### `inventory_concierge.py` — ChatAgent with Python-function tools

```python
chat_client = FoundryChatClient(...)         # Agent Framework's Foundry client
agent = ChatAgent(
    chat_client=chat_client,
    instructions=INSTRUCTIONS,
    tools=[get_inventory_snapshot, get_iot_readings,
           get_supplier_quote, search_knowledge],
)
async for chunk in agent.stream_chat(user_message):
    yield chunk                              # SSE delta
```

The `tools=[...]` list is just Python callables; the framework
converts each to a tool spec from the function signature + docstring.

### `analytics_advisor.py` — ChatAgent that calls a Fabric Data Agent service tool

Identical to InventoryConcierge in shape.The single tool `query_analytics(question)`
is the Fabric Data Agent client from `tools/fabric_data_agent_tools.py`.
Read that tool's source to see the REST call.

### `policy_advisor.py` — Foundry PromptAgent v1 with the built-in AI Search tool

```python
import httpx
from azure.identity import DefaultAzureCredential

# 1. Mint an Entra token for the Foundry data plane.
token = DefaultAzureCredential().get_token("https://ai.azure.com/.default").token

# 2. POST to the agent's OpenAI Responses endpoint.
url = f"{project_endpoint}/agents/PolicyAdvisor/endpoint/protocols/openai/responses?api-version=v1"
r = httpx.post(url,
    headers={"Authorization": f"Bearer {token}",
             "Foundry-Features": "HostedAgents=V1Preview"},
    json={"model": "gpt-4.1",
          "input": [{"role": "user", "content": [{"type": "input_text", "text": user_message}]}],
          "tool_choice": "required"})

# 3. Parse `output[].message.content[].annotations[]` for AI Search citations.
```

The `PolicyAdvisor` PromptAgent is created in Foundry once by
`scripts/create_policy_advisor.py` (run from the postprovision hook).
That script uses `AIProjectClient.agents.create_version(...)` with a
`PromptAgentDefinition` containing an `AzureAISearchTool` — the same
modern surface used by the YAML-defined PromptAgents and hosted agents. Earlier versions of this
demo used the legacy Assistants API (`AgentsClient.create_agent` +
`threads.create` + `runs.create_and_process`); that classic agent is
auto-deleted by the deploy script if it's still hanging around so the
Foundry portal shows exactly one PolicyAdvisor of kind `prompt`.

### `personal_supply_assistant.py` — Long-term-memory wrapper around a ChatAgent

Wraps an in-process ChatAgent.On every turn:
1. **Retrieve**: `memory_store.recall(user_id, query)` returns relevant memories.
2. **Respond**: prepend memories to the agent prompt.
3. **Store**: extract new facts from the assistant turn (heuristics +
   optional LLM extraction) and persist to SQLite.

### `supply_ops_router.py` — Multi-agent workflow built with WorkflowBuilder

```python
builder = WorkflowBuilder()
builder.add_node("analyst", inventory_analyst.build())
builder.add_node("forecaster", demand_forecaster.build())
builder.add_node("planner", procurement_planner.build())
builder.add_edge("analyst", "forecaster")
builder.add_edge("forecaster", "planner")
workflow = builder.build()
```

The HITL gate sits between `planner` and the supplier order step:
total over `HITL_THRESHOLD_USD` → enqueue in `store.approvals`, emit
`needs_approval` SSE; the user clicks Approve in the UI which resolves
the awaiter and resumes the workflow.

### Foundry PromptAgents (defined in YAML) — `prompt_agents/`

Each subfolder there is a standalone agent definition (`agent-config.yaml`)
deployed by `prompt_agents/deploy_all.py`. They share the same instructions
as the in-process versions but get tools from the OpenAPI spec served at
`https://<backend>/agent-tools/openapi.json`. See `prompt_agents/README.md`.

### Foundry hosted (containerized) agents — `hosted_agents/`

Each subfolder is a self-contained container image source (`main.py`,
`tools.py`, `Dockerfile`, `agent.yaml`) deployed by
`scripts/deploy_hosted_agents.py`. They share the same instructions and
tool surfaces as their in-process twins but the container runs inside
Foundry's data plane with its own managed identity. The FastAPI proxy
in `backend/hosted_agents.py` exposes them via `/api/hosted/<name>/chat`
so the React UI can render them with the same SSE shape as everything
else. See `hosted_agents/README.md` and the
[Foundry hosted-agents docs](https://learn.microsoft.com/azure/ai-foundry/agents/concepts/hosted-agents).

## Adding a new agent

1. Pick a pattern above that matches your shape.
2. Copy the closest file, rename, edit the `INSTRUCTIONS`.
3. Add the tool list (or OpenApiTool config for the PromptAgent variant).
4. Wire it into `backend/main.py` with a new SSE route.
5. Add a frontend page in `frontend/src/pages/` and a nav entry.

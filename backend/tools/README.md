# `backend/tools/` — Tool pattern catalog

The `@tool` Python functions in this folder are what the in-process ChatAgent
patterns actually do.Each file demonstrates a different way to wrap a
data source as an agent tool.

| File | Pattern | Notes |
|---|---|---|
| `databricks_tools.py` | **Direct database** — Statements REST API or local DuckDB | Auth: PAT or AAD service-principal token. Falls back to a local DuckDB file (`data/state/contoso_logistics.db`) if `DATABRICKS_HOST` isn't set, so the demo always runs. |
| `fabric_data_agent_tools.py` | **Service-mediated** — delegate to a Fabric Data Agent | One `@tool query_analytics(question)` that POSTs to the Fabric Data Agent's `aiassistant/openai/threads/runs` endpoint and assembles the streamed answer. **Returns a clear "not configured" error** if the env vars are missing — never fakes data. |
| `ai_search_tools.py` | **Search index** — Azure AI Search SDK | `search_knowledge(query, top_k)` over the `contoso-policies` index. Used by InventoryConcierge to cite policies inline. |
| `supplier_tools.py` | **Mock external API** — clearly flagged | `get_supplier_quote`, `place_supplier_order`. Returns deterministic responses from `data/supplier_ledger.json`. The docstring tells the user to swap with a real EDI/REST integration. |

## How a tool gets discovered by the agent

```python
@tool
def get_inventory_snapshot(location_id: str | None = None) -> str:
    """Return the latest inventory snapshot for a location, or all locations
    if location_id is None. Includes on-hand units, safety stock, and status."""
    ...
```

The Agent Framework introspects:
- Function name → tool name
- Parameter type hints + names → JSON schema
- Docstring → tool description

Then it sends that schema to the model in the `tools` array of the chat
completion request. No manual schema authoring.

## Auth flow

All four files use this pattern:

```python
from azure.identity import DefaultAzureCredential
_credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
```

That works for:
- Local dev (your `az login` user)
- Container Apps (the system-assigned MI)
- GitHub Actions or any CI with a federated credential

The Databricks tool prefers `DATABRICKS_TOKEN` (PAT) when set, since
PATs are the easier path for a customer demo.

## Adding a new tool

1. Pick the right file (or create a new `<source>_tools.py`).
2. Write a `@tool`-decorated function with a clear docstring.
3. Add it to the relevant agent's `tools=[...]` list.
4. (Optional) Expose it in `backend/agent_tools.py` if you want PromptAgents to call it via OpenAPI.

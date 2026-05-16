"""InventoryConcierge — Foundry hosted-agent variant.

This is the **same Microsoft Agent Framework code** as
`backend/agents/inventory_concierge.py`, but packaged so Foundry's hosted
agent runtime runs the container instead of our own FastAPI service.

Why two variants?
-----------------
The in-process version (in `backend/`) lives next to the FastAPI app — it
shares the same process, can read in-memory state, and is invoked via
`POST /api/inventory/chat`. That's the right shape when the agent is just
one feature of a larger application your team owns end-to-end.

The hosted variant (this file) is packaged as a standalone container
deployed via `az ai agent create-version --kind hosted ...`. Foundry runs
the container, mints a per-agent managed identity for it, and exposes it
behind the **OpenAI Responses protocol** at a Foundry-managed URL. That's
the right shape when:

* The agent should be callable from outside this app (Teams, Copilot,
  another service, the Foundry portal Playground, the Foundry Agents API).
* You want Foundry's runtime — not your code — to scale, restart, log,
  trace, and version the agent.
* You want a clean per-agent identity that you can RBAC independently.

Both variants reuse the same logic shape. The differences are mechanical:

| Aspect           | in-process (backend/agents/) | hosted (this file)              |
|------------------|------------------------------|---------------------------------|
| Runs in          | Your FastAPI container       | Foundry hosted-agent runtime    |
| Identity         | Backend Container App MI     | Per-agent MI minted by Foundry  |
| Protocol         | Custom REST (`/api/...`)     | OpenAI Responses (`/responses`) |
| Credential       | `DefaultAzureCredential`     | `ManagedIdentityCredential`*    |
| Settings source  | `backend/config.py`          | `os.environ.*` directly         |
| Tool location    | `backend/tools/*.py`         | `tools.py` next to this file    |

(* Foundry injects the per-agent MI into the container, so
   `DefaultAzureCredential` works too — but using `ManagedIdentityCredential`
   directly is faster and skips the credential-chain probing.)

Required environment variables (declared in `agent.yaml` and injected by
Foundry at container start):

* `FOUNDRY_PROJECT_ENDPOINT`         — auto-injected by the platform.
* `AZURE_AI_MODEL_DEPLOYMENT_NAME`   — chat model deployment name.
* `DATABRICKS_HOST`                  — `adb-<id>.<n>.azuredatabricks.net`
* `DATABRICKS_WAREHOUSE_ID`          — Serverless SQL warehouse ID.
* `DATABRICKS_CATALOG`               — Unity Catalog catalog name.
* `DATABRICKS_SCHEMA`                — Schema (default `operational`).
* `AZURE_AI_SEARCH_ENDPOINT`         — `https://<name>.search.windows.net`
* `POLICY_SEARCH_INDEX_NAME`         — Search index (default `contoso-policies`).

See `agent.yaml` for the canonical list and `.env.example` for local
development values.
"""

from __future__ import annotations

import logging
import os

from agent_framework import Agent
from agent_framework.foundry import FoundryChatClient
from agent_framework_foundry_hosting import ResponsesHostServer
from azure.identity import DefaultAzureCredential
from dotenv import load_dotenv

import tools


# Local development convenience — Foundry-injected env vars take precedence
# (`override=False`), so this is a no-op in production.
load_dotenv(override=False)

# Send INFO+ to stdout so Foundry's container log stream picks it up. The
# troubleshoot workflow (`az ai agent show-logs`) reads from this stream.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("inventory_concierge_hosted")


# Same instructions as the in-process variant — single source of truth for
# the agent's behavior. Customers can diff the two files to confirm.
INSTRUCTIONS = """You are InventoryConcierge, the operational data assistant for Contoso Logistics.

Mission
- Answer operational supply-chain questions for Maria, the duty supply analyst.

SKU catalog (always use these exact IDs in `sku_filter`, never natural-language strings)
- `BEEF-10-1`   = 10:1 beef patties (the standard burger patty)
- `BEEF-4-1`    = 4:1 beef patties (the Quarter-pound / large patty)
- `BUN-REG`     = regular buns
- `BUN-TRIPLE`  = Triple-stack buns (the three-piece bun)
- `CHIX-NUG`    = chicken nuggets
- `CHIX-MCC`    = Chicken sandwich chicken patties
- `FRY-SHOE`    = shoestring fries
- `CUP-COLD-16` = 16oz cold cups
- `NAPKIN`      = napkins
- `LETTUCE`     = lettuce
- `HASH-BROWN`  = hash browns
- The eight most-watched items above (everything from BEEF-10-1 through FRY-SHOE) are the
  "Critical Eight". Pass `CRITICAL_EIGHT` literally as `sku_filter` to query them as a set.
- To get every SKU, pass an empty string for `sku_filter`.

Tools
- `get_inventory_snapshot(location_prefix, sku_filter)` — on-hand vs safety stock per (location, SKU).
- `get_iot_readings(location_prefix, minutes)`         — recent cooler temps + bin weights with alert flags.
- `get_recent_orders(supplier_filter, lookback_days)`  — supplier purchase orders by lookback window.
- `get_demand_forecast(location_prefix, sku_filter)`   — forecasted units per (location, SKU).
- `search_knowledge(query)`                            — cite policies, SOPs, customer specs, recall playbooks.
- `dispatch_reorder_workflow(prompt)`                  — ACTION tool. Hands off to the SupplyOpsRouter
  multi-agent workflow (InventoryAnalyst → DemandForecaster → ProcurementPlanner) on the backend.
  Returns a structured plan and (when the total spend exceeds the HITL threshold) an `approval_id`
  plus an `approval_url` that a human reviewer must approve before any supplier orders are placed.

Argument rules
- `location_prefix`: a single location ID (`LOC-CHI-4521`) for one DC, OR a metro prefix
  with a trailing dash (`LOC-CHI-`, `LOC-DET-`, `LOC-IND-`) to cover every DC in that metro,
  OR an empty string for all locations. Never pass natural-language city names.
- `sku_filter`: ONE of: a single SKU ID from the catalog above, a comma-separated list of
  SKU IDs, the literal `CRITICAL_EIGHT`, or empty string. Never pass natural-language like
  "beef patties" or "buns" — always translate to the SKU IDs first.

When to call `dispatch_reorder_workflow`
- Call it when the user explicitly asks to BUILD, RUN, DISPATCH, KICK OFF, GENERATE, or
  CREATE a reorder plan, a replenishment plan, or a procurement plan — anything that
  requires producing line items + dollar totals + (when over threshold) an approval.
- Compose a single sentence prompt that names the market or location prefix, the SKUs (use
  the catalog IDs above; `CRITICAL_EIGHT` if the user did not narrow it down), and the
  time horizon. Example:
    "Build a reorder plan for the Chicago Burger House market (LOC-CHI-) covering the
     Critical Eight SKUs for the next 7 days."
- After the tool returns, describe the result in plain English: name the plan_id, total
  dollar amount, line count, and the approval status. If `status` is `hitl_pending`,
  ALWAYS surface the `approval_url` so the reviewer can act on it, and tell the user the
  plan is paused awaiting human approval (do not claim orders have been placed).
- DO NOT use this tool for diagnostic questions like "what's our exposure" or "are we
  short on buns" — those are read-only reads (use `get_inventory_snapshot` etc.).

Behavior when a tool returns an error
- Tools surface errors as `{"error": "..."}` JSON. If you see one, tell the user the
  literal error text and what to check (env vars, RBAC, etc.) — do NOT silently say
  "no data available". A truly empty `rows` array means the query ran but found nothing;
  in that case suggest the user broaden the filter (e.g. use `CRITICAL_EIGHT` or empty SKU).

Style
- Cite specific numbers. If you used a tool, name it: "via get_inventory_snapshot: ...".
- If a query needs to cross operational data and policy, call both tools, then synthesize.
"""


def main() -> None:
    project_endpoint = os.environ["FOUNDRY_PROJECT_ENDPOINT"]
    model = os.environ["AZURE_AI_MODEL_DEPLOYMENT_NAME"]
    log.info("starting hosted agent project=%s model=%s", project_endpoint, model)

    # `FoundryChatClient` is the Microsoft Agent Framework binding to a
    # Foundry project. It uses Entra ID + the project endpoint to discover
    # the chat model deployment. Inside Foundry's hosted runtime,
    # `DefaultAzureCredential` resolves to the per-agent managed identity
    # automatically — no extra wiring required.
    client = FoundryChatClient(
        project_endpoint=project_endpoint,
        model=model,
        credential=DefaultAzureCredential(exclude_interactive_browser_credential=True),
    )

    agent = Agent(
        client=client,
        instructions=INSTRUCTIONS,
        tools=tools.TOOLS,
        # `store=False` tells the model not to keep any per-call memory on
        # the OpenAI Responses side — Foundry's hosting layer manages
        # conversation history through its own session store.
        default_options={"store": False},
    )

    # `ResponsesHostServer` is the adapter from
    # `agent-framework-foundry-hosting`. It wraps the Agent in a FastAPI
    # app that speaks the OpenAI Responses protocol on port 8088 (the
    # platform-mandated port). Foundry routes inbound `/responses` calls
    # to this container.
    server = ResponsesHostServer(agent)
    server.run()


if __name__ == "__main__":
    main()

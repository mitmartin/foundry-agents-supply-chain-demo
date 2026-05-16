"""InventoryConcierge (in-process reference) — ChatAgent with Python tools.

📌 **Reference only — not wired into the running demo.**

This file shows the simplest in-process pattern: build a ChatAgent in the
backend, attach `@tool` Python functions, and stream responses through
FastAPI. The deployed demo uses a Foundry **hosted** variant of this same
agent (see `hosted_agents/inventory_concierge_hosted/`) — `main.py` proxies
to that container instead of importing this file. Keeping both side by
side lets you compare:

    in-process (this file)     →  fast iteration, full Python access, FastAPI owns the runtime
    hosted    (containerized)  →  per-agent managed identity, callable from Teams / Copilot,
                                  visible in the Foundry Agents pane, evaluated by Foundry

The simplest agent shape Foundry supports:

    FoundryChatClient(project, model, credential).as_agent(
        name=..., instructions=..., tools=[python_callables...],
    )

The Microsoft Agent Framework introspects each callable's type hints and
docstring to build the JSON tool schema the model sees. That means adding
a new tool is just writing a Python function with a `@tool` decorator and
appending it to the `tools=[...]` list — no schema files, no manifest,
no manual registration in the Foundry portal.

Why this pattern
----------------
* Fastest path from "I have a Python function" → "the model can call it".
* Tools execute in-process with the FastAPI server, so they have first-
  class access to your DB drivers, secrets manager, internal SDKs, etc.
* You own the latency budget and concurrency model.

When NOT to use this pattern
----------------------------
* If you want the agent to be **callable from outside this app** (Teams,
  Copilot, another service), use the **Foundry PromptAgent** flavor
  in `policy_advisor.py` + `prompt_agents/` instead.
* If the question is "ask anything about a big analytics dataset", prefer
  the **Fabric Data Agent** pattern in `analytics_advisor.py`.

Tools attached
--------------
* `databricks_tools.get_inventory_snapshot`  — current on-hand vs safety stock
* `databricks_tools.get_iot_readings`        — recent cooler temps + bin weights
* `databricks_tools.get_recent_orders`       — open / closed supplier POs
* `databricks_tools.get_demand_forecast`     — 7-day forecast per (location, SKU)
* `ai_search_tools.search_knowledge`         — cross-reference internal policies
"""

from __future__ import annotations

# Microsoft Agent Framework — see https://learn.microsoft.com/azure/ai-foundry/
# `FoundryChatClient` is the framework's binding to a Foundry project. It uses
# Entra ID + the project endpoint to discover model deployments and (for the
# PromptAgent variant) the agent registry.
from agent_framework.foundry import FoundryChatClient
from azure.identity import DefaultAzureCredential

from backend.config import get_settings
from backend.tools import ai_search_tools, databricks_tools


INSTRUCTIONS = """You are InventoryConcierge, the operational data assistant for Contoso Logistics.

Mission
- Answer operational supply-chain questions for Maria, the duty supply analyst.
- The "Critical Eight SKUs" are the eight high-velocity items Contoso watches most closely
  (beef patties, buns, cups, lids, fries, chicken nuggets, napkins, lettuce). Use the literal
  argument value `CRITICAL_EIGHT` whenever the user mentions them.

Tools
- `get_inventory_snapshot` — current units vs safety stock per (location, SKU).
- `get_iot_readings`       — recent cooler temps + bin weights with alert flags.
- `get_recent_orders`      — supplier purchase orders by lookback window.
- `get_demand_forecast`    — forecasted units per (location, SKU).
- `search_knowledge`       — cite policies, SOPs, customer specs, recall playbooks.

Style
- Cite specific numbers. If you used a tool, name it: "via get_inventory_snapshot: ...".
- When asked about an entire metro, pass the location prefix with a trailing dash
  (e.g. `LOC-CHI-`) — the tools interpret that as a wildcard for that market.
- If a query needs to cross operational data and policy, call both tools, then synthesize.
"""


def build():
    """Construct the InventoryConcierge ChatAgent.

    Each call returns a fresh agent. `main.py` caches one instance per
    process via a module-level singleton, but tests can call `build()`
    directly to get an isolated agent.
    """
    settings = get_settings()

    # The reasoning-capable model is preferred so the front-end can stream
    # real chain-of-thought summaries (`reasoning.summary` events) into the
    # ReasoningPanel rather than synthesizing fake "thinking" text.
    client = FoundryChatClient(
        project_endpoint=settings.foundry_endpoint,
        model=settings.foundry_reasoning_model,
        credential=DefaultAzureCredential(exclude_interactive_browser_credential=True),
    )

    # `as_agent(...)` registers the agent with this client and attaches the
    # tools. The framework reads each tool's annotations + docstring to build
    # the JSON Schema the model uses to call them.
    return client.as_agent(
        name="InventoryConcierge",
        instructions=INSTRUCTIONS,
        tools=(*databricks_tools.TOOLS, *ai_search_tools.TOOLS),
    )

"""AnalyticsAdvisor (in-process reference) — ChatAgent + Fabric Data Agent tool.

📌 **Reference only — not wired into the running demo.**

This file shows the in-process pattern: build a ChatAgent here in the
backend, attach a tool that forwards the question to a Microsoft Fabric
Data Agent (created by the customer in the Fabric portal), and stream
responses back through FastAPI. The deployed demo uses a Foundry
**hosted** variant of this same agent
(see `hosted_agents/analytics_advisor_hosted/`) — `main.py` proxies to
that container instead of importing this file. Both files are kept so
you can diff them and decide which pattern fits your own scenario.

Same `FoundryChatClient.as_agent(...)` shape as InventoryConcierge, but
instead of writing SQL ourselves we expose a single tool that forwards
the question to a Microsoft Fabric Data Agent. The Data Agent translates
the natural-language question to SQL/DAX, runs it against a Lakehouse,
and returns the answer.

Why this pattern
----------------
For analytics-style data, the schema is large, the questions are
open-ended, and the Fabric Data Agent already understands the semantic
layer. It's faster to ship a wrapper around the Data Agent than to
hand-author every query as a separate tool.

When NOT to use
---------------
For operational data with known query shapes and tight latency budgets,
prefer `inventory_concierge.py` (direct SQL via tools you
control end-to-end).

Setup
-----
The Fabric Data Agent itself is created manually in the Fabric portal.
See `FABRIC_DATA_AGENT_SETUP.md` for the one-time procedure.
"""

from __future__ import annotations

from agent_framework.foundry import FoundryChatClient
from azure.identity import DefaultAzureCredential

from backend.config import get_settings
from backend.tools import ai_search_tools, fabric_data_agent_tools


INSTRUCTIONS = """You are AnalyticsAdvisor, the historical-analytics assistant for Contoso Logistics.

Mission
- Answer analytics-style questions about historical sales, demand trends,
  customer mix, and SKU velocity using the Fabric Data Agent.

Tools
- `query_analytics`  — forwards a natural-language question to the Fabric
                       Data Agent. Use it for ANY data question — the Data
                       Agent owns SQL authoring against the lakehouse.
- `search_knowledge` — cite policies, customer specs, or playbooks.

Style
- Always run `query_analytics` first for data questions. Quote the key
  numbers from its answer verbatim.
- When the question needs both data + policy, call both tools and synthesize.
- If `query_analytics` returns `ok: false`, surface the message to the
  user and suggest they verify the Fabric Data Agent setup
  (see FABRIC_DATA_AGENT_SETUP.md).
"""


def build():
    """Construct the AnalyticsAdvisor ChatAgent."""
    settings = get_settings()

    client = FoundryChatClient(
        project_endpoint=settings.foundry_endpoint,
        model=settings.foundry_reasoning_model,
        credential=DefaultAzureCredential(exclude_interactive_browser_credential=True),
    )

    return client.as_agent(
        name="AnalyticsAdvisor",
        instructions=INSTRUCTIONS,
        tools=(*fabric_data_agent_tools.TOOLS, *ai_search_tools.TOOLS),
    )

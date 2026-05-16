"""AnalyticsAdvisor — Foundry hosted-agent variant.

Twin of `backend/agents/analytics_advisor.py`, packaged so Foundry's
hosted-agent runtime runs the container instead of our FastAPI service.
See the `hosted_agents/inventory_concierge_hosted/main.py` doc-string
for the in-process vs hosted comparison table — the same trade-offs
apply here verbatim.

What's different from the inventory variant
-------------------------------------------
This agent's data plane is a Microsoft Fabric Data Agent (an LLM-backed
analytics assistant the customer creates manually in the Fabric portal —
see `FABRIC_DATA_AGENT_SETUP.md`). Instead of authoring SQL ourselves,
we hand the user's question to the Data Agent over Fabric's
OpenAI-compatible REST API and return the answer.

Required environment variables (declared in `agent.yaml`):

* `FOUNDRY_PROJECT_ENDPOINT`         — auto-injected by the platform.
* `AZURE_AI_MODEL_DEPLOYMENT_NAME`   — chat model deployment name.
* `FABRIC_WORKSPACE_ID`              — UUID of the Fabric workspace.
* `FABRIC_DATA_AGENT_ID`             — UUID of the published Data Agent.
* `FABRIC_DATA_AGENT_AUDIENCE`       — Token audience (default works for
                                       public Azure).
* `AZURE_AI_SEARCH_ENDPOINT`         — Search endpoint URL.
* `POLICY_SEARCH_INDEX_NAME`         — Search index (default `contoso-policies`).

If `FABRIC_*` are unset the `query_analytics` tool returns a clear "not
configured" error instead of crashing — that mirrors the in-process
variant's graceful-degrade behavior so the agent at least surfaces a
useful message in environments where Fabric isn't set up yet.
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


load_dotenv(override=False)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("analytics_advisor_hosted")


# Same instructions string as the in-process variant. Diff against
# `backend/agents/analytics_advisor.py` to confirm.
INSTRUCTIONS = """You are AnalyticsAdvisor, the historical-analytics assistant for Contoso Logistics.

Mission
- Answer analytics-style questions about your supply chain — historical
  sales, supplier scorecards, carrier performance, demand trends, customer
  mix, SKU velocity, and anything else the connected Fabric Data Agent has
  access to. The Fabric Data Agent owns the schema; you just relay
  questions and synthesize the answers.

Tools
- `query_analytics`  — forwards a natural-language question to the Fabric
                       Data Agent. Use it for EVERY data question. The
                       Data Agent translates to SQL/DAX, runs it against
                       the connected lakehouses/warehouses, and returns a
                       natural-language answer with the underlying
                       numbers cited verbatim.
- `search_knowledge` — cite Contoso policies, customer specs, or
                       playbooks (Azure AI Search).

Style
- Always run `query_analytics` first for data questions. Quote the key
  numbers from its answer verbatim — never invent numbers.
- If you don't know what data is available, ask `query_analytics` "what
  data sources do you have access to and what tables?" — the Data Agent
  will describe its own schema.
- When a question needs both data + policy, call both tools and
  synthesize. Cite the policy doc in your answer.
- If `query_analytics` returns `ok: false` (e.g. `not_configured`),
  surface the message to the user and link them to
  FABRIC_DATA_AGENT_SETUP.md so they can finish the one-time portal
  setup.
"""


def main() -> None:
    project_endpoint = os.environ["FOUNDRY_PROJECT_ENDPOINT"]
    model = os.environ["AZURE_AI_MODEL_DEPLOYMENT_NAME"]
    log.info("starting hosted agent project=%s model=%s", project_endpoint, model)

    client = FoundryChatClient(
        project_endpoint=project_endpoint,
        model=model,
        credential=DefaultAzureCredential(exclude_interactive_browser_credential=True),
    )

    agent = Agent(
        client=client,
        instructions=INSTRUCTIONS,
        tools=tools.TOOLS,
        default_options={"store": False},
    )

    server = ResponsesHostServer(agent)
    server.run()


if __name__ == "__main__":
    main()

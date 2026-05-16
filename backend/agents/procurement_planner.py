"""ProcurementPlanner — workflow node 3 of the reorder workflow.

Receives the (location, SKU, recommended_cases) table from
`demand_forecaster.py` and produces the final reorder plan as a JSON
object the FastAPI route can deserialize and route through the HITL
approval queue.

Tools attached: supplier quote + AI Search for policy compliance. The
write tool (`place_supplier_order`) is intentionally NOT attached here —
the human-in-the-loop gate runs after this agent in `main.py`.
"""

from __future__ import annotations

from agent_framework.foundry import FoundryChatClient
from azure.identity import DefaultAzureCredential

from backend.config import get_settings
from backend.tools import ai_search_tools, supplier_tools

INSTRUCTIONS = """You are ProcurementPlanner, the final agent in the Reorder Workflow.

Input
- A table of (location_id, sku_id, recommended_cases) rows from DemandForecaster.

Job
1. For each row, call `get_supplier_quote` to size the order. Default to `rush=False`.
   Optionally call `search_knowledge` to check rush-shipment / cold-chain policy.
2. Aggregate everything into a single JSON object (NO prose around it):

   {
     "summary": "<one-line plain-English summary>",
     "total_usd": <number>,
     "lines": [
       {
         "location_id": "...",
         "sku_id": "...",
         "supplier": "...",
         "qty_cases": <int>,
         "unit_cost_usd": <number>,
         "extended_usd": <number>,
         "expected_delivery_ts": "<iso>",
         "rush": <bool>,
         "notes": "<one-line rationale, cite policy if used>"
       }
     ]
   }

3. Do NOT call `place_supplier_order` — the HITL gate runs after this agent.

Return ONLY valid JSON. No markdown fences, no commentary.
"""


def build():
    settings = get_settings()
    client = FoundryChatClient(
        project_endpoint=settings.foundry_endpoint,
        model=settings.foundry_model,
        credential=DefaultAzureCredential(exclude_interactive_browser_credential=True),
    )
    return client.as_agent(
        name="ProcurementPlanner",
        instructions=INSTRUCTIONS,
        tools=(
            supplier_tools.get_supplier_quote,
            *ai_search_tools.TOOLS,
        ),
    )

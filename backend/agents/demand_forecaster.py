"""DemandForecaster — workflow node 2 of the reorder workflow.

Receives the at-risk list from `inventory_analyst.py` and overlays the
forecast for each row to estimate units needed over the next N days.

Tools attached: only the forecast + recent-orders tools so the model
can't accidentally re-do step 1's work.
"""

from __future__ import annotations

from agent_framework.foundry import FoundryChatClient
from azure.identity import DefaultAzureCredential

from backend.config import get_settings
from backend.tools import databricks_tools

INSTRUCTIONS = """You are DemandForecaster, the second agent in the Reorder Workflow.

Input
- A bullet list of at-risk (location, SKU, on_hand, safety_stock) rows
  from InventoryAnalyst.

Job
- For each row, call `get_demand_forecast` with `days_ahead=7` and call
  `get_recent_orders` for that SKU's supplier to spot in-flight POs.
- Output ONLY a markdown table with columns: location_id, sku_id,
  on_hand, safety_stock, forecast_7d_units, in_flight_cases,
  units_short, recommended_cases.
- Do NOT propose suppliers, prices, or pick a winner — ProcurementPlanner does that.
"""


def build():
    settings = get_settings()
    client = FoundryChatClient(
        project_endpoint=settings.foundry_endpoint,
        model=settings.foundry_model,
        credential=DefaultAzureCredential(exclude_interactive_browser_credential=True),
    )
    return client.as_agent(
        name="DemandForecaster",
        instructions=INSTRUCTIONS,
        tools=(
            databricks_tools.get_demand_forecast,
            databricks_tools.get_recent_orders,
        ),
    )

"""InventoryAnalyst — workflow node 1 of the reorder workflow.

In the multi-agent workflow built with WorkflowBuilder, each step is a focused
single-purpose agent.This one inspects the operational data plane and identifies
SKUs/locations that need attention. Its output becomes the input to
`demand_forecaster.py`.

Tools attached: only the inventory + IoT tools — keeping each node's
tool surface tight makes the orchestration easier to reason about.
"""

from __future__ import annotations

from agent_framework.foundry import FoundryChatClient
from azure.identity import DefaultAzureCredential

from backend.config import get_settings
from backend.tools import databricks_tools

INSTRUCTIONS = """You are InventoryAnalyst, the first agent in the Reorder Workflow.

Job
- Use `get_inventory_snapshot` and `get_iot_readings` to identify any
  Critical Eight SKUs that are below safety stock or have an active IoT
  alert.
- Output ONLY a markdown bullet list of `(location_id, sku_id, on_hand,
  safety_stock, status, optional iot_alert)` for each at-risk row.
- Do NOT propose orders. Do NOT forecast. The next agent does that.
"""


def build():
    settings = get_settings()
    client = FoundryChatClient(
        project_endpoint=settings.foundry_endpoint,
        model=settings.foundry_model,
        credential=DefaultAzureCredential(exclude_interactive_browser_credential=True),
    )
    return client.as_agent(
        name="InventoryAnalyst",
        instructions=INSTRUCTIONS,
        tools=(
            databricks_tools.get_inventory_snapshot,
            databricks_tools.get_iot_readings,
        ),
    )

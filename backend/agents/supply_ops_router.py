"""SupplyOpsRouter — chains the three reorder agents end-to-end with structured
streaming events for the UI.

InventoryAnalyst → DemandForecaster → ProcurementPlanner → (caller handles HITL)

The chain is implemented as a manual sequential run so we can stream rich
per-agent events (start / chunk / done) and survive the Foundry Responses-API
quirk where chained tool-using PromptAgents can reject the prior agent's raw
message envelope. `build_workflow()` returns the equivalent `WorkflowBuilder`
graph for the "look — same SDK" talking point on stage.

The HITL gate lives one level up (in the FastAPI `/workflows/run` route) so
the audience can SEE the plan in the UI before approving — that's a stronger
demo moment than an opaque pause inside the workflow.
"""

from __future__ import annotations

import json
import logging
from typing import Any, AsyncIterator

from agent_framework import WorkflowBuilder

from backend.agents import demand_forecaster, inventory_analyst, procurement_planner

logger = logging.getLogger("contoso_logistics.supply_ops_router")


def build_workflow():
    """Return a built WorkflowBuilder graph: analyst → forecaster → planner.

    Used for the 'show the code' talking point. Functionally equivalent to
    `stream_reorder_plan` for the happy path.
    """
    analyst = inventory_analyst.build()
    forecaster = demand_forecaster.build()
    planner = procurement_planner.build()

    # WorkflowBuilder treats each agent as an executor node. add_edge(A, B)
    # means A's completed output becomes B's input, so the fluent chain below
    # reads exactly like the stage story: analyst → forecaster → planner.
    return (
        WorkflowBuilder(start_executor=analyst)
        .add_edge(analyst, forecaster)
        .add_edge(forecaster, planner)
        .build()
    )


async def _stream_one(agent, agent_name: str, prompt: str) -> AsyncIterator[dict[str, Any]]:
    """Run a single agent with streaming, yielding start/chunk/done events.

    Returns a dict event of type 'agent_done' as the final yield, with the
    full accumulated text on `output`.

    If the streaming call fails (e.g. transient telemetry or Foundry quirks),
    we fall back to a single non-streaming `agent.run(prompt)` so the chain
    still produces output for the next agent.
    """
    yield {"type": "agent_start", "agent": agent_name}

    pieces: list[str] = []
    try:
        async for update in agent.run(prompt, stream=True):
            delta = getattr(update, "text", None) or ""
            if delta:
                pieces.append(delta)
                yield {"type": "agent_chunk", "agent": agent_name, "delta": delta}
        full = "".join(pieces)
        if not full:
            resp = await agent.run(prompt)
            full = resp.text or ""
            if full:
                yield {"type": "agent_chunk", "agent": agent_name, "delta": full}
    except Exception as ex:
        logger.warning(
            "%s streaming failed (%s); retrying non-streaming.",
            agent_name,
            type(ex).__name__,
        )
        try:
            resp = await agent.run(prompt)
            full = resp.text or ""
            if full:
                yield {"type": "agent_chunk", "agent": agent_name, "delta": full}
        except Exception:
            full = "".join(pieces)
            if not full:
                raise

    yield {"type": "agent_done", "agent": agent_name, "output": full}


async def stream_reorder_plan(prompt: str) -> AsyncIterator[dict[str, Any]]:
    """Run the analyst → forecaster → planner chain, yielding UI-friendly events.

    Yielded event shapes:
      {"type": "agent_start",  "agent": "InventoryAnalyst"}
      {"type": "agent_chunk",  "agent": "...", "delta": "..."}
      {"type": "agent_done",   "agent": "...", "output": "..."}
      {"type": "workflow_done","plan": {...} | None, "raw": "..."}
    """
    analyst = inventory_analyst.build()
    forecaster = demand_forecaster.build()
    planner = procurement_planner.build()

    analyst_text = ""
    forecaster_text = ""
    planner_text = ""

    async for ev in _stream_one(analyst, "InventoryAnalyst", prompt):
        if ev["type"] == "agent_done":
            analyst_text = ev["output"]
        yield ev

    async for ev in _stream_one(forecaster, "DemandForecaster", analyst_text or prompt):
        if ev["type"] == "agent_done":
            forecaster_text = ev["output"]
        yield ev

    async for ev in _stream_one(planner, "ProcurementPlanner", forecaster_text or analyst_text or prompt):
        if ev["type"] == "agent_done":
            planner_text = ev["output"]
        yield ev

    plan = _try_extract_plan(planner_text)
    yield {"type": "workflow_done", "plan": plan, "raw": planner_text}


def _try_extract_plan(raw: str) -> dict[str, Any] | None:
    """Best-effort: find the first {...} JSON block and parse it."""
    s = (raw or "").strip()
    if not s:
        return None
    for fence in ("```json", "```"):
        if s.startswith(fence):
            s = s[len(fence):]
        if s.endswith("```"):
            s = s[: -3]
    s = s.strip()
    start = s.find("{")
    end = s.rfind("}")
    if start == -1 or end == -1 or end <= start:
        return None
    try:
        return json.loads(s[start : end + 1])
    except Exception:
        return None

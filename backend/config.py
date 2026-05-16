"""Centralized settings for the Foundry agents supply-chain reference app.

What this is
------------
A single Pydantic-flavored settings object that every backend module reads from.
Putting all environment-variable parsing in one place makes it easy to:

* Document every knob in `.env.sample` (one variable, one place).
* Swap between local-dev mode (DuckDB + no Fabric/AI Search) and the full
  Azure path (Databricks + Fabric Data Agent + AI Search) by setting env vars
  rather than editing code.
* Test individual components without booting the FastAPI app.

Pattern demonstrated
--------------------
12-factor configuration: every secret, endpoint, and feature flag comes from
the environment. Reasonable defaults keep `python -c "from backend.main import app"`
working in a fresh checkout.

Related files
-------------
* `.env.sample`           — every variable documented with comments.
* `backend/main.py`       — wires settings into the FastAPI app on startup.
* `backend/tools/*.py`    — each tool reads its endpoint config from here.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv

# Resolve the repo root from this file's location so the app behaves the same
# whether it is launched via `python backend/main.py`, `uvicorn backend.main:app`
# from the repo root, or inside a container (working dir = /app).
_REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_REPO_ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    """Strongly-typed view of every environment variable the backend reads.

    Frozen so accidental writes blow up loudly, and `lru_cache` below makes
    `get_settings()` cheap to call from anywhere in the request hot path.
    """

    # ----- Foundry project + model deployments -----
    # Foundry project endpoint (looks like https://<account>.services.ai.azure.com/api/projects/<project>).
    foundry_endpoint: str
    # Default chat model deployment name. Used by the conversational agents.
    foundry_model: str
    # Reasoning-capable model deployment (e.g. `gpt-5-mini`). When set to a
    # reasoning family, `main.py` enables `reasoning.summary` so we can stream
    # real chain-of-thought into the UI.
    foundry_reasoning_model: str
    # Resource group hosting the Foundry account — used to build the Foundry
    # portal trace deep-link.
    foundry_project_resource_group: str | None

    # ----- PolicyAdvisor (PromptAgent v1 + AI Search) -----
    # PolicyAdvisor is now addressed by NAME (PromptAgent v1 surface). The
    # legacy POLICY_ADVISOR_AGENT_ID env var is still parsed for backward
    # compatibility but is no longer consulted by the runtime.
    policy_advisor_agent_id: str | None
    policy_advisor_agent_name: str
    policy_search_index_name: str

    # ----- Databricks (operational data plane for InventoryConcierge) -----
    # If DATABRICKS_HOST + DATABRICKS_TOKEN + DATABRICKS_WAREHOUSE_ID are set
    # we use the Databricks SQL Statements REST API. Otherwise we fall back to
    # the local DuckDB file (`data/state/contoso_logistics.db`) so a developer
    # can run the entire app offline.
    databricks_host: str | None
    databricks_token: str | None
    databricks_warehouse_id: str | None
    databricks_catalog: str
    databricks_schema: str

    # ----- Fabric Data Agent (analytics data plane for AnalyticsAdvisor) -----
    # Created manually by the customer in the Fabric portal — we read the IDs
    # they paste in. See `FABRIC_DATA_AGENT_SETUP.md` for the one-time setup.
    fabric_workspace_id: str | None
    fabric_data_agent_id: str | None
    # Fabric API audience. Default works for public Azure; sovereign clouds
    # can override to e.g. `https://api.fabric.azure.us/.default`.
    fabric_data_agent_audience: str

    # ----- Event Grid (optional IoT trigger surface) -----
    event_grid_endpoint: str | None
    event_grid_key: str | None

    # ----- HTTP server -----
    backend_host: str
    backend_port: int
    # Public URL of the frontend app (used to build deep-links such as
    # the Approvals page URL that the hosted agent can hand back to a user).
    frontend_url: str | None
    # Reorder plans above this dollar amount get routed through the human-in-
    # the-loop approval queue instead of executing automatically.
    hitl_threshold_usd: float

    # ----- Observability -----
    appinsights_conn_str: str | None

    # ----- Repo paths (derived, not from env) -----
    repo_root: Path
    seed_dir: Path
    knowledge_dir: Path

    # ---------- Convenience flags ----------

    @property
    def databricks_live(self) -> bool:
        """True when the Databricks REST path is fully configured.

        Either a PAT (``DATABRICKS_TOKEN``) or a managed identity / az-cli
        login that can mint Entra ID tokens for the Azure Databricks
        resource is sufficient — the actual token type is resolved at
        call time inside ``backend/tools/databricks_tools.py``.
        """
        return bool(self.databricks_host and self.databricks_warehouse_id)

    @property
    def fabric_data_agent_live(self) -> bool:
        """True when both Fabric workspace and Data Agent IDs are set."""
        return bool(self.fabric_workspace_id and self.fabric_data_agent_id)

    @property
    def event_grid_live(self) -> bool:
        return bool(self.event_grid_endpoint and self.event_grid_key)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached Settings instance. Safe to call on every request."""
    repo_root = _REPO_ROOT
    # Resolve frontend URL with a derivation fallback: if FRONTEND_URL isn't
    # injected (older deployments), derive it from BACKEND_URL by swapping
    # the "-backend-" / "backend." app-name segment with "-frontend-" /
    # "frontend.". Both Container Apps in this repo share the same CAE
    # default domain, so this works reliably.
    _frontend_url_env = os.environ.get("FRONTEND_URL") or None
    if not _frontend_url_env:
        _backend_url = os.environ.get("BACKEND_URL") or ""
        if "backend" in _backend_url:
            _frontend_url_env = _backend_url.replace("backend", "frontend", 1)

    return Settings(
        # Foundry
        foundry_endpoint=os.environ.get(
            "AZURE_AI_PROJECT_ENDPOINT",
            "https://example-foundry.services.ai.azure.com/api/projects/demo",
        ),
        foundry_model=os.environ.get("AZURE_AI_MODEL_DEPLOYMENT_NAME", "gpt-4.1"),
        foundry_reasoning_model=os.environ.get(
            "AZURE_AI_REASONING_MODEL_DEPLOYMENT_NAME",
            os.environ.get(
                "AZURE_AI_REASONING_MODEL",
                os.environ.get("AZURE_AI_MODEL_DEPLOYMENT_NAME", "gpt-4.1"),
            ),
        ),
        foundry_project_resource_group=(
            os.environ.get("AZURE_RESOURCE_GROUP")
            or os.environ.get("FOUNDRY_PROJECT_RESOURCE_GROUP")
            or None
        ),

        # PolicyAdvisor
        policy_advisor_agent_id=os.environ.get("POLICY_ADVISOR_AGENT_ID") or None,
        policy_advisor_agent_name=os.environ.get("POLICY_ADVISOR_AGENT_NAME", "PolicyAdvisor"),
        policy_search_index_name=os.environ.get("POLICY_SEARCH_INDEX_NAME", "contoso-policies"),

        # Databricks
        databricks_host=os.environ.get("DATABRICKS_HOST") or None,
        databricks_token=os.environ.get("DATABRICKS_TOKEN") or None,
        databricks_warehouse_id=os.environ.get("DATABRICKS_WAREHOUSE_ID") or None,
        databricks_catalog=os.environ.get("DATABRICKS_CATALOG", "contoso_logistics"),
        databricks_schema=os.environ.get("DATABRICKS_SCHEMA", "operational"),

        # Fabric Data Agent
        fabric_workspace_id=os.environ.get("FABRIC_WORKSPACE_ID") or None,
        fabric_data_agent_id=os.environ.get("FABRIC_DATA_AGENT_ID") or None,
        fabric_data_agent_audience=os.environ.get(
            "FABRIC_DATA_AGENT_AUDIENCE",
            "https://api.fabric.microsoft.com/.default",
        ),

        # Event Grid
        event_grid_endpoint=os.environ.get("EVENT_GRID_TOPIC_ENDPOINT") or None,
        event_grid_key=os.environ.get("EVENT_GRID_TOPIC_KEY") or None,

        # HTTP
        backend_host=os.environ.get("BACKEND_HOST", "0.0.0.0"),
        backend_port=int(os.environ.get("BACKEND_PORT", "8000")),
        frontend_url=_frontend_url_env,
        hitl_threshold_usd=float(os.environ.get("HITL_THRESHOLD_USD", "20000")),

        # Observability
        appinsights_conn_str=os.environ.get("APPLICATIONINSIGHTS_CONNECTION_STRING") or None,

        # Paths
        repo_root=repo_root,
        seed_dir=repo_root / "data" / "seed",
        knowledge_dir=repo_root / "knowledge",
    )

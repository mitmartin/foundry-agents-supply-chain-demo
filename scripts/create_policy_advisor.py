"""Create or update the PolicyAdvisor **PromptAgent v1** for Contoso policies.

This creates a Foundry **PromptAgent v1** with the built-in AI Search tool:
the modern, versioned PromptAgent surface — *not* the legacy Assistants API —
wired up with the built-in `AzureAISearchTool` against the `contoso-policies`
index.

The script connects to a Microsoft Foundry project with
DefaultAzureCredential, resolves an AAD-backed Azure AI Search project
connection, and creates or updates a PromptAgent named PolicyAdvisor via
``AIProjectClient.agents.create_version(...)``.

If a *legacy* Assistants-API agent with the same name still exists in the
project (left over from earlier deploys of this script), it is deleted
first so the Foundry portal "Agents" pane shows exactly one PolicyAdvisor
of kind ``prompt``.

Required environment variables:
  AZURE_AI_PROJECT_ENDPOINT
  AZURE_AI_MODEL_DEPLOYMENT_NAME
  AZURE_SEARCH_ENDPOINT
Optional environment variables:
  POLICY_SEARCH_INDEX_NAME (default: contoso-policies)
  POLICY_ADVISOR_AGENT_NAME (default: PolicyAdvisor)

Run locally:
  python scripts/create_policy_advisor.py
"""
from __future__ import annotations
import importlib
import os
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from azure.ai.agents import AgentsClient
from azure.ai.projects import AIProjectClient
from azure.ai.projects.models import (
    AISearchIndexResource,
    AzureAISearchQueryType,
    AzureAISearchTool,
    AzureAISearchToolResource,
    ConnectionType,
    PromptAgentDefinition,
)
from azure.core.exceptions import ResourceNotFoundError
from azure.identity import DefaultAzureCredential
REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INDEX_NAME = "contoso-policies"
DEFAULT_AGENT_NAME = "PolicyAdvisor"
POLICY_ADVISOR_INSTRUCTIONS = """
You are PolicyAdvisor, the Contoso Logistics supply chain policy advisor.

Use the Azure AI Search knowledge source for every policy answer. You must call the Azure AI Search tool before responding; if the tool is unavailable, say that policy grounding is unavailable rather than answering from memory.

Rules:
- Start with the direct answer in plain language.
- Cite the policy document name in every answer (e.g., "Source: cold_chain_sop.md").
- If a threshold, temperature, approval limit, or response time is relevant, quote the exact value.
- If the policy does not contain the answer, say what is missing and suggest which policy owner should confirm.
- Keep responses concise enough for a supply chain operations leader during a live incident.
""".strip()
class ConnectionSetupRequired(RuntimeError):
    """Raised when the project needs a portal-created AAD Search connection."""
def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value
def enum_value(value: Any) -> str:
    return str(getattr(value, "value", value) or "")
def normalize_endpoint(value: str | None) -> str:
    return (value or "").strip().rstrip("/").lower()
def connection_type(conn: Any) -> str:
    return enum_value(getattr(conn, "type", getattr(conn, "connection_type", "")))
def credential_type(conn: Any) -> str:
    credentials = getattr(conn, "credentials", None)
    from_credentials = enum_value(getattr(credentials, "type", ""))
    metadata = getattr(conn, "metadata", None) or {}
    from_metadata = str(metadata.get("authType") or metadata.get("AuthType") or "")
    return (from_credentials or from_metadata).strip()
def is_search_connection(conn: Any) -> bool:
    value = connection_type(conn).lower()
    metadata = getattr(conn, "metadata", None) or {}
    metadata_type = str(metadata.get("type") or metadata.get("Category") or "").lower()
    return any(token in value for token in ("cognitivesearch", "azure_ai_search", "azureaisearch")) or any(
        token in metadata_type for token in ("cognitivesearch", "azure_ai_search", "azureaisearch")
    )
def is_aad_connection(conn: Any) -> bool:
    value = credential_type(conn).replace(" ", "").replace("-", "").lower()
    if not value:
        print(f"Connection '{getattr(conn, 'name', '<unknown>')}' does not expose auth type; assuming AAD.")
        return True
    return value in {"aad", "entraid", "entraidentity"}
def connection_matches_endpoint(conn: Any, search_endpoint: str) -> bool:
    return normalize_endpoint(getattr(conn, "target", "")) == normalize_endpoint(search_endpoint)
def detailed_connection(project_client: AIProjectClient, conn: Any) -> Any:
    name = getattr(conn, "name", None)
    if not name:
        return conn
    try:
        return project_client.connections.get(name, include_credentials=True)
    except Exception:
        return conn
def list_search_connections(project_client: AIProjectClient) -> list[Any]:
    try:
        candidates = list(project_client.connections.list(connection_type=ConnectionType.AZURE_AI_SEARCH))
    except Exception:
        candidates = list(project_client.connections.list())
    detailed = [detailed_connection(project_client, conn) for conn in candidates]
    return [conn for conn in detailed if is_search_connection(conn)]
def default_connection_name(search_endpoint: str) -> str:
    host = urlparse(search_endpoint).hostname or "policy-search"
    stem = host.split(".", 1)[0]
    safe = re.sub(r"[^a-zA-Z0-9-]", "-", stem).strip("-") or "policy-search"
    return f"{safe}-aad"
def build_aad_search_connection(name: str, search_endpoint: str) -> Any:
    models = importlib.import_module("azure.ai.projects.models")
    credentials_cls = getattr(models, "EntraIDCredentials", None)
    credentials = credentials_cls() if credentials_cls else None
    search_connection_cls = getattr(models, "AzureAISearchConnection", None)
    if search_connection_cls is not None:
        # SDKs that expose AzureAISearchConnection can create an AAD project connection directly.
        try:
            return search_connection_cls(name=name, target=search_endpoint, credentials=credentials)
        except TypeError:
            return search_connection_cls(name=name, endpoint=search_endpoint, credentials=credentials)
    connection_cls = getattr(models, "Connection", None)
    if connection_cls is None:
        raise ConnectionSetupRequired("azure.ai.projects does not expose a connection resource model.")
    return connection_cls(
        name=name,
        type=ConnectionType.AZURE_AI_SEARCH,
        target=search_endpoint.rstrip("/") + "/",
        credentials=credentials,
        metadata={"type": "azure_ai_search", "authType": "AAD"},
    )
def call_create_or_update(operations: Any, name: str, body: Any) -> Any:
    create_or_update = getattr(operations, "create_or_update", None)
    if create_or_update is None:
        raise ConnectionSetupRequired("ConnectionsOperations.create_or_update is unavailable in this SDK version.")
    call_patterns = (
        lambda: create_or_update(body),
        lambda: create_or_update(name, body),
        lambda: create_or_update(connection_name=name, body=body),
        lambda: create_or_update(name=name, connection=body),
        lambda: create_or_update(connection_name=name, connection=body),
    )
    last_error: Exception | None = None
    for call in call_patterns:
        try:
            return call()
        except TypeError as exc:
            last_error = exc
    raise ConnectionSetupRequired(f"Could not call ConnectionsOperations.create_or_update: {last_error}")
def _arm_create_search_connection(
    project_endpoint: str,
    search_endpoint: str,
    name: str,
) -> str | None:
    """Create an AAD-auth Azure AI Search connection via the ARM control plane.

    The Foundry Python SDK currently doesn't expose ``connections.create_or_update``
    in the GA build, so we fall back to the underlying ARM REST API. This works
    against any AI Foundry project and only needs ``Owner``/``Contributor`` on
    the AI Services account.

    Returns the connection's full ARM resource ID (the format the agent SDK
    expects), or ``None`` if we can't resolve the project's ARM IDs.
    """
    # project_endpoint format:
    #   https://<account>.services.ai.azure.com/api/projects/<project>
    parsed = urlparse(project_endpoint)
    account_host = parsed.hostname or ""
    account_name = account_host.split(".", 1)[0]
    parts = [p for p in parsed.path.split("/") if p]
    project_name = parts[-1] if parts else ""
    if not account_name or not project_name:
        return None

    sub_id = os.environ.get("AZURE_SUBSCRIPTION_ID", "").strip()
    rg_name = os.environ.get("AZURE_RESOURCE_GROUP", "").strip()
    if not sub_id or not rg_name:
        # Resolve via az-cli as a convenience for local runs.
        try:
            import subprocess
            if not sub_id:
                sub_id = subprocess.check_output(
                    ["az", "account", "show", "--query", "id", "-o", "tsv"],
                    text=True,
                ).strip()
            if not rg_name:
                rg_query = (
                    f"[?name=='{account_name}'].resourceGroup | [0]"
                )
                rg_name = subprocess.check_output(
                    [
                        "az", "cognitiveservices", "account", "list",
                        "--subscription", sub_id, "--query", rg_query, "-o", "tsv",
                    ],
                    text=True,
                ).strip()
        except Exception:
            return None
    if not sub_id or not rg_name:
        return None

    # Search service ARM id is needed for the Cognitive Services connection
    # to know which Search service it points at.
    search_host = (urlparse(search_endpoint).hostname or "").split(".", 1)[0]
    try:
        import subprocess
        search_id = subprocess.check_output(
            [
                "az", "search", "service", "show",
                "--name", search_host,
                "--resource-group", rg_name,
                "--subscription", sub_id,
                "--query", "id", "-o", "tsv",
            ],
            text=True,
        ).strip()
    except Exception:
        search_id = ""

    arm_url = (
        f"https://management.azure.com/subscriptions/{sub_id}"
        f"/resourceGroups/{rg_name}"
        f"/providers/Microsoft.CognitiveServices/accounts/{account_name}"
        f"/projects/{project_name}/connections/{name}"
        "?api-version=2025-06-01"
    )
    body = {
        "properties": {
            "category": "CognitiveSearch",
            "target": search_endpoint.rstrip("/") + "/",
            "authType": "AAD",
            "isSharedToAll": True,
            "metadata": (
                {"ApiType": "Azure", "ResourceId": search_id} if search_id else {"ApiType": "Azure"}
            ),
        }
    }
    credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
    token = credential.get_token("https://management.azure.com/.default").token
    import requests
    r = requests.put(
        arm_url,
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json=body,
        timeout=60,
    )
    if r.status_code not in (200, 201):
        print(f"ARM control-plane create failed: {r.status_code} {r.text[:500]}")
        return None
    data = r.json()
    return data.get("id")


def create_search_connection(project_client: AIProjectClient, search_endpoint: str) -> str:
    name = default_connection_name(search_endpoint)
    print(f"No matching AAD Azure AI Search connection found; attempting to create '{name}'.")
    # Docs: https://learn.microsoft.com/azure/ai-foundry/how-to/connections-add
    body = build_aad_search_connection(name, search_endpoint)
    sdk_failure: Exception | None = None
    try:
        created = call_create_or_update(project_client.connections, name, body)
        conn_id = getattr(created, "id", None)
        if conn_id:
            return str(conn_id)
        refreshed = project_client.connections.get(name)
        return str(refreshed.id)
    except Exception as exc:
        sdk_failure = exc

    # SDK call failed — fall back to ARM control plane.
    print(f"SDK create_or_update unavailable ({sdk_failure}); using ARM control plane.")
    project_endpoint = os.environ.get("AZURE_AI_PROJECT_ENDPOINT", "")
    arm_id = _arm_create_search_connection(project_endpoint, search_endpoint, name)
    if arm_id:
        # Re-fetch via the data-plane SDK to confirm and to capture the data-plane id format.
        try:
            refreshed = project_client.connections.get(name)
            return str(refreshed.id)
        except Exception:
            return arm_id
    raise ConnectionSetupRequired(str(sdk_failure))
def resolve_search_connection(project_client: AIProjectClient, search_endpoint: str) -> str:
    matches: list[Any] = []
    rejected: list[str] = []
    for conn in list_search_connections(project_client):
        name = getattr(conn, "name", "<unknown>")
        if not connection_matches_endpoint(conn, search_endpoint):
            rejected.append(f"{name} target={getattr(conn, 'target', '<unknown>')}")
            continue
        if not is_aad_connection(conn):
            rejected.append(f"{name} auth={credential_type(conn) or '<unknown>'}")
            continue
        matches.append(conn)
    if matches:
        chosen = matches[0]
        print(f"Using Azure AI Search connection '{getattr(chosen, 'name', '<unknown>')}'.")
        return str(chosen.id)
    if rejected:
        print("Existing AI Search connections were not usable for this AAD-only setup:")
        for item in rejected:
            print(f"  - {item}")
    return create_search_connection(project_client, search_endpoint)
def find_agent_by_name(client: AgentsClient, agent_name: str) -> Any | None:
    for agent in client.list_agents():
        if getattr(agent, "name", None) == agent_name:
            return agent
    return None


def delete_legacy_assistants_agent(project_endpoint: str, agent_name: str) -> None:
    """Best-effort cleanup of any pre-existing classic Assistants-API agent.

    Older versions of this script created PolicyAdvisor via
    ``AgentsClient.create_agent``, which produces a *legacy Assistants API*
    agent that lives in a different namespace from PromptAgent v1. The
    Foundry portal renders such agents under the older "Classic" surface
    rather than the modern PromptAgent surface. We delete it (if present)
    so re-running the script converges on a single PromptAgent.

    Failures here are swallowed — the function is best-effort cleanup.
    """
    try:
        legacy = AgentsClient(
            endpoint=project_endpoint,
            credential=DefaultAzureCredential(exclude_interactive_browser_credential=True),
        )
        existing = find_agent_by_name(legacy, agent_name)
        if existing is not None:
            print(
                f"Found legacy Assistants-API agent '{agent_name}' "
                f"({existing.id}); deleting so the PromptAgent v1 version "
                "is the only one."
            )
            legacy.delete_agent(existing.id)
    except Exception as exc:
        print(f"  (warning) legacy Assistants-API cleanup skipped: {exc}")


def create_or_update_agent(
    project_client: AIProjectClient,
    model_deployment: str,
    agent_name: str,
    connection_id: str,
    index_name: str,
) -> Any:
    """Create or update the PolicyAdvisor as a **PromptAgent v1**.

    PromptAgents are versioned — every call to ``create_version`` produces a
    new immutable version, and the agent's "current" version is the latest
    one. This is the same shape used by the Foundry portal's "Create agent"
    flow and by ``prompt_agents/deploy_all.py`` for the OpenApiTool-based
    YAML-defined Foundry PromptAgents. It also matches the surface used by
    ``hosted_agents/`` (Foundry hosted containerized agents) so all three
    modern patterns feel consistent in code.

    Docs: https://learn.microsoft.com/azure/ai-foundry/agents/concepts/prompt-agents
    """
    ai_search = AzureAISearchTool(
        azure_ai_search=AzureAISearchToolResource(
            indexes=[
                AISearchIndexResource(
                    project_connection_id=connection_id,
                    index_name=index_name,
                    query_type=AzureAISearchQueryType.VECTOR_SEMANTIC_HYBRID,
                    top_k=5,
                )
            ]
        )
    )

    definition = PromptAgentDefinition(
        model=model_deployment,
        instructions=POLICY_ADVISOR_INSTRUCTIONS,
        tools=[ai_search],
    )

    try:
        existing = project_client.agents.get(agent_name=agent_name)
        kind = getattr(existing, "kind", "prompt")
        print(f"Updating existing PromptAgent '{agent_name}' (kind={kind}) — creating new version.")
    except ResourceNotFoundError:
        print(f"Creating PromptAgent '{agent_name}' (kind=prompt).")

    return project_client.agents.create_version(
        agent_name=agent_name,
        definition=definition,
        description="Supply chain policy advisor grounded in Azure AI Search (PromptAgent v1).",
    )
def upsert_env_var(path: Path, key: str, value: str) -> None:
    lines = path.read_text(encoding="utf-8").splitlines()
    for idx, line in enumerate(lines):
        if line.startswith(f"{key}="):
            lines[idx] = f"{key}={value}"
            break
    else:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(f"{key}={value}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
def maybe_update_env_local(agent: Any, agent_name: str) -> None:
    """Persist the agent name to .env.local. PromptAgent v1 is addressed by
    name, not by ID — the legacy POLICY_ADVISOR_AGENT_ID setting is no
    longer used by the backend, so we only write the name here.
    """
    env_path = REPO_ROOT / ".env.local"
    if not env_path.exists():
        return
    try:
        upsert_env_var(env_path, "POLICY_ADVISOR_AGENT_NAME", agent_name)
        print("Updated .env.local with PolicyAdvisor settings.")
    except Exception as exc:
        print(f"Warning: could not update .env.local: {exc}")
def portal_setup_message(search_endpoint: str) -> str:
    return (
        "Set up an AAD Azure AI Search connection in the Foundry portal first, then rerun this script.\n"
        "Portal path: Foundry project > Management Center > Connected resources > New connection > Azure AI Search.\n"
        f"Use this search endpoint: {search_endpoint}\n"
        "Select Microsoft Entra ID/AAD authentication; do not use an admin key."
    )
def main() -> int:
    project_endpoint = require_env("AZURE_AI_PROJECT_ENDPOINT")
    model_deployment = require_env("AZURE_AI_MODEL_DEPLOYMENT_NAME")
    search_endpoint = require_env("AZURE_SEARCH_ENDPOINT").rstrip("/")
    index_name = os.environ.get("POLICY_SEARCH_INDEX_NAME", DEFAULT_INDEX_NAME).strip() or DEFAULT_INDEX_NAME
    agent_name = os.environ.get("POLICY_ADVISOR_AGENT_NAME", DEFAULT_AGENT_NAME).strip() or DEFAULT_AGENT_NAME
    credential = DefaultAzureCredential()
    project_client = AIProjectClient(endpoint=project_endpoint, credential=credential)
    try:
        connection_id = resolve_search_connection(project_client, search_endpoint)
    except ConnectionSetupRequired as exc:
        print(f"Could not create an AAD Azure AI Search project connection: {exc}")
        print(portal_setup_message(search_endpoint))
        return 2

    # If a previous deploy of this script created a *legacy* Assistants-API
    # PolicyAdvisor (different namespace from PromptAgent v1), delete it so
    # the portal shows a single PromptAgent.
    delete_legacy_assistants_agent(project_endpoint, agent_name)

    version = create_or_update_agent(
        project_client,
        model_deployment=model_deployment,
        agent_name=agent_name,
        connection_id=connection_id,
        index_name=index_name,
    )
    maybe_update_env_local(version, agent_name)
    version_str = getattr(version, "version", None) or getattr(version, "version_number", "?")
    print(f"PolicyAdvisor PromptAgent '{agent_name}' deployed at version {version_str}.")
    return 0
if __name__ == "__main__":
    sys.exit(main())

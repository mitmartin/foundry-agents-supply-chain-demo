"""Build, push, register, and grant RBAC for every Foundry hosted agent.

What this is
------------
End-to-end deploy helper for `hosted_agents/<folder>/`. Idempotent -- safe
to re-run on every `azd up` / `azd deploy`. The companion `postdeploy.ps1`
and `postdeploy.sh` invoke this script after the backend is up.

For each `hosted_agents/<folder>/agent.yaml` it will:

1. Build the container image with `az acr build` (cloud build, no local
   Docker required) and push it to the deploy's ACR.
2. PUT a new agent version into the Foundry project via the
   ``/api/projects/<project>/agents/<name>`` REST endpoint.
3. Resolve the per-agent managed identities from the response and grant
   them the Foundry roles they need (Azure AI User, Cognitive Services
   OpenAI User, Search Index Data Reader, AcrPull).
4. Grant the **project-level** managed identity AcrPull on the registry
   (this is what actually pulls the container image -- a common gotcha).
5. (inventory-concierge-hosted only) Register the agent's MI as a
   Databricks service principal, grant CAN_USE on the configured SQL
   warehouse, and grant USE/SELECT on the catalog + schema.

Required env vars (all populated by ``azd env get-values``):

    AZURE_AI_PROJECT_ENDPOINT       https://<account>.cognitiveservices...
    AZURE_FOUNDRY_ACCOUNT_NAME      <account>
    AZURE_FOUNDRY_PROJECT_NAME      agents
    AZURE_CONTAINER_REGISTRY_NAME   <registry-no-suffix>
    AZURE_RESOURCE_GROUP            <rg>
    AZURE_SUBSCRIPTION_ID           <sub-id>
    AZURE_AI_MODEL_DEPLOYMENT_NAME  gpt-4.1
    AZURE_AI_SEARCH_ENDPOINT        https://<svc>.search.windows.net
    DATABRICKS_HOST                 https://adb-...azuredatabricks.net
    DATABRICKS_WAREHOUSE_ID         <id>
    DATABRICKS_CATALOG              <catalog>
    DATABRICKS_SCHEMA               <schema>

Optional (for the analytics agent -- Fabric is configured manually):

    FABRIC_WORKSPACE_ID
    FABRIC_DATA_AGENT_ID
    FABRIC_DATA_AGENT_AUDIENCE      (default: https://api.fabric.microsoft.com)

Run from the repo root:

    python scripts/deploy_hosted_agents.py            # all agents
    python scripts/deploy_hosted_agents.py inventory  # one by substring
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests
import yaml
from azure.identity import DefaultAzureCredential

REPO = Path(__file__).resolve().parent.parent
HOSTED_DIR = REPO / "hosted_agents"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _log(msg: str, *, prefix: str = "  ") -> None:
    print(f"{prefix}{msg}", flush=True)


def _need(var: str) -> str:
    val = os.environ.get(var)
    if not val:
        raise SystemExit(f"ERROR: required env var {var} is not set")
    return val


def _opt(var: str, default: str = "") -> str:
    return os.environ.get(var, default)


def _services_endpoint(cog_endpoint: str) -> str:
    """`https://X.cognitiveservices.azure.com/...` -> `https://X.services.ai.azure.com/...`.

    The Foundry agent control-plane REST API rejects the cognitiveservices
    host and only accepts the services.ai host -- so we translate.
    """
    host_swap = re.sub(
        r"\.cognitiveservices\.azure\.com",
        ".services.ai.azure.com",
        cog_endpoint,
    )
    return host_swap.rstrip("/")


def _substitute(value: str) -> str:
    """Replace ``${VAR}`` tokens with values from the process env."""
    return re.sub(r"\$\{([A-Z0-9_]+)\}", lambda m: os.environ.get(m.group(1), ""), value)


def _load_azd_env_into_environ() -> None:
    """Populate ``os.environ`` from ``azd env get-values`` so the script Just Works.

    Using ``azd env get-values`` once (instead of per-key ``get-value``) avoids
    the trap where azd writes its "key not found" suggestion to stdout when
    a single key is missing -- that suggestion text can otherwise end up
    embedded as a literal env var value in the agent definition.
    """
    import shutil
    azd = shutil.which("azd") or shutil.which("azd.cmd") or shutil.which("azd.exe")
    if not azd:
        return
    try:
        cp = subprocess.run(
            [azd, "env", "get-values"],
            check=False, text=True, capture_output=True, timeout=30,
        )
    except Exception:
        return
    if cp.returncode != 0:
        return
    for line in (cp.stdout or "").splitlines():
        line = line.strip()
        if not line or "=" not in line or line.startswith("#"):
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ and val:
            os.environ[key] = val
    # Sensible default -- the AI Search index name isn't an azd output but
    # is hard-coded in the bicep / postprovision flow.
    os.environ.setdefault("POLICY_SEARCH_INDEX_NAME", "contoso-policies")


def _load_agent_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        spec = yaml.safe_load(f)

    env_pairs = []
    for entry in spec.get("environment_variables", []) or []:
        # Drop empty values so the agent runtime doesn't see literal "" for
        # things like FABRIC_* when the customer hasn't configured them.
        val = _substitute(str(entry.get("value", "")))
        if val:
            env_pairs.append({"name": entry["name"], "value": val})
    spec["_resolved_env"] = env_pairs
    return spec


def _run(cmd: list[str], *, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess:
    """Thin wrapper around subprocess.run so all CLI calls funnel through one place.

    On Windows, ``az`` is a CMD shim (``az.cmd``) and ``CreateProcess`` won't
    find it without help. The ``shutil.which`` lookup resolves the actual
    file (``az.cmd`` / ``az`` / ``az.bat``) so the call works on both
    Windows and Linux/macOS without ``shell=True``.
    """
    if cmd and cmd[0] == "az":
        import shutil
        resolved = shutil.which("az") or shutil.which("az.cmd") or shutil.which("az.bat")
        if resolved:
            cmd = [resolved, *cmd[1:]]
    if capture:
        return subprocess.run(cmd, check=check, text=True, capture_output=True)
    return subprocess.run(cmd, check=check)


# ---------------------------------------------------------------------------
# Step 1 -- Cloud build
# ---------------------------------------------------------------------------


def _acr_build(folder: Path, image_name: str, registry: str) -> str:
    """`az acr build` -- returns the fully-qualified image tag."""
    tag = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    image = f"{image_name}:{tag}"
    _log(f"[1/4] az acr build -> {registry}.azurecr.io/{image}", prefix="    ")
    _run(
        [
            "az", "acr", "build",
            "--registry", registry,
            "--image", image,
            "--file", "Dockerfile",
            "--no-logs",          # avoid Windows CP1252 codepage crash on streamed logs
            ".",
        ],
        check=True,
    )
    return f"{registry}.azurecr.io/{image}"


# ---------------------------------------------------------------------------
# Step 2 -- Foundry agent_update
# ---------------------------------------------------------------------------


def _foundry_token() -> str:
    cred = DefaultAzureCredential(exclude_interactive_browser_credential=True)
    return cred.get_token("https://ai.azure.com/.default").token


def _agent_update(project_endpoint: str, name: str, definition: dict[str, Any]) -> dict[str, Any]:
    """POST a new agent version, then GET the agent to learn the new
    version + per-agent managed-identity principal IDs.

    The POST response is per-version and doesn't surface the
    instance/blueprint identity in the same shape the GET on the agent
    does, so we always follow up with a GET to get a stable shape.
    """
    base = _services_endpoint(project_endpoint)
    headers = {
        "Authorization": f"Bearer {_foundry_token()}",
        "Content-Type": "application/json",
        "Foundry-Features": "HostedAgents=V1Preview",
    }
    body = {"definition": definition}
    _log(f"[2/4] POST agent definition (creates new version)", prefix="    ")
    r = requests.post(
        f"{base}/agents/{name}/versions?api-version=2025-11-15-preview",
        headers=headers, json=body, timeout=120,
    )
    if r.status_code >= 400:
        raise SystemExit(f"agent_update failed: {r.status_code} {r.text}")

    # Re-fetch the agent so we get versions.latest + per-agent MIs.
    g = requests.get(
        f"{base}/agents/{name}?api-version=2025-11-15-preview",
        headers=headers, timeout=60,
    )
    if g.status_code >= 400:
        # Fall back to the POST response -- partial info is better than nothing.
        return r.json()
    return g.json()


# ---------------------------------------------------------------------------
# Step 3 -- RBAC
# ---------------------------------------------------------------------------


# Foundry built-in role definitions.
ROLE_AZURE_AI_USER = "53ca6127-db72-4b80-b1b0-d745d6d5456d"           # Azure AI User
ROLE_OPENAI_USER = "5e0bd9bd-7b93-4f28-af87-19fc36ad61bd"             # Cognitive Services OpenAI User
ROLE_SEARCH_INDEX_DATA_READER = "1407120a-92aa-4202-b7e9-c0e197c71c8f"
ROLE_ACR_PULL = "7f951dda-4ed3-4680-a7ca-43fe172d538d"


def _rg_scope(sub: str, rg: str) -> str:
    return f"/subscriptions/{sub}/resourceGroups/{rg}"


def _foundry_account_scope(sub: str, rg: str, account: str) -> str:
    return f"{_rg_scope(sub, rg)}/providers/Microsoft.CognitiveServices/accounts/{account}"


def _search_scope(sub: str, rg: str, search_name: str) -> str:
    return f"{_rg_scope(sub, rg)}/providers/Microsoft.Search/searchServices/{search_name}"


def _acr_scope(sub: str, rg: str, acr: str) -> str:
    return f"{_rg_scope(sub, rg)}/providers/Microsoft.ContainerRegistry/registries/{acr}"


def _assign_role(
    principal_id: str,
    role_id: str,
    scope: str,
) -> None:
    """Idempotent role assignment via az CLI. Swallows 'already exists'."""
    cp = _run(
        [
            "az", "role", "assignment", "create",
            "--assignee-object-id", principal_id,
            "--assignee-principal-type", "ServicePrincipal",
            "--role", role_id,
            "--scope", scope,
        ],
        check=False,
        capture=True,
    )
    out = (cp.stdout or "") + (cp.stderr or "")
    if cp.returncode == 0:
        _log(f"      + granted role {role_id[:8]}... on {scope.rsplit('/', 2)[-1]}", prefix="")
    elif "RoleAssignmentExists" in out or "already exists" in out:
        _log(f"      = role {role_id[:8]}... already present on {scope.rsplit('/', 2)[-1]}", prefix="")
    else:
        _log(f"      ! role {role_id[:8]}... on {scope.rsplit('/', 2)[-1]}: {out.strip()[:200]}", prefix="")


def _grant_agent_rbac(
    principal_ids: list[str],
    *,
    sub: str,
    rg: str,
    foundry_account: str,
    search_name: str | None,
    acr_name: str,
) -> None:
    foundry_scope = _foundry_account_scope(sub, rg, foundry_account)
    acr_scope = _acr_scope(sub, rg, acr_name)
    for pid in principal_ids:
        _assign_role(pid, ROLE_AZURE_AI_USER, foundry_scope)
        _assign_role(pid, ROLE_OPENAI_USER, foundry_scope)
        _assign_role(pid, ROLE_ACR_PULL, acr_scope)
        if search_name:
            _assign_role(pid, ROLE_SEARCH_INDEX_DATA_READER, _search_scope(sub, rg, search_name))


def _resolve_project_mi(
    sub: str, rg: str, account: str, project: str
) -> str | None:
    """The Foundry **project** has its own SystemAssigned MI separate from
    the account MI. THIS is the identity that pulls hosted-agent images."""
    cp = _run(
        [
            "az", "rest", "--method", "get",
            "--url",
            f"https://management.azure.com/subscriptions/{sub}/resourceGroups/{rg}"
            f"/providers/Microsoft.CognitiveServices/accounts/{account}"
            f"/projects/{project}?api-version=2025-04-01-preview",
        ],
        capture=True,
        check=False,
    )
    if cp.returncode != 0:
        _log(f"      ! could not resolve project MI: {cp.stderr.strip()[:200]}", prefix="")
        return None
    try:
        return json.loads(cp.stdout)["identity"]["principalId"]
    except (KeyError, json.JSONDecodeError):
        return None


# ---------------------------------------------------------------------------
# Step 4 -- Databricks (inventory only)
# ---------------------------------------------------------------------------


def _dbx_token() -> str:
    """Token for the Azure Databricks resource."""
    cred = DefaultAzureCredential(exclude_interactive_browser_credential=True)
    return cred.get_token("2ff814a6-3304-4ab8-85cb-cd0e6f879c1d/.default").token


def _dbx_register_sp(host: str, principal_id: str, display: str) -> None:
    """SCIM call -- registers an Entra MI as a Databricks service principal.

    Idempotent: returns 409 if already present, which we treat as success.
    """
    url = f"{host.rstrip('/')}/api/2.0/preview/scim/v2/ServicePrincipals"
    body = {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServicePrincipal"],
        "applicationId": principal_id,
        "displayName": display,
        "active": True,
    }
    r = requests.post(
        url,
        headers={
            "Authorization": f"Bearer {_dbx_token()}",
            "Content-Type": "application/scim+json",
        },
        json=body,
        timeout=30,
    )
    if r.status_code in (200, 201):
        _log(f"      + registered {display} as Databricks SP", prefix="")
    elif r.status_code == 409:
        _log(f"      = {display} already a Databricks SP", prefix="")
    else:
        _log(f"      ! SCIM {r.status_code}: {r.text[:200]}", prefix="")


def _dbx_grant_warehouse(host: str, warehouse_id: str, principal_id: str) -> None:
    """PATCH ACL -- grant CAN_USE on the SQL warehouse."""
    url = f"{host.rstrip('/')}/api/2.0/permissions/sql/warehouses/{warehouse_id}"
    body = {
        "access_control_list": [
            {"service_principal_name": principal_id, "permission_level": "CAN_USE"}
        ]
    }
    r = requests.patch(
        url,
        headers={
            "Authorization": f"Bearer {_dbx_token()}",
            "Content-Type": "application/json",
        },
        json=body,
        timeout=30,
    )
    if r.status_code in (200, 201):
        _log(f"      + warehouse CAN_USE granted", prefix="")
    else:
        _log(f"      ! warehouse PATCH {r.status_code}: {r.text[:200]}", prefix="")


def _dbx_exec(host: str, warehouse_id: str, sql: str) -> None:
    """One-statement SQL via the Databricks Statements REST API."""
    url = f"{host.rstrip('/')}/api/2.0/sql/statements"
    body = {"statement": sql, "warehouse_id": warehouse_id, "wait_timeout": "30s"}
    r = requests.post(
        url,
        headers={
            "Authorization": f"Bearer {_dbx_token()}",
            "Content-Type": "application/json",
        },
        json=body,
        timeout=60,
    )
    if r.status_code >= 400:
        _log(f"      ! exec failed ({r.status_code}): {r.text[:200]}", prefix="")
        return
    state = r.json().get("status", {}).get("state")
    _log(f"      + {sql[:60]}...  ({state})", prefix="")


def _grant_databricks_access(principal_id: str, agent_name: str) -> None:
    host = _opt("DATABRICKS_HOST")
    warehouse = _opt("DATABRICKS_WAREHOUSE_ID")
    catalog = _opt("DATABRICKS_CATALOG")
    schema = _opt("DATABRICKS_SCHEMA", "operational")
    if not (host and warehouse and catalog):
        _log(f"      ! skipping Databricks RBAC -- DATABRICKS_HOST/WAREHOUSE/CATALOG not set", prefix="")
        return

    _dbx_register_sp(host, principal_id, f"{agent_name} MI")
    _dbx_grant_warehouse(host, warehouse, principal_id)

    # GRANT statements have to be one-at-a-time -- multi-statement isn't supported.
    grants = [
        f"GRANT USE CATALOG ON CATALOG `{catalog}` TO `{principal_id}`",
        f"GRANT USE SCHEMA  ON SCHEMA  `{catalog}`.`{schema}` TO `{principal_id}`",
        f"GRANT SELECT      ON SCHEMA  `{catalog}`.`{schema}` TO `{principal_id}`",
    ]
    for g in grants:
        _dbx_exec(host, warehouse, g)


# ---------------------------------------------------------------------------
# Fabric workspace grants
#
# AnalyticsAdvisor calls the Fabric Data Agent REST API. The per-agent MI
# needs Member access on the Fabric workspace that hosts the Data Agent;
# without it the runtime gets `403 Forbidden` from
# `/v1/workspaces/{ws}/aiSkills/.../threads`. Idempotent (Fabric returns
# 409 on re-add, which we treat as success).
# ---------------------------------------------------------------------------


def _grant_fabric_workspace_access(principal_id: str, agent_name: str) -> None:
    workspace_id = _opt("FABRIC_WORKSPACE_ID")
    if not workspace_id:
        _log(f"      ! skipping Fabric grant -- FABRIC_WORKSPACE_ID not set", prefix="")
        return

    cred = DefaultAzureCredential(exclude_interactive_browser_credential=True)
    token = cred.get_token("https://api.fabric.microsoft.com/.default").token
    h = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    body = {
        "principal": {"id": principal_id, "type": "ServicePrincipal"},
        "role": "Member",
    }
    r = requests.post(
        f"https://api.fabric.microsoft.com/v1/workspaces/{workspace_id}/roleAssignments",
        headers=h, json=body, timeout=30,
    )
    if r.status_code in (200, 201):
        _log(f"      + Fabric workspace Member granted to {agent_name} MI", prefix="")
    elif r.status_code == 409 or "already exists" in r.text.lower():
        _log(f"      = {agent_name} MI already a Fabric workspace Member", prefix="")
    else:
        _log(f"      ! Fabric grant failed ({r.status_code}): {r.text[:200]}", prefix="")


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def _build_definition(spec: dict[str, Any], image: str) -> dict[str, Any]:
    """Turn the agent.yaml spec + freshly-pushed image into the JSON Foundry expects."""
    res = spec.get("resources") or {}
    env_vars = {e["name"]: e["value"] for e in spec.get("_resolved_env", [])}
    proto = spec.get("protocols") or [{"protocol": "responses", "version": "1.0.0"}]
    return {
        "kind": "hosted",
        "container_protocol_versions": [
            {"protocol": p["protocol"], "version": p["version"]} for p in proto
        ],
        "cpu": str(res.get("cpu", "0.5")),
        "memory": str(res.get("memory", "1Gi")),
        "image": image,
        "environment_variables": env_vars,
    }


def _principal_ids_from_response(resp: dict[str, Any]) -> list[str]:
    """Collect all per-agent MI principal IDs from a PUT response."""
    versions = resp.get("versions") or {}
    latest = versions.get("latest") or {}
    out: list[str] = []
    for key in ("instance_identity", "blueprint"):
        ident = latest.get(key) or {}
        pid = ident.get("principal_id")
        if pid and pid not in out:
            out.append(pid)
    return out


def deploy_one(folder: Path, *, ctx: dict[str, str]) -> None:
    spec_path = folder / "agent.yaml"
    if not spec_path.exists():
        return
    spec = _load_agent_yaml(spec_path)
    name = spec.get("name") or folder.name
    print()
    print(f"--- {name} (folder: {folder.name}) ---")

    cwd = Path.cwd()
    try:
        os.chdir(folder)
        image = _acr_build(folder, name, ctx["acr"])
    finally:
        os.chdir(cwd)

    definition = _build_definition(spec, image)
    resp = _agent_update(ctx["project_endpoint"], name, definition)
    version = (resp.get("versions") or {}).get("latest", {}).get("version", "?")
    image_pinned = (resp.get("versions") or {}).get("latest", {}).get("definition", {}).get("image", image)
    _log(f"      -> version={version} image={image_pinned}", prefix="")

    pids = _principal_ids_from_response(resp)
    _log(f"[3/4] grant Foundry/Search/ACR roles ({len(pids)} agent MIs)", prefix="    ")
    _grant_agent_rbac(
        pids,
        sub=ctx["sub"],
        rg=ctx["rg"],
        foundry_account=ctx["foundry_account"],
        search_name=ctx.get("search_name") or None,
        acr_name=ctx["acr"],
    )

    if name == "inventory-concierge-hosted":
        _log(f"[4/4] Databricks SP + warehouse + catalog grants", prefix="    ")
        # Inventory tool calls Databricks -- only the *instance* MI shows up
        # in tool requests, but grant the blueprint too to be safe.
        for pid in pids:
            _grant_databricks_access(pid, name)
    elif name == "analytics-advisor-hosted":
        _log(f"[4/4] Fabric workspace Member grants", prefix="    ")
        # Analytics tool calls the Fabric Data Agent REST API.
        # Both the instance MI and the blueprint MI need workspace
        # access (Fabric returns 403 from /aiSkills/.../threads otherwise).
        for pid in pids:
            _grant_fabric_workspace_access(pid, name)
    else:
        _log(f"[4/4] (no extra data-plane grants for this agent)", prefix="    ")


def main(argv: list[str]) -> int:
    # Pull every azd output value into os.environ so ${VAR} substitution in
    # agent.yaml just works. Only sets keys that aren't already set so the
    # caller can override anything via the shell environment.
    _load_azd_env_into_environ()

    project_endpoint = _need("AZURE_AI_PROJECT_ENDPOINT")
    ctx = {
        "project_endpoint": project_endpoint,
        "sub": _need("AZURE_SUBSCRIPTION_ID"),
        "rg": _need("AZURE_RESOURCE_GROUP"),
        "foundry_account": _need("AZURE_FOUNDRY_ACCOUNT_NAME"),
        "foundry_project": _opt("AZURE_FOUNDRY_PROJECT_NAME", "agents"),
        "acr": _need("AZURE_CONTAINER_REGISTRY_NAME"),
        "search_name": _opt("AZURE_SEARCH_SERVICE_NAME"),
    }

    print("=" * 64)
    print(" Hosted agent deploy")
    print("=" * 64)
    print(f"  project          = {ctx['project_endpoint']}")
    print(f"  registry         = {ctx['acr']}.azurecr.io")
    print(f"  resource group   = {ctx['rg']}")

    # Project MI gets AcrPull + Foundry roles up front so it can pull every
    # hosted-agent image. Without this every agent_update returns ImageError.
    pmi = _resolve_project_mi(
        ctx["sub"], ctx["rg"], ctx["foundry_account"], ctx["foundry_project"]
    )
    if pmi:
        print(f"  project MI       = {pmi}")
        print()
        print("Granting project MI registry/Foundry roles (one-time per deploy):")
        _assign_role(pmi, ROLE_ACR_PULL, _acr_scope(ctx["sub"], ctx["rg"], ctx["acr"]))
        _assign_role(
            pmi,
            ROLE_AZURE_AI_USER,
            _foundry_account_scope(ctx["sub"], ctx["rg"], ctx["foundry_account"]),
        )
        _assign_role(
            pmi,
            ROLE_OPENAI_USER,
            _foundry_account_scope(ctx["sub"], ctx["rg"], ctx["foundry_account"]),
        )
        if ctx["search_name"]:
            _assign_role(
                pmi,
                ROLE_SEARCH_INDEX_DATA_READER,
                _search_scope(ctx["sub"], ctx["rg"], ctx["search_name"]),
            )
    else:
        print("  project MI       = (could not resolve -- RBAC may need manual run)")

    # Discover hosted-agent folders.
    folders = [p for p in sorted(HOSTED_DIR.iterdir()) if (p / "agent.yaml").exists()]
    if argv:
        # Allow positional substring filters: `python deploy_hosted_agents.py inventory`.
        wanted = [a.lower() for a in argv]
        folders = [f for f in folders if any(w in f.name.lower() for w in wanted)]
    if not folders:
        print("No hosted-agent folders found -- nothing to do.")
        return 0

    print()
    print(f"Found {len(folders)} hosted agent(s):")
    for f in folders:
        print(f"  - {f.name}")

    for folder in folders:
        deploy_one(folder, ctx=ctx)

    print()
    print("Hosted agent deploy complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))




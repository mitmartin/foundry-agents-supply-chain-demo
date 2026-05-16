"""Bootstrap a Databricks workspace for the Foundry Agents Supply Chain demo.

What this does
--------------
After ``azd up`` provisions a fresh Azure Databricks workspace, this script:

1. Adds the deployer (current ``az`` user) as a workspace **admin** via SCIM.
2. Adds the backend Container App's managed-identity service principal as a
   workspace **user** via SCIM and grants it ``CAN_USE`` on the new warehouse.
3. Creates a small **Serverless SQL warehouse** named ``contoso-demo``.
4. Prints the warehouse ID so the postprovision hook can stash it in the
   azd environment as ``DATABRICKS_WAREHOUSE_ID``.

Idempotent — re-running on an existing workspace will reuse the warehouse and
SCIM users instead of creating duplicates.

Required environment
--------------------
* ``DATABRICKS_HOST`` — workspace URL (e.g. ``https://adb-...azuredatabricks.net``)
* ``BACKEND_PRINCIPAL_ID`` — backend Container App MI principal (Object) ID

Auth
----
Uses ``DefaultAzureCredential`` to request a token for the Azure Databricks
resource. The current user must have **Owner** or **Contributor +
User Access Administrator** on the workspace's resource group (the deployer
already does after ``azd up``).
"""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Any

import requests
from azure.identity import DefaultAzureCredential

# Azure Databricks public application ID — fixed in every tenant.
AZURE_DATABRICKS_RESOURCE_ID = "2ff814a6-3304-4ab8-85cb-cd0e6f879c1d"

WAREHOUSE_NAME = os.environ.get("DATABRICKS_WAREHOUSE_NAME", "contoso-demo")
WAREHOUSE_SIZE = os.environ.get("DATABRICKS_WAREHOUSE_SIZE", "2X-Small")


def _required_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        print(f"ERROR: env var {name} is not set", file=sys.stderr)
        sys.exit(1)
    return value


def _databricks_token() -> str:
    """Mint an Entra ID access token for the Azure Databricks resource."""
    credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
    token = credential.get_token(f"{AZURE_DATABRICKS_RESOURCE_ID}/.default")
    return token.token


def _graph_token() -> str:
    """Mint a Microsoft Graph access token for service-principal lookups."""
    credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
    token = credential.get_token("https://graph.microsoft.com/.default")
    return token.token


def _resolve_application_id(object_id: str) -> str:
    """Look up the appId (clientId) for an Entra service principal."""
    token = _graph_token()
    resp = requests.get(
        f"https://graph.microsoft.com/v1.0/servicePrincipals/{object_id}?$select=appId,displayName",
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
    )
    if resp.status_code >= 400:
        raise RuntimeError(
            f"Graph lookup for {object_id} failed: HTTP {resp.status_code} {resp.text}"
        )
    data = resp.json()
    return str(data["appId"])


def _api(host: str, token: str, method: str, path: str, body: dict | None = None) -> dict:
    url = f"{host.rstrip('/')}{path}"
    resp = requests.request(
        method,
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/scim+json"
            if "/scim/" in path
            else "application/json",
        },
        json=body,
        timeout=60,
    )
    if resp.status_code >= 400:
        raise RuntimeError(
            f"Databricks API {method} {path} failed: HTTP {resp.status_code} {resp.text}"
        )
    return resp.json() if resp.content else {}


# --------------------------------------------------------------------------
# SCIM — add deployer + backend MI to the workspace
# --------------------------------------------------------------------------


def _ensure_scim_user(host: str, token: str, user_name: str, *, admin: bool) -> None:
    """Add a user (UPN) to the workspace if missing."""
    print(f"  -> ensuring user {user_name} is a workspace member")
    body = {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:User"],
        "userName": user_name,
        "displayName": user_name,
        "active": True,
    }
    if admin:
        body["roles"] = [{"value": "workspace-admin"}]
    try:
        _api(host, token, "POST", "/api/2.0/preview/scim/v2/Users", body)
    except RuntimeError as exc:
        if "409" in str(exc):
            print(f"     (already a member)")
            return
        raise


def _ensure_scim_service_principal(
    host: str, token: str, application_id: str, display_name: str
) -> str:
    """Add an Entra service principal to the workspace; return its SCIM id."""
    print(f"  -> ensuring service principal {display_name} ({application_id}) is a member")
    body = {
        "schemas": ["urn:ietf:params:scim:schemas:core:2.0:ServicePrincipal"],
        "applicationId": application_id,
        "displayName": display_name,
        "active": True,
    }
    try:
        result = _api(
            host, token, "POST", "/api/2.0/preview/scim/v2/ServicePrincipals", body
        )
        return str(result.get("id"))
    except RuntimeError as exc:
        if "409" not in str(exc):
            raise
    # already exists — look it up
    listing = _api(
        host,
        token,
        "GET",
        f"/api/2.0/preview/scim/v2/ServicePrincipals?filter=applicationId+eq+%22{application_id}%22",
    )
    for sp in listing.get("Resources", []):
        if sp.get("applicationId") == application_id:
            return str(sp.get("id"))
    raise RuntimeError(f"service principal {application_id} not found after 409")


# --------------------------------------------------------------------------
# Warehouse
# --------------------------------------------------------------------------


def _find_warehouse(host: str, token: str, name: str) -> dict | None:
    listing = _api(host, token, "GET", "/api/2.0/sql/warehouses")
    for wh in listing.get("warehouses", []):
        if wh.get("name") == name:
            return wh
    return None


def _wait_for_warehouse_running(host: str, token: str, warehouse_id: str) -> None:
    print(f"  -> waiting for warehouse {warehouse_id} to start...")
    deadline = time.time() + 600  # serverless usually starts in ~30-60s
    while time.time() < deadline:
        wh = _api(host, token, "GET", f"/api/2.0/sql/warehouses/{warehouse_id}")
        state = wh.get("state")
        if state == "RUNNING":
            print(f"     warehouse RUNNING")
            return
        if state in {"DELETING", "DELETED"}:
            raise RuntimeError(f"warehouse entered terminal state: {state}")
        time.sleep(10)
    raise RuntimeError(f"warehouse {warehouse_id} did not reach RUNNING within 10 min")


def _create_or_get_warehouse(host: str, token: str) -> str:
    existing = _find_warehouse(host, token, WAREHOUSE_NAME)
    if existing:
        wh_id = str(existing["id"])
        print(f"  -> reusing existing warehouse '{WAREHOUSE_NAME}' (id={wh_id})")
        if existing.get("state") in {"STOPPED", "STOPPING"}:
            _api(host, token, "POST", f"/api/2.0/sql/warehouses/{wh_id}/start")
            _wait_for_warehouse_running(host, token, wh_id)
        return wh_id

    print(f"  -> creating Serverless SQL warehouse '{WAREHOUSE_NAME}' (size={WAREHOUSE_SIZE})")
    body = {
        "name": WAREHOUSE_NAME,
        "cluster_size": WAREHOUSE_SIZE,
        "min_num_clusters": 1,
        "max_num_clusters": 1,
        "auto_stop_mins": 10,
        "warehouse_type": "PRO",
        "enable_serverless_compute": True,
        "tags": {"custom_tags": [{"key": "azd-env", "value": "contoso-demo"}]},
    }
    result = _api(host, token, "POST", "/api/2.0/sql/warehouses", body)
    wh_id = str(result["id"])
    _wait_for_warehouse_running(host, token, wh_id)
    return wh_id


def _grant_can_use(host: str, token: str, warehouse_id: str, sp_application_id: str) -> None:
    """Grant the backend service principal CAN_USE on the warehouse."""
    print(f"  -> granting CAN_USE on warehouse to {sp_application_id}")
    body = {
        "access_control_list": [
            {
                "service_principal_name": sp_application_id,
                "permission_level": "CAN_USE",
            }
        ]
    }
    _api(host, token, "PATCH", f"/api/2.0/permissions/warehouses/{warehouse_id}", body)


# --------------------------------------------------------------------------
# Unity Catalog
# --------------------------------------------------------------------------


def _ensure_uc_catalog(host: str, token: str, catalog_name: str) -> str:
    """Ensure a usable Unity Catalog catalog exists; return its name.

    Strategy:
    1. If ``catalog_name`` already exists, use it as-is.
    2. Otherwise try to ``CREATE`` it. New "Default Storage" workspaces
       reject this without an explicit storage root, so on failure we fall
       back to the workspace's auto-provisioned MANAGED_CATALOG (always
       present on UC-enabled workspaces).
    """
    print(f"  -> ensuring catalog '{catalog_name}' exists")
    try:
        _api(host, token, "GET", f"/api/2.1/unity-catalog/catalogs/{catalog_name}")
        print("     (already exists)")
        return catalog_name
    except RuntimeError as exc:
        if "404" not in str(exc):
            raise

    try:
        _api(
            host, token, "POST", "/api/2.1/unity-catalog/catalogs",
            {
                "name": catalog_name,
                "comment": "Foundry Agents Supply Chain demo catalog (managed by azd).",
            },
        )
        print("     created.")
        return catalog_name
    except RuntimeError as exc:
        msg = str(exc)
        if "Metastore storage root URL does not exist" not in msg:
            raise
        print("     workspace uses Default Storage with no metastore root.")
        print("     falling back to the workspace's auto-provisioned MANAGED_CATALOG.")

    listing = _api(host, token, "GET", "/api/2.1/unity-catalog/catalogs")
    for cat in listing.get("catalogs", []):
        if cat.get("catalog_type") == "MANAGED_CATALOG" and cat.get("storage_root"):
            chosen = str(cat["name"])
            print(f"     using existing MANAGED_CATALOG '{chosen}'.")
            return chosen
    raise RuntimeError(
        "No usable MANAGED_CATALOG found and the metastore has no default storage."
    )


def _ensure_uc_schemas(
    host: str, token: str, catalog_name: str, schemas: list[str]
) -> None:
    """Create schemas in the catalog using the UC REST API (no SQL needed)."""
    for schema in schemas:
        full = f"{catalog_name}.{schema}"
        print(f"  -> ensuring schema '{full}' exists")
        try:
            _api(
                host, token, "GET",
                f"/api/2.1/unity-catalog/schemas/{full}",
            )
            print("     (already exists)")
            continue
        except RuntimeError as exc:
            if "404" not in str(exc):
                raise
        _api(
            host, token, "POST", "/api/2.1/unity-catalog/schemas",
            {"name": schema, "catalog_name": catalog_name},
        )
        print("     created.")


def _grant_uc_perms(
    host: str,
    token: str,
    catalog_name: str,
    sp_application_id: str,
) -> None:
    """Grant the backend SP read access to the catalog (and everything in it)."""
    print(f"  -> granting USE/SELECT on {catalog_name} to {sp_application_id}")
    body = {
        "changes": [
            {
                "principal": sp_application_id,
                "add": ["USE_CATALOG", "USE_SCHEMA", "SELECT"],
            }
        ]
    }
    _api(
        host,
        token,
        "PATCH",
        f"/api/2.1/unity-catalog/permissions/catalog/{catalog_name}",
        body,
    )


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------


def main() -> None:
    host = _required_env("DATABRICKS_HOST")
    backend_principal_id = _required_env("BACKEND_PRINCIPAL_ID")
    deployer_upn = os.environ.get("AZURE_PRINCIPAL_NAME") or os.environ.get(
        "DEPLOYER_UPN"
    )

    print(f"Bootstrapping Databricks workspace at {host}")
    print()

    print(f"  -> resolving backend service principal applicationId from object id {backend_principal_id}")
    backend_application_id = _resolve_application_id(backend_principal_id)
    print(f"     applicationId = {backend_application_id}")
    print()

    token = _databricks_token()

    print("[1/3] Workspace membership")
    if deployer_upn:
        _ensure_scim_user(host, token, deployer_upn, admin=True)
    else:
        print("  -> skipping deployer SCIM add (no AZURE_PRINCIPAL_NAME)")
    _ensure_scim_service_principal(
        host, token, backend_application_id, "fasc-backend"
    )

    print()
    print("[2/3] SQL warehouse")
    warehouse_id = _create_or_get_warehouse(host, token)

    print()
    print("[3/3] Permissions")
    _grant_can_use(host, token, warehouse_id, backend_application_id)

    print()
    print("[4/4] Unity Catalog")
    requested_catalog = os.environ.get("DATABRICKS_CATALOG", "contoso_logistics")
    op_schema = os.environ.get("DATABRICKS_SCHEMA", "operational")
    an_schema = os.environ.get("DATABRICKS_ANALYTICS_SCHEMA", "analytics")
    actual_catalog = _ensure_uc_catalog(host, token, requested_catalog)
    _ensure_uc_schemas(host, token, actual_catalog, [op_schema, an_schema])
    _grant_uc_perms(host, token, actual_catalog, backend_application_id)

    print()
    print(f"DATABRICKS_WAREHOUSE_ID={warehouse_id}")
    print(f"DATABRICKS_CATALOG={actual_catalog}")
    # Emit a machine-readable line so the postprovision hook can capture
    # both the warehouse id and the backend SP applicationId (needed by
    # data/load_to_databricks.py to grant Unity Catalog perms).
    print(json.dumps({
        "warehouseId": warehouse_id,
        "backendApplicationId": backend_application_id,
        "catalog": actual_catalog,
    }))


if __name__ == "__main__":
    main()

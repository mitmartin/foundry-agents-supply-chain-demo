#!/usr/bin/env sh
# =====================================================================
# postprovision.sh — POSIX equivalent of postprovision.ps1.
# Runs after `azd provision` on macOS / Linux / WSL.
# =====================================================================

set -e
export PYTHONIOENCODING=utf-8

REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"

echo ""
echo "================================================================"
echo "  Postprovision — Foundry Agents Supply Chain reference         "
echo "================================================================"
echo ""

if [ ! -d "$REPO/.venv" ]; then
    echo "Creating local Python venv (.venv)..."
    python3 -m venv "$REPO/.venv"
fi
PYTHON="$REPO/.venv/bin/python"

echo "Installing requirements into local venv..."
"$PYTHON" -m pip install --upgrade pip --quiet
"$PYTHON" -m pip install -r "$REPO/requirements.txt" --quiet

echo ""
echo "[1/4] Uploading policy docs to Azure AI Search..."
"$PYTHON" "$REPO/knowledge/upload_to_search.py"

echo ""
echo "[2/4] Creating PolicyAdvisor PromptAgent in Foundry..."
"$PYTHON" "$REPO/scripts/create_policy_advisor.py" || \
    echo "  (warning) PolicyAdvisor creation failed — re-run manually."

echo ""
if [ -n "$DATABRICKS_HOST" ] && [ -n "${DATABRICKS_TOKEN:-$DATABRICKS_AAD_TOKEN}" ] && [ -n "$DATABRICKS_WAREHOUSE_ID" ]; then
    echo "[3/4] Seeding Databricks SQL warehouse..."
    "$PYTHON" "$REPO/data/load_to_databricks.py" || \
        echo "  (warning) Databricks seed failed — re-run manually."
else
    echo "[3/4] Skipping Databricks seed (DATABRICKS_HOST / TOKEN / WAREHOUSE_ID not set)"
    echo "      InventoryConcierge will fall back to the local DuckDB file."
fi

echo ""
if [ -n "$FABRIC_WORKSPACE_NAME" ] && [ -n "$FABRIC_LAKEHOUSE_NAME" ]; then
    echo "[4/4] Uploading analytics CSVs to Fabric Lakehouse..."
    "$PYTHON" "$REPO/data/load_to_fabric_lakehouse.py" || \
        echo "  (warning) Fabric Lakehouse upload failed — re-run manually."
    echo ""
    echo "Next: in Fabric, load CSVs to tables, create + publish Data Agent,"
    echo "then 'azd env set FABRIC_WORKSPACE_ID ...' + 'FABRIC_DATA_AGENT_ID ...'"
    echo "and finally 'sh scripts/sync_fabric_env.sh' to patch the backend live."
    echo "See FABRIC_DATA_AGENT_SETUP.md for the full walkthrough."
else
    echo "[4/4] Skipping Fabric Lakehouse upload (FABRIC_WORKSPACE_NAME / FABRIC_LAKEHOUSE_NAME not set)"
    echo "      AnalyticsAdvisor will refuse to answer until you wire it up."
fi

# If FABRIC_WORKSPACE_ID + FABRIC_DATA_AGENT_ID are set in env, push them
# to the deployed backend Container App. This keeps the running app in
# sync with azd env without a full provision cycle.
if [ -n "$FABRIC_WORKSPACE_ID" ] && [ -n "$FABRIC_DATA_AGENT_ID" ] && [ -n "$AZURE_RESOURCE_GROUP" ]; then
    BACKEND_APP_FOR_FABRIC="$(az containerapp list --resource-group "$AZURE_RESOURCE_GROUP" --query "[?contains(name, 'backend')].name | [0]" -o tsv 2>/dev/null || true)"
    if [ -n "$BACKEND_APP_FOR_FABRIC" ]; then
        AUD="${FABRIC_DATA_AGENT_AUDIENCE:-https://api.fabric.microsoft.com/.default}"
        echo ""
        echo "      Patching FABRIC_* env vars onto $BACKEND_APP_FOR_FABRIC"
        az containerapp update \
            --name "$BACKEND_APP_FOR_FABRIC" \
            --resource-group "$AZURE_RESOURCE_GROUP" \
            --set-env-vars \
                "FABRIC_WORKSPACE_ID=$FABRIC_WORKSPACE_ID" \
                "FABRIC_DATA_AGENT_ID=$FABRIC_DATA_AGENT_ID" \
                "FABRIC_DATA_AGENT_AUDIENCE=$AUD" \
            --output none
    fi
fi

echo ""
echo "Postprovision complete."
echo ""

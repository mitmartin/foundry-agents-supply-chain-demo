#!/usr/bin/env sh
# =====================================================================
# sync_fabric_env.sh — push FABRIC_* values onto the deployed backend
# Container App without a full `azd provision`. POSIX equivalent of
# sync_fabric_env.ps1.
#
# After you `azd env set FABRIC_WORKSPACE_ID ...` and
# `azd env set FABRIC_DATA_AGENT_ID ...`, run this script to apply them
# to the live backend Container App in ~30 seconds (vs ~15 minutes for
# a full `azd provision`).
#
# Usage:
#   sh scripts/sync_fabric_env.sh
# =====================================================================

set -e

REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO"

echo ""
echo "Syncing FABRIC_* values from azd env -> backend Container App"
echo ""

# Helper: read from env first, fall back to azd env get-value.
get_env() {
    name="$1"
    value="$(printenv "$name" 2>/dev/null || true)"
    if [ -z "$value" ]; then
        value="$(azd env get-value "$name" 2>/dev/null | sed -e 's/^"//' -e 's/"$//')"
    fi
    echo "$value"
}

WORKSPACE_ID="$(get_env FABRIC_WORKSPACE_ID)"
DATA_AGENT_ID="$(get_env FABRIC_DATA_AGENT_ID)"
AUDIENCE="$(get_env FABRIC_DATA_AGENT_AUDIENCE)"
if [ -z "$AUDIENCE" ]; then AUDIENCE="https://api.fabric.microsoft.com/.default"; fi

if [ -z "$WORKSPACE_ID" ] || [ -z "$DATA_AGENT_ID" ]; then
    echo "ERROR: FABRIC_WORKSPACE_ID and FABRIC_DATA_AGENT_ID must be set in azd env first." >&2
    echo "Run:" >&2
    echo "  azd env set FABRIC_WORKSPACE_ID  <workspace-guid>" >&2
    echo "  azd env set FABRIC_DATA_AGENT_ID <agent-guid>" >&2
    exit 1
fi

RG="$(get_env AZURE_RESOURCE_GROUP)"
if [ -z "$RG" ]; then
    echo "ERROR: AZURE_RESOURCE_GROUP missing from azd env. Run 'azd env refresh' first." >&2
    exit 1
fi

echo "  Resource group:        $RG"
echo "  FABRIC_WORKSPACE_ID:   $WORKSPACE_ID"
echo "  FABRIC_DATA_AGENT_ID:  $DATA_AGENT_ID"
echo "  FABRIC_DATA_AGENT_AUDIENCE: $AUDIENCE"
echo ""

BACKEND_APP="$(az containerapp list --resource-group "$RG" --query "[?contains(name, 'backend')].name | [0]" -o tsv)"
if [ -z "$BACKEND_APP" ]; then
    echo "ERROR: No backend container app found in $RG. Has 'azd up' completed?" >&2
    exit 1
fi

echo "Patching $BACKEND_APP ..."
az containerapp update \
    --name "$BACKEND_APP" \
    --resource-group "$RG" \
    --set-env-vars \
        "FABRIC_WORKSPACE_ID=$WORKSPACE_ID" \
        "FABRIC_DATA_AGENT_ID=$DATA_AGENT_ID" \
        "FABRIC_DATA_AGENT_AUDIENCE=$AUDIENCE" \
    --output none

echo ""
echo "Waiting ~15s for the new revision to come up..."
sleep 15

BACKEND_URL="$(get_env BACKEND_URL)"
if [ -z "$BACKEND_URL" ]; then
    FQDN="$(az containerapp show --name "$BACKEND_APP" --resource-group "$RG" --query 'properties.configuration.ingress.fqdn' -o tsv)"
    if [ -n "$FQDN" ]; then BACKEND_URL="https://$FQDN"; fi
fi

if [ -n "$BACKEND_URL" ]; then
    echo "Verifying $BACKEND_URL/api/analytics/health ..."
    if curl -fsS "$BACKEND_URL/api/analytics/health" 2>/dev/null; then
        echo ""
        echo "Done. AnalyticsAdvisor is live."
    else
        echo "  (could not reach the endpoint yet — give the revision another 30-60s and curl again)"
    fi
else
    echo "Sync complete. Open the AnalyticsPage to verify."
fi
echo ""

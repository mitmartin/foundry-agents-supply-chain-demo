#!/usr/bin/env bash
# =====================================================================
# postdeploy.sh — runs after `azd deploy` (and as part of `azd up`).
# =====================================================================
# Deploys the optional Foundry PromptAgent versions of the in-process
# agents (InventoryConcierge, SupplyOpsRouter). See postdeploy.ps1 for
# the full doc comment — this script is the POSIX equivalent.
#
# Set DEPLOY_PROMPT_AGENTS=false to skip this step.
# =====================================================================

set -euo pipefail
export PYTHONIOENCODING=utf-8

if [[ "${DEPLOY_PROMPT_AGENTS:-}" == "false" ]]; then
    echo "DEPLOY_PROMPT_AGENTS=false — skipping PromptAgent deployment."
    exit 0
fi

repo="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo"

echo ""
echo "================================================================"
echo "  Postdeploy — Deploying Foundry PromptAgents                   "
echo "================================================================"
echo ""

# Resolve the deployed backend URL from azd outputs.
if [[ -z "${BACKEND_URL:-}" ]]; then
    BACKEND_URL="$(azd env get-value BACKEND_URL 2>/dev/null || true)"
fi
if [[ -z "${BACKEND_URL:-}" ]]; then
    be_app="$(az containerapp list --resource-group "$AZURE_RESOURCE_GROUP" --query "[?contains(name, 'backend')].name | [0]" -o tsv 2>/dev/null || true)"
    if [[ -n "$be_app" ]]; then
        be_fqdn="$(az containerapp show --name "$be_app" --resource-group "$AZURE_RESOURCE_GROUP" --query "properties.configuration.ingress.fqdn" -o tsv 2>/dev/null || true)"
        [[ -n "$be_fqdn" ]] && BACKEND_URL="https://$be_fqdn"
    fi
fi
if [[ -z "${BACKEND_URL:-}" ]]; then
    echo "WARNING: BACKEND_URL not set and could not be resolved — skipping PromptAgent deploy."
    echo "  Set BACKEND_URL and re-run: python prompt_agents/deploy_all.py"
    exit 0
fi
export BACKEND_URL

if [[ -z "${AZURE_AI_PROJECT_ENDPOINT:-}" ]]; then
    AZURE_AI_PROJECT_ENDPOINT="$(azd env get-value AZURE_AI_PROJECT_ENDPOINT 2>/dev/null || true)"
    export AZURE_AI_PROJECT_ENDPOINT
fi

echo "  BACKEND_URL               = $BACKEND_URL"
echo "  AZURE_AI_PROJECT_ENDPOINT = ${AZURE_AI_PROJECT_ENDPOINT:-<unset>}"
echo ""

python_bin="$repo/.venv/bin/python"
if [[ ! -x "$python_bin" ]]; then
    echo "Local venv missing — creating one."
    python3 -m venv "$repo/.venv"
    "$python_bin" -m pip install --upgrade pip --quiet
    "$python_bin" -m pip install -r "$repo/requirements.txt" --quiet
fi

# Step 1 — pull the live OpenAPI spec from the deployed backend.
echo "[1/2] Extracting agent-tools OpenAPI spec from $BACKEND_URL ..."
if ! "$python_bin" "$repo/prompt_agents/extract_agent_tools_openapi.py"; then
    echo "WARNING: OpenAPI extraction failed — re-run: python prompt_agents/extract_agent_tools_openapi.py"
    exit 0
fi

# Step 2 — create / update the PromptAgents in Foundry.
echo ""
echo "[2/2] Deploying PromptAgents to Foundry..."
if ! "$python_bin" "$repo/prompt_agents/deploy_all.py"; then
    echo "WARNING: PromptAgent deploy failed — re-run: python prompt_agents/deploy_all.py"
    exit 0
fi

echo ""
echo "Postdeploy complete. Open the Foundry portal Agents pane to see them."
echo ""

# =====================================================================
#  Step 3 — Deploy Foundry **hosted** (containerized) agents.
# =====================================================================
# Containerized Microsoft Agent Framework agents that run inside
# Foundry's hosted-agent runtime. See `scripts/deploy_hosted_agents.py`
# for what each step does and which RBAC roles are granted.
#
# Set DEPLOY_HOSTED_AGENTS=false to skip.
# =====================================================================

if [[ "${DEPLOY_HOSTED_AGENTS:-}" == "false" ]]; then
    echo "DEPLOY_HOSTED_AGENTS=false — skipping hosted-agent deployment."
    exit 0
fi

echo ""
echo "================================================================"
echo "  Postdeploy -- Deploying Foundry hosted (containerized) agents "
echo "================================================================"
echo ""

# The deploy script reads `azd env get-values` itself, so we don't need to
# forward each variable individually here.
export PYTHONIOENCODING=utf-8

if ! "$python_bin" "$repo/scripts/deploy_hosted_agents.py"; then
    echo "WARNING: hosted-agent deploy failed -- re-run: python scripts/deploy_hosted_agents.py"
    exit 0
fi

echo ""
echo "Hosted-agent deploy complete."
echo ""

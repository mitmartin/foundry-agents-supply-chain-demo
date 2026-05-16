# =====================================================================
# postdeploy.ps1 — runs after `azd deploy` (and as part of `azd up`).
# =====================================================================
# This script deploys the optional Foundry PromptAgent versions of the
# in-process agents:
#
#   - InventoryConcierge  (Foundry PromptAgent defined in YAML + OpenApiTool)
#   - SupplyOpsRouter     (Foundry PromptAgent defined in YAML + OpenApiTool)
#
# These mirror the same logic as the in-process agents in
# `backend/agents/`, but live in the Foundry project so they show up in
# the **Foundry portal Agents pane** and are runnable from the Playground
# or as nodes in Foundry workflows.
#
# This must run AFTER `azd deploy` because we need the deployed backend
# URL to embed in the OpenAPI spec the PromptAgents call back into.
# (PolicyAdvisor is created earlier in postprovision because it doesn't
# depend on the backend URL — it uses Foundry's built-in Search tool.)
#
# Set DEPLOY_PROMPT_AGENTS=false to skip this step.
# =====================================================================

$ErrorActionPreference = 'Stop'
$env:PYTHONIOENCODING = 'utf-8'

if ($env:DEPLOY_PROMPT_AGENTS -eq 'false') {
    Write-Host "DEPLOY_PROMPT_AGENTS=false — skipping PromptAgent deployment." -ForegroundColor DarkGray
    exit 0
}

$repo = Resolve-Path "$PSScriptRoot/.."
Set-Location $repo

Write-Host ""
Write-Host "================================================================" -ForegroundColor Cyan
Write-Host "  Postdeploy — Deploying Foundry PromptAgents                   " -ForegroundColor Cyan
Write-Host "================================================================" -ForegroundColor Cyan
Write-Host ""

# Resolve the deployed backend URL from azd outputs.
if (-not $env:BACKEND_URL) {
    $env:BACKEND_URL = (azd env get-value BACKEND_URL 2>$null)
}
if (-not $env:BACKEND_URL) {
    $beApp = az containerapp list --resource-group $env:AZURE_RESOURCE_GROUP --query "[?contains(name, 'backend')].name | [0]" -o tsv 2>$null
    if ($beApp) {
        $beFqdn = az containerapp show --name $beApp --resource-group $env:AZURE_RESOURCE_GROUP --query "properties.configuration.ingress.fqdn" -o tsv 2>$null
        if ($beFqdn) { $env:BACKEND_URL = "https://$beFqdn" }
    }
}
if (-not $env:BACKEND_URL) {
    Write-Warning "BACKEND_URL not set and could not be resolved from Container Apps — skipping PromptAgent deploy."
    Write-Host "  Set BACKEND_URL and re-run: python prompt_agents/deploy_all.py" -ForegroundColor DarkGray
    exit 0
}

if (-not $env:AZURE_AI_PROJECT_ENDPOINT) {
    $env:AZURE_AI_PROJECT_ENDPOINT = (azd env get-value AZURE_AI_PROJECT_ENDPOINT 2>$null)
}

Write-Host "  BACKEND_URL              = $env:BACKEND_URL" -ForegroundColor DarkGray
Write-Host "  AZURE_AI_PROJECT_ENDPOINT = $env:AZURE_AI_PROJECT_ENDPOINT" -ForegroundColor DarkGray
Write-Host ""

$python = if ($IsWindows -or $env:OS -eq 'Windows_NT') {
    "$repo/.venv/Scripts/python.exe"
} else {
    "$repo/.venv/bin/python"
}
if (-not (Test-Path $python)) {
    Write-Host "Local venv missing — creating one." -ForegroundColor Yellow
    python -m venv "$repo/.venv"
    & $python -m pip install --upgrade pip --quiet
    & $python -m pip install -r "$repo/requirements.txt" --quiet
}

# Step 1 — pull the live OpenAPI spec from the deployed backend.
Write-Host "[1/2] Extracting agent-tools OpenAPI spec from $env:BACKEND_URL ..." -ForegroundColor Green
& $python "$repo/prompt_agents/extract_agent_tools_openapi.py"
if ($LASTEXITCODE -ne 0) {
    Write-Warning "OpenAPI extraction failed — re-run: python prompt_agents/extract_agent_tools_openapi.py"
    exit 0  # don't fail the deploy on optional agents
}

# Step 2 — create / update the PromptAgents in Foundry.
Write-Host ""
Write-Host "[2/2] Deploying PromptAgents to Foundry..." -ForegroundColor Green
& $python "$repo/prompt_agents/deploy_all.py"
if ($LASTEXITCODE -ne 0) {
    Write-Warning "PromptAgent deploy failed — re-run: python prompt_agents/deploy_all.py"
    exit 0
}

Write-Host ""
Write-Host "Postdeploy complete. Open the Foundry portal Agents pane to see them:" -ForegroundColor Cyan
$proj = $env:AZURE_AI_PROJECT_ENDPOINT
if ($proj -match '^(https://[^/]+)/api/projects/(.+)$') {
    $acct = ($Matches[1] -replace '^https://','' -replace '\.cognitiveservices.*$','')
    $rg = $env:AZURE_RESOURCE_GROUP
    $sub = $env:AZURE_SUBSCRIPTION_ID
    $projName = $Matches[2]
    Write-Host "  https://ai.azure.com/build/agents?wsid=/subscriptions/$sub/resourceGroups/$rg/providers/Microsoft.CognitiveServices/accounts/$acct/projects/$projName" -ForegroundColor Cyan
}
Write-Host ""

# =====================================================================
#  Step 3 — Deploy Foundry **hosted** (containerized) agents.
# =====================================================================
# These are the in-process Microsoft Agent Framework agents repackaged
# as containers and run by Foundry's hosted-agent runtime. Unlike the
# PromptAgents above (which call back into the FastAPI backend over
# HTTP), hosted agents bring their own tools and run their own Python
# code in Foundry-managed compute.
#
# Set DEPLOY_HOSTED_AGENTS=false to skip.
# =====================================================================

if ($env:DEPLOY_HOSTED_AGENTS -eq 'false') {
    Write-Host "DEPLOY_HOSTED_AGENTS=false — skipping hosted-agent deployment." -ForegroundColor DarkGray
    exit 0
}

Write-Host ""
Write-Host "================================================================" -ForegroundColor Cyan
Write-Host "  Postdeploy -- Deploying Foundry hosted (containerized) agents " -ForegroundColor Cyan
Write-Host "================================================================" -ForegroundColor Cyan
Write-Host ""

# Force UTF-8 — the deploy script logs Unicode (arrows / dashes) and the
# default Windows CP1252 codepage will crash on them otherwise.
$env:PYTHONIOENCODING = 'utf-8'

# The deploy script reads `azd env get-values` itself, so we don't need to
# forward each variable individually here.
& $python "$repo/scripts/deploy_hosted_agents.py"
if ($LASTEXITCODE -ne 0) {
    Write-Warning "Hosted-agent deploy failed -- re-run: python scripts/deploy_hosted_agents.py"
    exit 0
}

Write-Host ""
Write-Host "Hosted-agent deploy complete." -ForegroundColor Cyan
Write-Host ""

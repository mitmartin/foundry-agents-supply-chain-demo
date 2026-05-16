# =====================================================================
# sync_fabric_env.ps1 — push FABRIC_* values onto the deployed backend
# Container App without a full `azd provision`.
# =====================================================================
# After you create the Data Agent in Fabric and run
#   azd env set FABRIC_WORKSPACE_ID  <workspace-guid>
#   azd env set FABRIC_DATA_AGENT_ID <data-agent-guid>
# the values are in azd's env file but the running backend container still
# has the OLD values baked in from when it was last provisioned. `azd
# deploy backend` rebuilds the image but does NOT re-apply env vars from
# bicep; only `azd provision` does (~15 min).
#
# This script is the fast path: it patches FABRIC_WORKSPACE_ID,
# FABRIC_DATA_AGENT_ID, and FABRIC_DATA_AGENT_AUDIENCE onto the live
# backend Container App in ~30 seconds. Run it after every `azd env set
# FABRIC_*` change.
#
# Usage:
#   pwsh scripts/sync_fabric_env.ps1
# =====================================================================

$ErrorActionPreference = 'Stop'

$repo = Resolve-Path "$PSScriptRoot/.."
Set-Location $repo

Write-Host ""
Write-Host "Syncing FABRIC_* values from azd env -> backend Container App" -ForegroundColor Cyan
Write-Host ""

# Read from environment first; fall back to `azd env get-value`.
function Get-AzdEnv($name) {
    $value = [Environment]::GetEnvironmentVariable($name)
    if (-not $value) {
        try { $value = (azd env get-value $name 2>$null).Trim('"') } catch { $value = '' }
    }
    return $value
}

$workspaceId = Get-AzdEnv 'FABRIC_WORKSPACE_ID'
$dataAgentId = Get-AzdEnv 'FABRIC_DATA_AGENT_ID'
$audience    = Get-AzdEnv 'FABRIC_DATA_AGENT_AUDIENCE'
if (-not $audience) { $audience = 'https://api.fabric.microsoft.com/.default' }

if (-not $workspaceId -or -not $dataAgentId) {
    Write-Error "FABRIC_WORKSPACE_ID and FABRIC_DATA_AGENT_ID must be set in azd env first. Run:`n  azd env set FABRIC_WORKSPACE_ID  <workspace-guid>`n  azd env set FABRIC_DATA_AGENT_ID <agent-guid>"
    exit 1
}

$rg = Get-AzdEnv 'AZURE_RESOURCE_GROUP'
if (-not $rg) {
    Write-Error "AZURE_RESOURCE_GROUP missing from azd env. Run `azd env refresh` first."
    exit 1
}

Write-Host "  Resource group:        $rg"
Write-Host "  FABRIC_WORKSPACE_ID:   $workspaceId"
Write-Host "  FABRIC_DATA_AGENT_ID:  $dataAgentId"
Write-Host "  FABRIC_DATA_AGENT_AUDIENCE: $audience"
Write-Host ""

$backendApp = az containerapp list --resource-group $rg --query "[?contains(name, 'backend')].name | [0]" -o tsv
if (-not $backendApp) {
    Write-Error "No backend container app found in $rg. Has `azd up` completed?"
    exit 1
}

Write-Host "Patching $backendApp ..." -ForegroundColor Yellow
az containerapp update `
    --name $backendApp `
    --resource-group $rg `
    --set-env-vars `
        "FABRIC_WORKSPACE_ID=$workspaceId" `
        "FABRIC_DATA_AGENT_ID=$dataAgentId" `
        "FABRIC_DATA_AGENT_AUDIENCE=$audience" `
    --output none

Write-Host ""
Write-Host "Waiting ~15s for the new revision to come up..." -ForegroundColor DarkGray
Start-Sleep -Seconds 15

# Probe the health endpoint
$backendUrl = Get-AzdEnv 'BACKEND_URL'
if (-not $backendUrl) {
    $fqdn = az containerapp show --name $backendApp --resource-group $rg --query "properties.configuration.ingress.fqdn" -o tsv
    if ($fqdn) { $backendUrl = "https://$fqdn" }
}

if ($backendUrl) {
    Write-Host "Verifying $backendUrl/api/analytics/health ..." -ForegroundColor Yellow
    try {
        $resp = Invoke-RestMethod -Uri "$backendUrl/api/analytics/health" -TimeoutSec 30
        if ($resp.configured) {
            Write-Host "  configured: $($resp.configured)" -ForegroundColor Green
            Write-Host "  workspace_id: $($resp.workspace_id)" -ForegroundColor Green
            Write-Host "  data_agent_id: $($resp.data_agent_id)" -ForegroundColor Green
            Write-Host ""
            Write-Host "Done. AnalyticsAdvisor is live." -ForegroundColor Cyan
        } else {
            Write-Warning "Health endpoint returned configured=false. Container may still be rolling — wait 30s and retry."
        }
    } catch {
        Write-Warning "Could not reach $backendUrl/api/analytics/health yet — give the revision another 30-60s."
    }
} else {
    Write-Host "Sync complete. Open the AnalyticsPage to verify." -ForegroundColor Cyan
}
Write-Host ""

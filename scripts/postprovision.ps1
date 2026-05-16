# =====================================================================
# postprovision.ps1 — runs after `azd provision`.
# =====================================================================
# This script:
#   1. Uploads the policy markdown docs to Azure AI Search.
#   2. Creates the PolicyAdvisor PromptAgent in Foundry.
#   3. (Optional) Bootstraps the Databricks workspace — creates a serverless
#      SQL warehouse and grants the backend MI access — then seeds the
#      operational + analytics CSVs into Delta tables. Triggered when the
#      Bicep template provisioned a workspace (DATABRICKS_HOST is set).
#   4. (Optional) Uploads analytics CSVs to a Fabric Lakehouse if
#      FABRIC_WORKSPACE_NAME + FABRIC_LAKEHOUSE_NAME are set.
#
# `azd` populates the env with the outputs from main.bicep before this hook fires.
# =====================================================================

$ErrorActionPreference = 'Stop'
$env:PYTHONIOENCODING = 'utf-8'

$repo = Resolve-Path "$PSScriptRoot/.."
Set-Location $repo

Write-Host ""
Write-Host "================================================================" -ForegroundColor Cyan
Write-Host "  Postprovision — Foundry Agents Supply Chain reference         " -ForegroundColor Cyan
Write-Host "================================================================" -ForegroundColor Cyan
Write-Host ""

# Ensure Python deps are installed locally for the postprovision step.
if (-not (Test-Path "$repo/.venv")) {
    Write-Host "Creating local Python venv (.venv)..." -ForegroundColor Yellow
    python -m venv "$repo/.venv"
}
$python = if ($IsWindows -or $env:OS -eq 'Windows_NT') {
    "$repo/.venv/Scripts/python.exe"
} else {
    "$repo/.venv/bin/python"
}

Write-Host "Installing requirements into local venv..." -ForegroundColor Yellow
& $python -m pip install --upgrade pip --quiet
& $python -m pip install -r "$repo/requirements.txt" --quiet

# ---------------------------------------------------------------------
# 1. Upload policy docs → Azure AI Search
# ---------------------------------------------------------------------

Write-Host ""
Write-Host "[1/4] Uploading policy docs to Azure AI Search..." -ForegroundColor Green
& $python "$repo/knowledge/upload_to_search.py"
if ($LASTEXITCODE -ne 0) {
    Write-Error "Policy doc upload failed (exit $LASTEXITCODE)"
    exit $LASTEXITCODE
}

# ---------------------------------------------------------------------
# 2. Create / update the PolicyAdvisor PromptAgent
# ---------------------------------------------------------------------

Write-Host ""
Write-Host "[2/4] Creating PolicyAdvisor PromptAgent in Foundry..." -ForegroundColor Green
$policyOutput = & $python "$repo/scripts/create_policy_advisor.py" 2>&1 | Tee-Object -Variable policyTee
$policyTee | ForEach-Object { Write-Host $_ }
if ($LASTEXITCODE -ne 0) {
    Write-Warning "PolicyAdvisor creation failed (exit $LASTEXITCODE) — you can re-run scripts/create_policy_advisor.py manually."
} else {
    # PolicyAdvisor is now a PromptAgent v1 — addressed by name, not ID.
    # Persist the agent name so the backend resolves the right Foundry agent
    # even if the customer overrides POLICY_ADVISOR_AGENT_NAME later.
    azd env set POLICY_ADVISOR_AGENT_NAME PolicyAdvisor | Out-Null
    $env:POLICY_ADVISOR_AGENT_NAME = "PolicyAdvisor"
    # The legacy POLICY_ADVISOR_AGENT_ID env var is no longer used; clear it
    # to avoid stale references confusing future deploys.
    azd env set POLICY_ADVISOR_AGENT_ID "" | Out-Null
    Remove-Item Env:\POLICY_ADVISOR_AGENT_ID -ErrorAction SilentlyContinue
}

# ---------------------------------------------------------------------
# 3. Bootstrap Databricks (optional)
# ---------------------------------------------------------------------

Write-Host ""
if ($env:DATABRICKS_HOST -and $env:BACKEND_PRINCIPAL_ID) {
    Write-Host "[3/4] Bootstrapping Databricks workspace..." -ForegroundColor Green
    Write-Host "      Creates a Serverless SQL warehouse + adds backend MI as a user." -ForegroundColor DarkGray

    # Pass the deployer's UPN through so the bootstrap script can SCIM them
    # in as a workspace admin. azd populates AZURE_PRINCIPAL_NAME on most
    # platforms; fall back to `az ad signed-in-user show` if missing.
    if (-not $env:AZURE_PRINCIPAL_NAME) {
        try {
            $env:AZURE_PRINCIPAL_NAME = az ad signed-in-user show --query userPrincipalName -o tsv 2>$null
        } catch { }
    }

    $bootstrapOutput = & $python "$repo/scripts/bootstrap_databricks.py" 2>&1 | Tee-Object -Variable bootstrapTee
    $bootstrapTee | ForEach-Object { Write-Host $_ }
    if ($LASTEXITCODE -ne 0) {
        Write-Error "Databricks bootstrap failed (exit $LASTEXITCODE)"
        exit $LASTEXITCODE
    }

    # Capture the warehouse ID, catalog (may have been auto-resolved), and
    # backend SP applicationId from the JSON-encoded last line of the script.
    $jsonLine = $bootstrapTee | Where-Object { $_ -match '^\{.*"warehouseId".*\}$' } | Select-Object -Last 1
    if ($jsonLine) {
        $parsed = $jsonLine | ConvertFrom-Json
        $warehouseId = $parsed.warehouseId
        $resolvedCatalog = $parsed.catalog
        $backendAppId = $parsed.backendApplicationId
        Write-Host ""
        Write-Host "      Captured warehouse id: $warehouseId" -ForegroundColor Green
        azd env set DATABRICKS_WAREHOUSE_ID $warehouseId | Out-Null
        $env:DATABRICKS_WAREHOUSE_ID = $warehouseId
        if ($backendAppId) {
            $env:BACKEND_APPLICATION_ID = $backendAppId
        }
        if ($resolvedCatalog) {
            Write-Host "      Resolved catalog:      $resolvedCatalog" -ForegroundColor Green
            azd env set DATABRICKS_CATALOG $resolvedCatalog | Out-Null
            $env:DATABRICKS_CATALOG = $resolvedCatalog
        } elseif (-not $env:DATABRICKS_CATALOG) {
            azd env set DATABRICKS_CATALOG contoso_logistics | Out-Null
            $env:DATABRICKS_CATALOG = 'contoso_logistics'
        }
        if (-not $env:DATABRICKS_SCHEMA) {
            azd env set DATABRICKS_SCHEMA operational | Out-Null
            $env:DATABRICKS_SCHEMA = 'operational'
        }
    } else {
        Write-Warning "Could not parse warehouse id from bootstrap output."
    }

    Write-Host ""
    Write-Host "      Seeding operational + analytics tables..." -ForegroundColor Green
    & $python "$repo/data/load_to_databricks.py"
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "Databricks seeding failed — re-run data/load_to_databricks.py manually."
    }

    # ---------------------------------------------------------------
    # Patch the backend Container App's env vars in place so the first
    # `azd up` produces a working app without needing a second
    # `azd provision`. Subsequent runs flow these values through bicep
    # (because azd persists them in the env file).
    # ---------------------------------------------------------------
    $backendApp = az containerapp list --resource-group $env:AZURE_RESOURCE_GROUP --query "[?contains(name, 'backend')].name | [0]" -o tsv
    if ($backendApp) {
        Write-Host ""
        Write-Host "      Patching backend Container App env vars ($backendApp)" -ForegroundColor DarkGray
        az containerapp update `
            --name $backendApp `
            --resource-group $env:AZURE_RESOURCE_GROUP `
            --set-env-vars `
                "DATABRICKS_HOST=$env:DATABRICKS_HOST" `
                "DATABRICKS_WAREHOUSE_ID=$env:DATABRICKS_WAREHOUSE_ID" `
                "DATABRICKS_CATALOG=$env:DATABRICKS_CATALOG" `
                "DATABRICKS_SCHEMA=$env:DATABRICKS_SCHEMA" `
                "DATABRICKS_ANALYTICS_SCHEMA=analytics" `
                "POLICY_ADVISOR_AGENT_NAME=$($env:POLICY_ADVISOR_AGENT_NAME ?? 'PolicyAdvisor')" `
                "AZURE_SUBSCRIPTION_ID=$env:AZURE_SUBSCRIPTION_ID" `
                "AZURE_RESOURCE_GROUP=$env:AZURE_RESOURCE_GROUP" `
            --output none
    }
} else {
    Write-Host "[3/4] Skipping Databricks bootstrap (DATABRICKS_HOST / BACKEND_PRINCIPAL_ID not set)" -ForegroundColor DarkGray
    Write-Host "      Set provisionDatabricks=true in main.parameters.json (or `azd env set PROVISION_DATABRICKS true`) to enable." -ForegroundColor DarkGray
    Write-Host "      The InventoryConcierge agent will fall back to the local DuckDB file." -ForegroundColor DarkGray
}

# ---------------------------------------------------------------------
# 4. Upload analytics CSVs to Fabric Lakehouse (optional)
# ---------------------------------------------------------------------

Write-Host ""
if ($env:FABRIC_WORKSPACE_NAME -and $env:FABRIC_LAKEHOUSE_NAME) {
    Write-Host "[4/4] Uploading analytics CSVs to Fabric Lakehouse..." -ForegroundColor Green
    & $python "$repo/data/load_to_fabric_lakehouse.py"
    if ($LASTEXITCODE -ne 0) {
        Write-Warning "Fabric Lakehouse upload failed — re-run data/load_to_fabric_lakehouse.py manually."
    }
    Write-Host ""
    Write-Host "Next steps for AnalyticsAdvisor:" -ForegroundColor Yellow
    Write-Host "  1. In the Fabric portal, load the uploaded CSVs into Lakehouse tables."
    Write-Host "  2. Create a Fabric Data Agent over the Lakehouse and publish."
    Write-Host "  3. azd env set FABRIC_WORKSPACE_ID  <workspace-guid>"
    Write-Host "  4. azd env set FABRIC_DATA_AGENT_ID <published-agent-guid>"
    Write-Host "  5. pwsh scripts/sync_fabric_env.ps1   # patches the backend live (no full re-provision)"
    Write-Host "  See FABRIC_DATA_AGENT_SETUP.md for the full walkthrough."
} else {
    Write-Host "[4/4] Skipping Fabric Lakehouse upload (FABRIC_WORKSPACE_NAME / FABRIC_LAKEHOUSE_NAME not set)" -ForegroundColor DarkGray
    Write-Host "      AnalyticsAdvisor will refuse to answer queries until you wire it up." -ForegroundColor DarkGray
    Write-Host "      See FABRIC_DATA_AGENT_SETUP.md for the manual setup walkthrough." -ForegroundColor DarkGray
}

# If the customer ALREADY set FABRIC_WORKSPACE_ID + FABRIC_DATA_AGENT_ID
# before running `azd up`, bicep already baked them into the backend's
# env. If they set them AFTER provision but the container app still has
# empty values, sync them here so the next `azd deploy backend` reads
# the right config and /api/analytics/health flips to configured=true.
if ($env:FABRIC_WORKSPACE_ID -and $env:FABRIC_DATA_AGENT_ID -and $env:AZURE_RESOURCE_GROUP) {
    $backendAppForFabric = az containerapp list --resource-group $env:AZURE_RESOURCE_GROUP --query "[?contains(name, 'backend')].name | [0]" -o tsv
    if ($backendAppForFabric) {
        Write-Host ""
        Write-Host "      Patching FABRIC_* env vars onto $backendAppForFabric" -ForegroundColor DarkGray
        $aud = if ($env:FABRIC_DATA_AGENT_AUDIENCE) { $env:FABRIC_DATA_AGENT_AUDIENCE } else { "https://api.fabric.microsoft.com/.default" }
        az containerapp update `
            --name $backendAppForFabric `
            --resource-group $env:AZURE_RESOURCE_GROUP `
            --set-env-vars `
                "FABRIC_WORKSPACE_ID=$env:FABRIC_WORKSPACE_ID" `
                "FABRIC_DATA_AGENT_ID=$env:FABRIC_DATA_AGENT_ID" `
                "FABRIC_DATA_AGENT_AUDIENCE=$aud" `
            --output none
    }
}

# ---------------------------------------------------------------------
# 5. Configure ACR registry on both Container Apps with system MI.
# ---------------------------------------------------------------------
# We deliberately skip the `registries` block in bicep (see comment in
# infra/modules/containerapp.bicep) to avoid a 20-min provisioning hang
# while the AcrPull role propagates. Once the RBAC modules have completed
# we add the registry config here so `azd deploy` can pull from ACR.

Write-Host ""
Write-Host "[5/5] Wiring ACR registry to Container Apps (system MI)..." -ForegroundColor Green
$acrServer = az acr list --resource-group $env:AZURE_RESOURCE_GROUP --query "[0].loginServer" -o tsv
if ($acrServer) {
    $apps = az containerapp list --resource-group $env:AZURE_RESOURCE_GROUP --query "[].name" -o tsv
    foreach ($app in ($apps -split "`n" | Where-Object { $_ })) {
        $app = $app.Trim()
        Write-Host "      -> $app  ->  $acrServer" -ForegroundColor DarkGray
        az containerapp registry set `
            --name $app `
            --resource-group $env:AZURE_RESOURCE_GROUP `
            --server $acrServer `
            --identity system `
            --output none
    }
} else {
    Write-Warning "Could not find an ACR in the resource group."
}

Write-Host ""
Write-Host "Postprovision complete." -ForegroundColor Cyan
Write-Host ""

# `scripts/` — One-shot setup + utility scripts

| File | Purpose |
|---|---|
| `postprovision.ps1` / `postprovision.sh` | Hook called by `azd up` after `provision`. Indexes policies, creates the PolicyAdvisor agent, optionally seeds Databricks + Fabric, wires ACR pull. |
| `postdeploy.ps1` / `postdeploy.sh` | Hook called by `azd up` after `deploy`. Pulls the live OpenAPI spec from the deployed backend and creates / updates the `InventoryConcierge` and `SupplyOpsRouter` PromptAgents in Foundry. Set `DEPLOY_PROMPT_AGENTS=false` to skip. |
| `create_policy_advisor.py` | Creates (or updates) the `PolicyAdvisor` PromptAgent in Foundry, configured with the built-in `AzureAISearchTool` pointing at the `contoso-policies` index. |
| `bootstrap_databricks.py` | Bootstraps the Databricks workspace — adds backend MI as a member, creates a Serverless SQL warehouse, sets up Unity Catalog schemas. |

## Postprovision flow

When `azd up` runs, after `provision` completes:

1. `azure.yaml`'s `postprovision` hook runs `scripts/postprovision.ps1`.
2. The script reads `azd env get-values` to pick up endpoints + IDs.
3. Creates a venv if needed, installs requirements.
4. Runs `python knowledge/upload_to_search.py` — uploads policy docs.
5. Runs `python scripts/create_policy_advisor.py` — creates the PolicyAdvisor agent.
6. If `DATABRICKS_HOST` is set: runs `python scripts/bootstrap_databricks.py` then `python data/load_to_databricks.py`.
7. If `FABRIC_WORKSPACE_NAME` is set: runs `python data/load_to_fabric_lakehouse.py`.
8. Wires ACR registry on both Container Apps (system MI).

## Postdeploy flow

After `azd deploy` completes (so the backend has a public URL):

1. `azure.yaml`'s `postdeploy` hook runs `scripts/postdeploy.ps1`.
2. Resolves `BACKEND_URL` from azd outputs (or, as a fallback, from
   `az containerapp show`).
3. Runs `python prompt_agents/extract_agent_tools_openapi.py` — pulls
   the live OpenAPI spec from the deployed backend.
4. Runs `python prompt_agents/deploy_all.py` — creates / updates the
   `InventoryConcierge` and `SupplyOpsRouter` PromptAgents in Foundry,
   each wired with an `OpenApiTool` pointing back at the backend.
5. Skips with `DEPLOY_PROMPT_AGENTS=false` — set this if you only want
   the in-process agents and PolicyAdvisor.

## Re-running individual steps

You can run any of these locally any time:

```pwsh
$env:AZURE_AI_PROJECT_ENDPOINT = "..."
$env:AZURE_AI_SEARCH_ENDPOINT  = "..."
$env:BACKEND_URL               = "..."
python knowledge/upload_to_search.py
python scripts/create_policy_advisor.py
python data/load_to_databricks.py
python data/load_to_fabric_lakehouse.py
python prompt_agents/extract_agent_tools_openapi.py
python prompt_agents/deploy_all.py
```

All of them are idempotent.

## Adding a new postprovision / postdeploy step

1. Add the step to both `*.ps1` and `*.sh` so `azd up` works on Windows
   and macOS/Linux.
2. Make the step idempotent (safe to re-run).
3. Don't fail the hook on optional steps — log a warning and continue
   so missing optional config doesn't break the deploy.

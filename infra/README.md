# `infra/` — Bicep + `azd up`

The repo is `azd up`-ready. Run that and you get the full app deployed.
See `../DEPLOY.md` for the full walkthrough.

## Layout

```
infra/
├── main.bicep                Subscription-scoped entry point. Creates the RG and delegates.
├── main.parameters.json      Parameters azd reads from the env (location, principalId, etc).
└── modules/
    ├── _resources.bicep      RG-scoped orchestrator. Calls every component module.
    ├── foundry.bicep         AI Foundry account + project + 2 model deployments (chat + reasoning).
    ├── search.bicep          Azure AI Search (Standard).
    ├── storage.bicep         Storage account + knowledge blob container.
    ├── eventgrid.bicep       Event Grid topic for IoT events.
    ├── insights.bicep        Log Analytics + App Insights.
    ├── containerapp.bicep    ACR + Container Apps env + backend + frontend apps.
    ├── databricks.bicep      OPTIONAL — Databricks workspace (gated by provisionDatabricks param).
    └── rbac.bicep            Reusable role-assignment helper.
```

## Naming convention

Every resource is `fasc-<kind>-<token>` where the token is a 13-char
hash of `(subscription, environmentName, location)`. ACR is the one
exception (no dashes allowed in registry names) — `fascacr<token>`.

This keeps names stable across `azd down` + `azd up` for the same env
name.

## Outputs

`main.bicep` outputs ~23 env vars consumed by:
- `azure.yaml` to wire the backend Container App with its config.
- `scripts/postprovision.ps1` to run the policy index + agent create.
- `.env.sample` and developer `azd env` for local debugging.

## Compiling without deploying

```pwsh
az bicep build --file infra/main.bicep
```

(There are some BCP037/BCP081 warnings on `allowProjectManagement` and
`Microsoft.CognitiveServices/accounts/projects` — the type catalog is
stale; the deploy works.)

## Toggles

| `azd env set …` | Effect |
|---|---|
| `PROVISION_DATABRICKS=true` | Adds the Databricks workspace module. |
| `CHAT_MODEL_NAME=gpt-4.1-mini` | Use a smaller chat model (e.g., for low-quota regions). |
| `REASONING_MODEL_NAME=…` | Override the reasoning model. |
| `CHAT_MODEL_CAPACITY=120` | Bump GlobalStandard TPM. |

## Local-dev RBAC

If `principalId` is set on the deployment (azd does this automatically
from `az ad signed-in-user show`), the same data-plane roles granted to
the backend MI are also granted to your user, so local `python ...`
scripts (data loaders, postprovision, eval) work without extra steps.

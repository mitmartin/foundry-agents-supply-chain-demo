# Setting up the Microsoft Fabric Data Agent

The `AnalyticsAdvisor` agent (`/analytics` page) is **the only piece of
the demo that requires manual setup in a non-Azure portal**. Once you
finish this walkthrough, every other surface is fully covered by
`azd up`.

The Fabric Data Agent provides natural-language SQL over a Fabric
Lakehouse — your agent passes a question like _"which Burger House
markets grew fastest YoY?"_ and gets back an English answer with the
underlying tables already joined.

---

## What you'll create

```
Fabric workspace: "Contoso Logistics" (or any name)
└── Lakehouse: "ContosoAnalytics"
    └── Files/analytics/
        ├── historical_sales.csv
        ├── demand_trends.csv
        ├── customer_mix.csv
        └── sku_velocity.csv
    └── Tables/                 (created from the CSVs)
        ├── historical_sales
        ├── demand_trends
        ├── customer_mix
        └── sku_velocity
└── Data Agent: "ContosoAnalyticsAgent"  (points at the Lakehouse)
```

---

## Prereqs

- A Fabric workspace where you have **Member** or **Admin**.
- Your Fabric tenant has **Data Agent (preview)** enabled. Ask your
  Fabric admin if not.
- You have run `azd up` (or at least have the analytics CSVs locally —
  `python data/generate_synthetic_data.py` produces them).
- You're signed in to `az` with the same Entra account that owns the
  Fabric workspace.

---

## 1. Create the Lakehouse

1. Open the Fabric portal → your workspace.
2. **+ New** → **Lakehouse** → name it `ContosoAnalytics` (or anything
   — just remember it for `FABRIC_LAKEHOUSE_NAME`).
3. Once created, leave the workspace tab open — you'll need its name in
   the next step.

---

## 2. Upload the analytics CSVs

```pwsh
# At the repo root
azd env set FABRIC_WORKSPACE_NAME "Contoso Logistics"   # exact name from the URL
azd env set FABRIC_LAKEHOUSE_NAME ContosoAnalytics
python data/load_to_fabric_lakehouse.py
```

The script uploads to the OneLake DFS endpoint:

```
https://onelake.dfs.fabric.microsoft.com/{workspace}/{lakehouse}.Lakehouse/Files/analytics/
```

Open the Lakehouse in Fabric — you should see `Files/analytics/` with
four CSVs.

---

## 3. Load the CSVs into Lakehouse tables

For each CSV, **right-click → Load to Tables → New table → keep the
default settings → Load**:

| CSV | Table name |
|---|---|
| `historical_sales.csv` | `historical_sales` |
| `demand_trends.csv` | `demand_trends` |
| `customer_mix.csv` | `customer_mix` |
| `sku_velocity.csv` | `sku_velocity` |

After all four loads finish, switch the Lakehouse view from **Files**
to **Tables** and confirm the four tables exist with row counts.

---

## 4. Create the Data Agent

1. In the workspace, **+ New** → **Data Agent (preview)**.
2. Name: `ContosoAnalyticsAgent`.
3. Add data source → **Lakehouse** → pick `ContosoAnalytics` →
   select all four tables.
4. (Optional but recommended) Add **example questions and answers** to
   the agent so it knows your domain vocabulary. Examples that work
   well with this dataset:

   - _"Which QSR customer had the highest revenue share in the last 6
     months?"_
   - _"Show me the demand trend YoY for BEEF-10-1 in 2025."_
   - _"What's the highest-velocity SKU in the Chicago market?"_

5. Click **Publish** (top right). Wait for the publish to complete.

> ⚠️ **Important: Data Agents must be created in the portal, not via REST.**
> The portal silently provisions the service-principal grants the agent
> needs to query your lakehouse / SQL endpoints. Agents created over the
> Fabric REST API will appear in the workspace and accept questions, but
> their NL2SQL tool returns empty results because those grants are missing.

### Already have a Data Agent? Add the lakehouse to it via script

If you already have a portal-created Data Agent in this workspace (with
*any* data source attached), you can attach the analytics lakehouse to
it without recreating it from scratch:

```pwsh
azd env set FABRIC_DATA_AGENT_ID  <existing-agent-guid>
azd env set FABRIC_LAKEHOUSE_ID   <lakehouse-guid>
azd env set FABRIC_LAKEHOUSE_NAME ContosoAnalytics
python scripts/configure_fabric_data_agent.py
```

The script pulls the agent's current definition, appends the four
analytics tables as a `lakehouse_tables` data source in both the `draft/`
and `published/` folders, and pushes back via `updateDefinition`.

**Schemas-enabled lakehouses (most new lakehouses are):**

If your lakehouse uses schemas (tables address as `dbo.historical_sales`,
not bare `historical_sales`), the configure script needs to know that
or Fabric will mark the registered tables as **"deleted"** in the
portal — even though the underlying tables exist and are queryable.
Set the schema before running the script:

```pwsh
azd env set FABRIC_LAKEHOUSE_SCHEMA dbo
python scripts/configure_fabric_data_agent.py
```

The script also auto-detects schemas-enabled mode if `pyodbc` is
installed and an ODBC SQL Server driver is on the machine. The
override is the safe path.

**Then open the agent in the Fabric portal.** With the schema-aware
definition the runtime usually picks up the lakehouse without any
further action — refresh the agent page and the tables should show as
healthy (not "deleted"). If the agent UI still flags any table as
deleted, click **Publish** in the upper right to force a runtime
refresh.

Quick-test the wiring (should return real rows, not "I don't have
access" deflection):

```pwsh
curl -X POST "$BACKEND_URL/api/analytics/chat" -H "Content-Type: application/json" `
  -d '{"message":"From historical_sales, top 5 SKUs by total revenue."}'
```

---

## 5. Grab the IDs

You need two GUIDs:

1. **Workspace ID** — from the URL when the workspace is open:
   ```
   https://app.fabric.microsoft.com/groups/{workspaceId}/...
                                            ^^^^^^^^^^^
   ```
2. **Data Agent ID** — open the published agent → URL contains:
   ```
   /aiSkills/{dataAgentId}/...
              ^^^^^^^^^^^
   ```
   Or open **Settings → About** for the canonical ID.

---

## 6. Wire them into the app

```pwsh
azd env set FABRIC_WORKSPACE_ID  <workspace-guid>
azd env set FABRIC_DATA_AGENT_ID <data-agent-guid>

# Fast path (~30s) — patches FABRIC_* onto the running backend Container
# App without a full re-provision. Run after every FABRIC_* env change.
pwsh scripts/sync_fabric_env.ps1     # or: sh scripts/sync_fabric_env.sh

# Slow path (~15min) — re-runs bicep and bakes the values into the
# Container App template. Only needed if you changed other infra.
# azd provision
```

> 💡 `azd deploy backend` alone does **not** push new env-var values to
> the container — it only rebuilds and re-pushes the image. Either run
> the `sync_fabric_env` helper (fast) or `azd provision` (clean) after
> any `azd env set FABRIC_*` change.

The `/api/analytics/health` endpoint should now return:

```json
{ "configured": true, "workspace_id": "...", "data_agent_id": "..." }
```

The yellow banner on the Analytics chat page will go away.

---

## 7. (Optional) Grant the backend identity Fabric access

For local dev, your `az login` user already has access via Fabric
workspace membership.

For the deployed backend Container App, make sure its system-assigned
managed identity is added to the Fabric workspace as **Member**:

1. Workspace → **Manage access** → **+ Add people or groups**.
2. Search for the Container App's principal ID:
   ```pwsh
   az containerapp show -n fasc-backend-<token> -g rg-<env> --query identity.principalId -o tsv
   ```
3. Role: **Member**.

---

## Verification

```pwsh
curl https://<your-frontend-url>/api/analytics/health
```

Then open the Analytics page and try:

> What's the QSR customer mix trend over the last 12 months?

You should get a streamed answer from the agent that cites which tables
the Fabric Data Agent queried under the hood.

---

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| `403 Forbidden` from the Fabric API | Your identity isn't a workspace Member, or Data Agent preview isn't enabled in your tenant. |
| Answers are vague / mention generic numbers | The Data Agent has no example Q&As yet — go back to step 4 and add 5-10. |
| Tool returns "no rows" | Tables are empty (the CSV → table load failed). Check **Tables** view in the Lakehouse. |
| Backend logs say "FABRIC_WORKSPACE_ID is required" | The env var wasn't set on the Container App. Run `pwsh scripts/sync_fabric_env.ps1` (or `azd provision`) after `azd env set`. `azd deploy` alone does not push env-var changes. |

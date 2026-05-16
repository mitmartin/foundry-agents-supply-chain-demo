# `knowledge/` — Policy markdown + AI Search index

The PolicyAdvisor agent grounds its answers in the markdown documents
here. They are uploaded as blobs (for citation links) and indexed into
Azure AI Search (for retrieval).

## Layout

```
knowledge/
├── policies/                          The "policy" docs PolicyAdvisor cites
│   ├── cold_chain_sop.md
│   ├── food_safety_haccp.md
│   ├── incident_response.md
│   ├── procurement_thresholds.md
│   ├── supplier_qualification.md
│   └── sustainability_targets.md
├── contoso_ops_handbook.md            Operational handbook (used by InventoryConcierge for context)
├── customer_specs_burgerhouse.md      Customer spec sheet
├── recall_procedures.md
├── seasonal_demand_playbook.md
├── supplier_sla.md
└── upload_to_search.py                Uploads docs to AI Search + the knowledge blob container
```

## Indexing

```pwsh
$env:AZURE_AI_SEARCH_ENDPOINT  = "https://<svc>.search.windows.net"
$env:AZURE_STORAGE_ACCOUNT_NAME = "<your-storage>"
python knowledge/upload_to_search.py
```

The script:
1. Uploads each `.md` file to the `knowledge` blob container (so the
   citations the model returns can deep-link to the source).
2. Chunks each doc by H2 headings.
3. Pushes chunks to the `contoso-policies` index in Azure AI Search.

The PolicyAdvisor PromptAgent (created by
`scripts/create_policy_advisor.py`) is configured with the Foundry
**built-in AzureAISearchTool** pointed at this index — no custom search
code in the agent itself.

## Editing the docs

These are plain markdown — edit freely. After edits:

```pwsh
python knowledge/upload_to_search.py
```

Re-running is safe; the script overwrites by document key.

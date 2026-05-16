# `foundry_workflow/` — Same workflow, built in the Foundry portal

`backend/agents/supply_ops_router.py` builds the reorder workflow with
**code** (Microsoft Agent Framework's `WorkflowBuilder`).

This folder contains the **same workflow built in the Foundry portal's
visual workflow designer**, exported as JSON. Keep both side by side so
you can show the two authoring experiences:

| Authoring experience | Pros | Best for |
|---|---|---|
| **WorkflowBuilder (code)** | Full Python, version with the rest of your code, easy to test locally, supports any Python tool. | Engineers, complex logic, anything that needs git review. |
| **Foundry portal workflow** | No code, drag-and-drop, instantly runnable from the portal, uses PromptAgents as nodes. | Business users, quick prototyping, lower-code teams. |

## Files

```
foundry_workflow/
├── reorder_workflow.json     The exported workflow definition
└── workflow_setup.md         How to import + run it in the Foundry portal
```

## How to load it

See `workflow_setup.md` — it walks through:

1. Foundry portal → Workflows → **+ Import**.
2. Pick `reorder_workflow.json`.
3. Bind each agent node to its PromptAgent (deployed by
   `prompt_agents/deploy_all.py`).
4. Run.

## Caveats

The portal workflow uses Foundry PromptAgents defined in YAML, so you must
deploy `prompt_agents/inventory_concierge` and
`prompt_agents/supply_ops_router` first. The HITL approval step is a
"wait for input" node in the portal workflow; in the code version it's
the in-process approval queue.

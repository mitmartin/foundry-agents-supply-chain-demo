# `eval/` — Foundry batch evaluations

These scripts run Foundry's batch eval flow against the
`InventoryConcierge` and `PolicyAdvisor` agents and post the results to
the **Evaluations** page in the Foundry portal — so you can demo eval
without leaving the portal.

## Files

```
eval/
├── inventory_concierge_dataset.jsonl    Seed eval dataset for InventoryConcierge
├── policy_advisor_dataset.jsonl         Seed eval dataset for PolicyAdvisor
├── run_inventory_evals.py                Runs the Foundry batch eval for InventoryConcierge
└── run_policy_evals.py                   Runs the Foundry batch eval for PolicyAdvisor
```

## Dataset shape

Each `.jsonl` line:

```json
{
  "id": "chi-beef-exposure",
  "query": "What's our beef-patty exposure at LOC-CHI-4521?",
  "context": "Latest inventory_history row for LOC-CHI-4521 / BEEF-10-1 ...",
  "ground_truth": "LOC-CHI-4521 is critically short on BEEF-10-1: 798.6 ...",
  "expected_behavior": "Answer from Databricks ..., include the location ID, SKU ID, ..."
}
```

The script also includes the agent's actual `response` and a
`latency_ms` field after the run.

## Running

```pwsh
$env:AZURE_AI_PROJECT_ENDPOINT = "https://<account>.services.ai.azure.com/api/projects/<project>"
$env:EVALUATION_MODEL_DEPLOYMENT = "gpt-4.1"   # judge model
python eval/run_inventory_evals.py
python eval/run_policy_evals.py
```

Each script:
1. Calls the agent for every row in its dataset.
2. Records the responses + latencies back into the JSONL.
3. Builds an `Evaluation` (`groundedness`, `relevance`, `coherence`,
   `similarity`, `fluency`).
4. Submits the eval to the Foundry project.
5. Prints the **portal deep link** to the eval run.

## Adding new test cases

Edit the JSONL file. Each line is independent; preserve the schema and
include a `context` snippet that matches what the agent should be able
to retrieve from data, otherwise the judge model will mark groundedness
as "not grounded".

Re-run the script — the eval rebuilds from the file.

## Continuous evaluation

For continuous (per-trace) evaluation in production, see the Foundry
portal → **Continuous Evaluation**. Hook these same evaluators to your
agent's traces and they'll run on every production turn.

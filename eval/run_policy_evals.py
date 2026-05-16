"""Run portal-visible Azure AI Foundry evaluations for the PolicyAdvisor agent."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from azure.ai.evaluation import GroundednessEvaluator, RelevanceEvaluator, evaluate
from azure.identity import DefaultAzureCredential

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from eval.run_inventory_evals import (  # pylint: disable=wrong-import-position
    API_VERSION,
    FOUNDRY_ENDPOINT,
    FOUNDRY_RESOURCE_ENDPOINT,
    RESULTS_PATH as INVENTORY_RESULTS_PATH,
    _read_jsonl,
    _write_jsonl,
    evaluation_model_deployment,
    extract_evaluation_id,
    portal_deep_link,
    print_metric_summary,
    resolve_azure_ai_project,
)

DATASET_PATH = REPO / "eval" / "policy_advisor_dataset.jsonl"
RESULTS_PATH = REPO / "eval" / "policy_advisor_results.json"


def build_policy_evaluators(credential: DefaultAzureCredential) -> tuple[dict[str, Any], dict[str, Any]]:
    model_config = {
        "azure_endpoint": FOUNDRY_RESOURCE_ENDPOINT,
        "azure_deployment": evaluation_model_deployment(),
        "api_version": API_VERSION,
    }
    evaluators = {
        "groundedness": GroundednessEvaluator(model_config, credential=credential),
        "relevance": RelevanceEvaluator(model_config, credential=credential),
    }
    evaluator_config = {
        "groundedness": {
            "column_mapping": {
                "query": "${data.query}",
                "response": "${data.response}",
                "context": "${data.context}",
            }
        },
        "relevance": {"column_mapping": {"query": "${data.query}", "response": "${data.response}"}},
    }
    return evaluators, evaluator_config


async def _ask_policy_with_retries(ask_policy_advisor: Any, query: str, attempts: int = 3) -> Any:
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return await ask_policy_advisor(query)
        except Exception as exc:  # transient Foundry/SSL errors happen occasionally during demos
            last_error = exc
            if attempt < attempts:
                print(f"  PolicyAdvisor attempt {attempt} failed: {exc}; retrying...")
                await asyncio.sleep(2 * attempt)
    raise last_error or RuntimeError("PolicyAdvisor invocation failed.")


async def run_policy_agent(rows: list[dict[str, Any]], reuse_responses: bool) -> list[dict[str, Any]]:
    from backend.agents.policy_advisor import ask_policy_advisor  # pylint: disable=import-outside-toplevel

    enriched: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        if reuse_responses and row.get("response") and not row.get("agent_error"):
            print(f"[{index}/{len(rows)}] Reusing response for {row['id']}")
            enriched.append(row)
            continue

        print(f"[{index}/{len(rows)}] Running PolicyAdvisor: {row['id']}")
        started = time.perf_counter()
        next_row = dict(row)
        try:
            result = await _ask_policy_with_retries(ask_policy_advisor, row["query"])
            next_row["response"] = result.text
            next_row["citations"] = result.citations
            next_row["policy_thread_id"] = result.thread_id
            next_row["policy_run_id"] = result.run_id
            next_row["policy_run_status"] = result.run_status
            next_row["policy_trace_url"] = result.trace_url
            next_row["policy_source"] = result.source
            next_row.pop("agent_error", None)
        except Exception as exc:  # keep row-level diagnostics in the eval artifact
            next_row["response"] = f"PolicyAdvisor invocation failed: {exc}"
            next_row["agent_error"] = str(exc)
        next_row["latency_ms"] = int((time.perf_counter() - started) * 1000)
        next_row["evaluated_at"] = datetime.now(timezone.utc).isoformat()
        enriched.append(next_row)
    return enriched


def main() -> int:
    parser = argparse.ArgumentParser(description="Run PolicyAdvisor Foundry evaluations.")
    parser.add_argument("--reuse-responses", action="store_true", help="Skip agent calls for rows that already have response.")
    parser.add_argument("--skip-upload", action="store_true", help="Run local agent response generation only; do not call evaluate().")
    args = parser.parse_args()

    rows = _read_jsonl(DATASET_PATH)
    rows = asyncio.run(run_policy_agent(rows, reuse_responses=args.reuse_responses))
    _write_jsonl(DATASET_PATH, rows)
    print(f"\nWrote PolicyAdvisor responses to {DATASET_PATH}")

    if args.skip_upload:
        print("Skipping Foundry upload because --skip-upload was set.")
        return 0

    azure_ai_project = resolve_azure_ai_project()
    azure_ai_project_endpoint = FOUNDRY_ENDPOINT.rstrip("/")
    credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
    evaluators, evaluator_config = build_policy_evaluators(credential)
    evaluation_name = f"PolicyAdvisor policy-grounding eval {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC}"

    print(f"Using evaluator deployment: {evaluation_model_deployment()}")
    print(f"Uploading portal-visible evaluation to Foundry project endpoint {azure_ai_project_endpoint}...")
    result = evaluate(
        data=str(DATASET_PATH),
        evaluators=evaluators,
        evaluator_config=evaluator_config,
        evaluation_name=evaluation_name,
        azure_ai_project=azure_ai_project_endpoint,
        fail_on_evaluator_errors=False,
        tags={
            "agent": "PolicyAdvisor",
            "demo": "foundry-agents-supply-chain-demo",
            "suite": "policy-grounding-smoke",
            "portal_visible": "true",
        },
        credential=credential,
    )

    result_dict = dict(result) if isinstance(result, dict) else getattr(result, "__dict__", {})
    RESULTS_PATH.write_text(json.dumps(result_dict, indent=2, default=str), encoding="utf-8")
    studio_url = result_dict.get("studio_url")
    evaluation_id = extract_evaluation_id(studio_url)
    print("\nEvaluation result summary")
    if evaluation_id:
        print(f"  evaluation_id: {evaluation_id}")
    if studio_url:
        print(f"  studio_url: {studio_url}")
    else:
        print("  ERROR: evaluate() completed but did not return a Foundry studio_url; upload is not portal-visible.")
    if "metrics" in result_dict:
        print(f"  metrics: {result_dict['metrics']}")
    print_metric_summary(result)
    print(f"\nLocal results: {RESULTS_PATH}")
    print(f"Inventory eval cache remains: {INVENTORY_RESULTS_PATH}")
    print(f"View evaluation list at: {portal_deep_link(azure_ai_project)}")
    return 0 if studio_url else 2


if __name__ == "__main__":
    raise SystemExit(main())

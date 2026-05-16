"""Run Azure AI Foundry evaluations for the InventoryConcierge agent.

The script reads scripts/eval_data.jsonl, runs each query through the
InventoryConcierge agent, writes responses back into the JSONL file, then uses
azure-ai-evaluation built-in evaluators and uploads the run to the Foundry
project so it appears in the Azure AI Foundry portal Evaluations tab.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from azure.ai.evaluation import (
    AzureAIProject,
    CoherenceEvaluator,
    FluencyEvaluator,
    GroundednessEvaluator,
    IntentResolutionEvaluator,
    RelevanceEvaluator,
    evaluate,
)
from azure.identity import DefaultAzureCredential

REPO = Path(__file__).resolve().parents[1]
DATASET_PATH = REPO / "eval" / "inventory_concierge_dataset.jsonl"
RESULTS_PATH = REPO / "eval" / "inventory_concierge_results.json"

# All endpoints / IDs come from the environment so this script is portable
# across azd environments. `azd env get-values` populates these from main.bicep.
FOUNDRY_ENDPOINT = os.environ.get("AZURE_AI_PROJECT_ENDPOINT", "").rstrip("/")
if not FOUNDRY_ENDPOINT:
    raise SystemExit("AZURE_AI_PROJECT_ENDPOINT is required (e.g. https://<account>.services.ai.azure.com/api/projects/<project>)")

# Resource endpoint = Foundry account URL (strip the /api/projects/... suffix).
_marker = "/api/projects/"
FOUNDRY_RESOURCE_ENDPOINT = (
    FOUNDRY_ENDPOINT.split(_marker)[0] if _marker in FOUNDRY_ENDPOINT else FOUNDRY_ENDPOINT
)
PROJECT_NAME = (
    FOUNDRY_ENDPOINT.split(_marker, 1)[1].split("/")[0]
    if _marker in FOUNDRY_ENDPOINT
    else os.environ.get("AZURE_FOUNDRY_PROJECT_NAME", "agents")
)

FOUNDRY_RESOURCE_NAME = os.environ.get("AZURE_FOUNDRY_ACCOUNT_NAME", "")
FOUNDRY_RESOURCE_GROUP = os.environ.get("AZURE_RESOURCE_GROUP", "")
FOUNDRY_SUBSCRIPTION_ID = os.environ.get("AZURE_SUBSCRIPTION_ID", "")
DEFAULT_AGENT_MODEL = os.environ.get("AZURE_AI_REASONING_MODEL_DEPLOYMENT_NAME", "gpt-4.1-mini")
# Built-in azure-ai-evaluation judges still send max_tokens; gpt-4.1 accepts it,
# while gpt-5 reasoning deployments require max_completion_tokens.
DEFAULT_EVALUATION_MODEL = os.environ.get("AZURE_AI_MODEL_DEPLOYMENT_NAME", "gpt-4.1")
API_VERSION = "2024-08-01-preview"
PORTAL_EVALUATIONS_URL = "https://ai.azure.com/resource/build/evaluations"


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def _run_az_json(args: list[str]) -> dict[str, Any] | list[Any] | None:
    az_executable = shutil.which("az") or shutil.which("az.cmd") or "az"
    try:
        completed = subprocess.run(
            [az_executable, *args, "-o", "json"],
            check=True,
            capture_output=True,
            text=True,
            timeout=45,
        )
    except (FileNotFoundError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None
    try:
        return json.loads(completed.stdout or "null")
    except json.JSONDecodeError:
        return None


def resolve_azure_ai_project() -> AzureAIProject:
    account = _run_az_json(["account", "show"])
    subscription_id = os.environ.get("AZURE_SUBSCRIPTION_ID")
    if isinstance(account, dict):
        subscription_id = subscription_id or account.get("id")
    subscription_id = subscription_id or FOUNDRY_SUBSCRIPTION_ID

    resource_group = (
        os.environ.get("AZURE_FOUNDRY_RESOURCE_GROUP")
        or os.environ.get("FOUNDRY_PROJECT_RESOURCE_GROUP")
        or os.environ.get("AZURE_RESOURCE_GROUP")
        or FOUNDRY_RESOURCE_GROUP
    )
    resource_name = os.environ.get("AZURE_FOUNDRY_RESOURCE_NAME", FOUNDRY_RESOURCE_NAME)
    resources = _run_az_json(
        [
            "resource",
            "list",
            "--name",
            resource_name,
            "--query",
            "[?type=='Microsoft.CognitiveServices/accounts']",
        ]
    )
    if isinstance(resources, list) and resources:
        resource_group = resource_group or resources[0].get("resourceGroup")

    if not subscription_id:
        raise RuntimeError("Unable to resolve Azure subscription. Run `az login` or set AZURE_SUBSCRIPTION_ID.")
    if not resource_group:
        raise RuntimeError("Unable to resolve Foundry resource group. Set AZURE_RESOURCE_GROUP if discovery fails.")

    return {
        "subscription_id": subscription_id,
        "resource_group_name": resource_group,
        "project_name": os.environ.get("AZURE_AI_PROJECT_NAME", PROJECT_NAME),
    }


def current_tenant_id() -> str | None:
    account = _run_az_json(["account", "show"])
    return str(account.get("tenantId")) if isinstance(account, dict) and account.get("tenantId") else None


def foundry_wsid(project: AzureAIProject) -> str:
    return (
        f"/subscriptions/{project['subscription_id']}"
        f"/resourceGroups/{project['resource_group_name']}"
        f"/providers/Microsoft.CognitiveServices/accounts/"
        f"{os.environ.get('AZURE_FOUNDRY_RESOURCE_NAME', FOUNDRY_RESOURCE_NAME)}"
        f"/projects/{project['project_name']}"
    )


def portal_deep_link(project: AzureAIProject) -> str:
    url = f"{PORTAL_EVALUATIONS_URL}?wsid={foundry_wsid(project)}"
    tenant_id = current_tenant_id()
    return f"{url}&tid={tenant_id}" if tenant_id else url


def extract_evaluation_id(studio_url: str | None) -> str | None:
    match = re.search(r"/evaluation/([^/?#]+)", studio_url or "")
    return match.group(1) if match else None


def evaluation_model_deployment() -> str:
    return (
        os.environ.get("AZURE_AI_EVALUATION_MODEL_DEPLOYMENT")
        or os.environ.get("AZURE_AI_MODEL_DEPLOYMENT_NAME")
        or DEFAULT_EVALUATION_MODEL
    )


async def _run_agent_once(agent: Any, query: str) -> str:
    response = await agent.run(query)
    text = getattr(response, "text", None)
    return text if text is not None else str(response)


async def run_agent(rows: list[dict[str, Any]], reuse_responses: bool) -> list[dict[str, Any]]:
    sys.path.insert(0, str(REPO))
    os.environ.setdefault("AZURE_AI_REASONING_MODEL", DEFAULT_AGENT_MODEL)
    if os.environ.get("FOUNDRY_EVAL_USE_LIVE_DATABRICKS", "").strip().lower() not in {"1", "true", "yes"}:
        os.environ["DATABRICKS_HOST"] = ""
        os.environ["DATABRICKS_TOKEN"] = ""
        os.environ["FABRIC_LIVE"] = "false"

    from backend.agents.inventory_concierge import build as build_concierge  # pylint: disable=import-outside-toplevel

    agent = build_concierge()
    enriched: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        if reuse_responses and row.get("response") and not row.get("agent_error"):
            print(f"[{index}/{len(rows)}] Reusing response for {row['id']}")
            enriched.append(row)
            continue

        print(f"[{index}/{len(rows)}] Running InventoryConcierge: {row['id']}")
        started = time.perf_counter()
        next_row = dict(row)
        try:
            next_row["response"] = await _run_agent_once(agent, row["query"])
            next_row.pop("agent_error", None)
        except Exception as exc:  # keep the eval artifact debuggable if one row fails
            next_row["response"] = f"InventoryConcierge invocation failed: {exc}"
            next_row["agent_error"] = str(exc)
        next_row["latency_ms"] = int((time.perf_counter() - started) * 1000)
        next_row["evaluated_at"] = datetime.now(timezone.utc).isoformat()
        enriched.append(next_row)
    return enriched


def build_evaluators(credential: DefaultAzureCredential | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    credential = credential or DefaultAzureCredential(exclude_interactive_browser_credential=True)
    model_config = {
        "azure_endpoint": os.environ.get("AZURE_OPENAI_ENDPOINT", FOUNDRY_RESOURCE_ENDPOINT),
        "azure_deployment": evaluation_model_deployment(),
        "api_version": os.environ.get("AZURE_OPENAI_API_VERSION", API_VERSION),
    }
    evaluators = {
        "relevance": RelevanceEvaluator(model_config, credential=credential),
        "groundedness": GroundednessEvaluator(model_config, credential=credential),
        "fluency": FluencyEvaluator(model_config, credential=credential),
        "coherence": CoherenceEvaluator(model_config, credential=credential),
        "intent_resolution": IntentResolutionEvaluator(model_config, credential=credential),
    }
    evaluator_config = {
        "relevance": {"column_mapping": {"query": "${data.query}", "response": "${data.response}"}},
        "groundedness": {
            "column_mapping": {
                "query": "${data.query}",
                "response": "${data.response}",
                "context": "${data.context}",
            }
        },
        "fluency": {"column_mapping": {"response": "${data.response}"}},
        "coherence": {"column_mapping": {"query": "${data.query}", "response": "${data.response}"}},
        "intent_resolution": {"column_mapping": {"query": "${data.query}", "response": "${data.response}"}},
    }
    return evaluators, evaluator_config


def print_metric_summary(result: Any) -> None:
    result_dict = dict(result) if isinstance(result, dict) else getattr(result, "__dict__", {})
    metrics = result_dict.get("metrics") or result_dict.get("summary", {}).get("metrics") or {}
    if metrics:
        print("\nSample scores")
        for name, score in metrics.items():
            print(f"  {name}: {score}")
    else:
        print("\nSample scores: see uploaded run details in Azure AI Foundry.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run InventoryConcierge Foundry evaluations.")
    parser.add_argument("--reuse-responses", action="store_true", help="Skip agent calls for rows that already have response.")
    parser.add_argument("--skip-upload", action="store_true", help="Run local agent response generation only; do not call evaluate().")
    args = parser.parse_args()

    rows = _read_jsonl(DATASET_PATH)
    rows = asyncio.run(run_agent(rows, reuse_responses=args.reuse_responses))
    _write_jsonl(DATASET_PATH, rows)
    print(f"\nWrote agent responses to {DATASET_PATH}")

    if args.skip_upload:
        print("Skipping Foundry upload because --skip-upload was set.")
        return 0

    azure_ai_project = resolve_azure_ai_project()
    azure_ai_project_endpoint = os.environ.get("AZURE_AI_PROJECT_ENDPOINT", FOUNDRY_ENDPOINT).rstrip("/")
    credential = DefaultAzureCredential(exclude_interactive_browser_credential=True)
    evaluators, evaluator_config = build_evaluators(credential)
    evaluation_name = f"InventoryConcierge supply-chain smoke eval {datetime.now(timezone.utc):%Y-%m-%d %H:%M UTC}"

    print(f"Using evaluated agent deployment: {os.environ.get('AZURE_AI_REASONING_MODEL', DEFAULT_AGENT_MODEL)}")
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
            "agent": "InventoryConcierge",
            "demo": "foundry-agents-supply-chain-demo",
            "suite": "supply-chain-smoke",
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
    print(f"View evaluation list at: {portal_deep_link(azure_ai_project)}")
    return 0 if studio_url else 2


if __name__ == "__main__":
    raise SystemExit(main())

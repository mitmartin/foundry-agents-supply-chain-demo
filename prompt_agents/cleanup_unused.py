"""Delete the unused PromptAgent registrations from Foundry.

After the demo consolidation we no longer ship the InventoryConcierge or
SupplyOpsRouter PromptAgents — the chat surfaces in the UI use the hosted
containerized agent (InventoryConcierge) and the in-process Agent Framework
WorkflowBuilder (SupplyOpsRouter) respectively. Leaving those PromptAgents
registered cluttered the Foundry portal Agents pane with two never-invoked
agents, which was confusing during demos.

Run this once after the consolidation to clean up the Foundry project. It is
idempotent: missing agents are silently skipped.

Usage::

    python prompt_agents/cleanup_unused.py
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from azure.ai.projects import AIProjectClient
from azure.identity import AzureCliCredential

from backend.config import get_settings


# Hard-coded list — these are the only PromptAgents the old `deploy_all.py`
# used to register that the consolidated demo no longer needs.
TARGETS = [
    "InventoryConcierge",
    "SupplyOpsRouter",
]


def main() -> int:
    s = get_settings()
    client = AIProjectClient(endpoint=s.foundry_endpoint, credential=AzureCliCredential())
    print(f"Cleaning up unused PromptAgents on {s.foundry_endpoint}")
    deleted: list[str] = []
    skipped: list[str] = []
    failed: list[tuple[str, str]] = []
    for name in TARGETS:
        try:
            client.agents.get(agent_name=name)
        except Exception:
            skipped.append(name)
            print(f"  - {name} - not registered, skipping")
            continue
        try:
            client.agents.delete(agent_name=name)
            deleted.append(name)
            print(f"  [OK] {name} - deleted")
        except Exception as e:
            failed.append((name, str(e)))
            print(f"  [FAIL] {name} - delete failed: {e}")
    print()
    print(f"Done. deleted={len(deleted)} skipped={len(skipped)} failed={len(failed)}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())

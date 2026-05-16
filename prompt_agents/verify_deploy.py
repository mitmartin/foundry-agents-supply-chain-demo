"""Verify the deployed PromptAgents have tools attached."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from azure.ai.projects import AIProjectClient
from azure.identity import AzureCliCredential
from backend.config import get_settings

s = get_settings()
client = AIProjectClient(endpoint=s.foundry_endpoint, credential=AzureCliCredential())

for name in ("InventoryConcierge", "SupplyOpsRouter"):
    try:
        head = client.agents.get(agent_name=name)
        # The `versions` field on AgentDetails is a friendly label; for the
        # full definition we have to fetch the version explicitly. We don't
        # know the version number a priori, so list and pick the highest.
        version_no = "1"
        try:
            for v in client.agents.list_versions(agent_name=name):
                if str(v.version) > version_no:
                    version_no = str(v.version)
        except Exception:
            pass
        v = client.agents.get_version(agent_name=name, agent_version=version_no)
        defn = v.definition
        tools = defn.get("tools") or []
        print(f"\n[{name}]  v={v.version}  id={head.id}  tools={len(tools)}")
        for i, t in enumerate(tools):
            t_type = t.get("type", "?")
            extra = ""
            if t_type == "openapi":
                paths = list(t.get("openapi", {}).get("spec", {}).get("paths", {}).keys())
                extra = f" — {len(paths)} paths"
            print(f"  [{i}] {t_type}{extra}")
    except Exception as e:
        print(f"\n[{name}]  ERROR: {e}")

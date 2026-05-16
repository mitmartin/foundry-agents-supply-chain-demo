"""Subset the FastAPI OpenAPI spec to /agent-tools paths and rewrite
the server URL to point at the deployed backend.

The Foundry PromptAgents in `prompt_agents/` use this spec via
`OpenApiTool.spec` so the Foundry Playground can call the backend's
agent-tools surface directly.

Run anytime — fetches the live spec from the deployed backend URL
(`BACKEND_URL` env var) or, as a fallback, a locally running backend on
http://127.0.0.1:8000.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request


def fetch(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=15) as r:
        return json.loads(r.read())


def main(out_path: str = "prompt_agents/agent_tools_openapi.json") -> None:
    backend_url = os.environ.get("BACKEND_URL", "").rstrip("/")
    candidates = []
    if backend_url:
        candidates.append(backend_url)
    candidates.append("http://127.0.0.1:8000")

    spec: dict | None = None
    chosen: str | None = None
    for src in candidates:
        try:
            print(f"-> fetching {src}/openapi.json")
            spec = fetch(f"{src}/openapi.json")
            chosen = src
            print(f"   ok, {len(spec.get('paths', {}))} paths")
            break
        except Exception as e:  # noqa: BLE001 — surface the cause for the operator
            print(f"   skip ({e})")
    if not spec or not chosen:
        sys.exit("could not fetch any openapi spec — set BACKEND_URL or run the backend locally")

    spec["servers"] = [{"url": chosen, "description": "Backend"}]
    spec["paths"] = {p: v for p, v in spec["paths"].items() if p.startswith("/agent-tools")}

    # Strip 'tags' on operations (Foundry doesn't need them).
    for path_item in spec["paths"].values():
        for op in path_item.values():
            if isinstance(op, dict):
                op.pop("tags", None)

    print(f"-> kept {len(spec['paths'])} agent-tool paths, server={chosen}")
    with open(out_path, "w", encoding="utf-8") as out:
        json.dump(spec, out, indent=2)
    print(f"-> wrote {out_path}")


if __name__ == "__main__":
    main()

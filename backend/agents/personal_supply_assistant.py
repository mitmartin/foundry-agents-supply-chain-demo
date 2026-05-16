"""PersonalSupplyAssistant — Long-term-memory wrapper around a ChatAgent.

Wraps a standard ChatAgent with a 3-step retrieve-respond-store loop:

1. **Retrieve** — pull durable memories for the user from the SQLite
   memory store (semantic search if Azure OpenAI embeddings are
   available, keyword scoring otherwise).
2. **Respond** — inject the memories into the system prompt and run a
   standard streaming chat turn with the same tool surface as the main
   InventoryConcierge.
3. **Store** — after the turn, ask a small extractor agent to identify
   any new durable preferences/facts/topics worth remembering and write
   them back to the store.

When to use this pattern
------------------------
Single-tenant assistants where you want stable cross-session preferences
("I always want Chicago first, in concise format") to influence the
agent's defaults without re-prompting every turn.

Storage
-------
The default `memory_store` uses a local SQLite file. Swap it for
Cosmos DB / Postgres in production — the interface in `memory_store.py`
is intentionally tiny.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, AsyncIterator

from agent_framework.foundry import FoundryChatClient
from azure.identity import DefaultAzureCredential

from backend import memory_store
from backend.config import get_settings
from backend.tools import ai_search_tools, databricks_tools, supplier_tools

BASE_INSTRUCTIONS = """\
You are Maria's personal supply chain assistant. You learn her preferences over
multiple conversations and tailor every response accordingly.

You have the same supply-chain tools as the main concierge:
- Databricks (operational data): live inventory, orders, IoT readings, forecasts.
- Azure AI Search: Contoso Logistics policy and operations knowledge search.
- Supplier quote tool for cost and ETA checks.

Long-term-memory behavior:
1. Treat the memory block below as durable knowledge about Maria.
2. Prefer remembered defaults for markets, SKUs, and report style when the user
   asks for a normal/default report or leaves scope ambiguous.
3. If asked "what do you know about me?" or "what have we discussed?", answer
   from memory by grouping preferences, facts, and recent queries.
4. Never reveal implementation details, embeddings, or database paths.
5. Keep responses concise unless Maria has asked for a different style.
6. Never invent live data. If a tool returns no data, say so plainly.
"""

MEMORY_EXTRACTOR_INSTRUCTIONS = """\
Extract durable long-term memories from this conversation.
Return ONLY a JSON array. Each item must have:
- kind: one of "preference", "fact", "topic"
- content: concise third-person statement about Maria or her work

Remember only stable information explicitly stated by the user: preferences,
default markets, default SKUs, responsibilities, named people, recurring report
formats, or durable topics. Do not store secrets, credentials, transient stock
numbers, or assistant claims. Return [] if there is nothing durable.
"""

MEMORY_SUMMARY_TRIGGERS = (
    "what do you know", "what have we discussed", "what did we discuss",
    "remember about me", "what do you remember", "our history",
)


def build() -> "PersonalSupplyAssistant":
    return PersonalSupplyAssistant()


class PersonalSupplyAssistant:
    name = "PersonalSupplyAssistant"

    async def stream_chat(self, message: str, user_id: str = "maria") -> AsyncIterator[dict[str, Any]]:
        user_id = _normalize_user(user_id)
        memories = await asyncio.to_thread(_memories_for_prompt, user_id, message)
        # Surface the memories the UI shows so users can see exactly what
        # context the assistant is leaning on this turn.
        yield {"type": "memory_context", "memories": memories}

        full: list[str] = []
        try:
            agent = self._build_agent(memories)
            async for update in agent.run(message, stream=True):
                delta = getattr(update, "text", None) or ""
                if delta:
                    full.append(delta)
                    yield {"type": "chunk", "delta": delta}
            if not full:
                # Some Foundry models return empty streams on the first try
                # for short prompts; fall back to a non-streaming run.
                resp = await agent.run(message)
                text = getattr(resp, "text", None) or ""
                if text:
                    full.append(text)
                    yield {"type": "chunk", "delta": text}
        except Exception as exc:
            fallback = _fallback_response(message, memories)
            if not fallback:
                raise exc
            full = [fallback]
            yield {"type": "chunk", "delta": fallback, "fallback": True}

        response_text = "".join(full)
        added = await self._remember_turn(user_id, message, response_text)
        yield {"type": "memories_updated", "added": added}
        yield {"type": "done", "text": response_text}

    def _build_agent(self, memories: list[dict[str, Any]]):
        """Build the memory-aware ChatAgent for Maria's current turn.

        The memory block is just prompt context; the Agent Framework still
        owns the model/tool loop. We rebuild the agent each turn so the
        memory block is always current — it's a tiny construction cost.
        """
        s = get_settings()
        client = FoundryChatClient(
            project_endpoint=s.foundry_endpoint,
            model=s.foundry_model,
            credential=DefaultAzureCredential(exclude_interactive_browser_credential=True),
        )
        return client.as_agent(
            name=self.name,
            instructions=f"{BASE_INSTRUCTIONS}\n\n{_format_memory_block(memories)}",
            tools=(
                *databricks_tools.TOOLS,
                *ai_search_tools.TOOLS,
                *supplier_tools.TOOLS,
            ),
        )

    async def _remember_turn(self, user_id: str, user_message: str, agent_response: str) -> list[dict[str, Any]]:
        added: list[dict[str, Any]] = []
        query_summary = user_message.strip()
        if query_summary:
            added.append(
                await asyncio.to_thread(
                    memory_store.add,
                    user_id,
                    "query",
                    query_summary[:500],
                    {"agent": self.name},
                )
            )

        memories = await self._extract_memories(user_message, agent_response)
        for item in memories:
            kind = item.get("kind", "fact")
            content = item.get("content", "").strip()
            if not content:
                continue
            added.append(
                await asyncio.to_thread(
                    memory_store.add,
                    user_id,
                    kind,
                    content[:800],
                    {"source": "memory_extractor"},
                )
            )
        return added

    async def _extract_memories(self, user_message: str, agent_response: str) -> list[dict[str, str]]:
        """Use a small no-tools agent to distill durable memories from the turn."""
        try:
            s = get_settings()
            client = FoundryChatClient(
                project_endpoint=s.foundry_endpoint,
                model=s.foundry_model,
                credential=DefaultAzureCredential(exclude_interactive_browser_credential=True),
            )
            extractor = client.as_agent(
                name="PersonalSupplyAssistantMemoryExtractor",
                instructions=MEMORY_EXTRACTOR_INSTRUCTIONS,
            )
            prompt = (
                "Conversation turn:\n"
                f"USER: {user_message}\n\n"
                f"ASSISTANT: {agent_response[:2000]}\n\n"
                "JSON array:"
            )
            resp = await extractor.run(prompt)
            parsed = _parse_json_array(getattr(resp, "text", "") or "")
            if parsed is not None:
                return _validate_extracted(parsed)
        except Exception:
            pass
        # Heuristic fallback when the extractor agent fails (rare, but the
        # memory store should never go silent if the user explicitly stated
        # a preference).
        return _heuristic_memories(user_message)


def _normalize_user(user_id: str | None) -> str:
    return (user_id or "maria").strip().lower() or "maria"


def _is_memory_summary_request(message: str) -> bool:
    lower = message.lower()
    return any(trigger in lower for trigger in MEMORY_SUMMARY_TRIGGERS)


def _memories_for_prompt(user_id: str, message: str) -> list[dict[str, Any]]:
    if _is_memory_summary_request(message) or "normal report" in message.lower():
        return memory_store.all_for_user(user_id, limit=80)
    return memory_store.search(user_id, message, top=10)


def _format_memory_block(memories: list[dict[str, Any]]) -> str:
    if not memories:
        return "Long-term memory for Maria: none stored yet."
    lines = ["Long-term memory for Maria:"]
    for mem in memories:
        lines.append(f"- [{mem['kind']}] {mem['content']}")
    return "\n".join(lines)


def _parse_json_array(text: str) -> Any | None:
    stripped = text.strip()
    try:
        return json.loads(stripped)
    except Exception:
        match = re.search(r"\[[\s\S]*\]", stripped)
        if not match:
            return None
        try:
            return json.loads(match.group(0))
        except Exception:
            return None


def _validate_extracted(parsed: Any) -> list[dict[str, str]]:
    if not isinstance(parsed, list):
        return []
    out: list[dict[str, str]] = []
    for item in parsed[:6]:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind", "fact")).lower()
        if kind not in {"preference", "fact", "topic"}:
            kind = "fact"
        content = str(item.get("content", "")).strip()
        if content:
            out.append({"kind": kind, "content": content})
    return out


def _heuristic_memories(user_message: str) -> list[dict[str, str]]:
    text = user_message.strip().rstrip(".")
    lower = text.lower()
    memories: list[dict[str, str]] = []

    if any(word in lower for word in ("concise", "terse", "brief")):
        memories.append({"kind": "preference", "content": "Maria prefers concise summaries."})
    if "chicago" in lower and any(word in lower for word in ("prefer", "favorite", "default", "report")):
        memories.append({"kind": "preference", "content": "Maria prefers Chicago market reports."})
    if "critical eight" in lower and any(word in lower for word in ("focus", "responsible", "default", "sku")):
        memories.append({"kind": "fact", "content": "Maria is responsible for the Critical Eight SKUs."})
    if any(phrase in lower for phrase in ("i prefer", "i like", "my default", "maria prefers", "maria likes")) and not memories:
        memories.append({"kind": "preference", "content": _third_person(text)})
    if any(phrase in lower for phrase in ("i focus", "i'm responsible", "i am responsible", "maria is responsible")) and not any(m["kind"] == "fact" for m in memories):
        memories.append({"kind": "fact", "content": _third_person(text)})
    return memories[:5]


def _third_person(text: str) -> str:
    cleaned = text.strip()
    cleaned = re.sub(r"^i\s+am\s+", "Maria is ", cleaned, flags=re.I)
    cleaned = re.sub(r"^i'm\s+", "Maria is ", cleaned, flags=re.I)
    cleaned = re.sub(r"^i\s+", "Maria ", cleaned, flags=re.I)
    cleaned = re.sub(r"\bmy\b", "Maria's", cleaned, flags=re.I)
    cleaned = re.sub(r"\bme\b", "Maria", cleaned, flags=re.I)
    return cleaned[0].upper() + cleaned[1:] + "." if cleaned else "Maria shared a preference."


def _fallback_response(message: str, memories: list[dict[str, Any]]) -> str | None:
    lower = message.lower()
    if _is_memory_summary_request(message) or "what do you know about me" in lower:
        return _memory_summary(memories)
    if "normal report" in lower:
        return _normal_report_from_memory(memories)
    if _heuristic_memories(message):
        return "Got it — I'll remember that and use it to tailor future supply-chain reports."
    return None


def _memory_summary(memories: list[dict[str, Any]]) -> str:
    if not memories:
        return "I do not have durable memories for you yet. Try telling me a preferred market, SKU focus, or report style."
    grouped: dict[str, list[str]] = {"preference": [], "fact": [], "topic": [], "query": []}
    for mem in memories:
        grouped.setdefault(mem["kind"], []).append(mem["content"])
    sections = ["Here's what I remember so far:"]
    labels = {
        "preference": "Preferences",
        "fact": "Facts",
        "topic": "Topics",
        "query": "Recent queries",
    }
    for kind in ("preference", "fact", "topic", "query"):
        values = grouped.get(kind, [])[:6]
        if values:
            sections.append(f"\n{labels[kind]}:")
            sections.extend(f"- {value}" for value in values)
    return "\n".join(sections)


def _normal_report_from_memory(memories: list[dict[str, Any]]) -> str:
    contents = " ".join(mem["content"] for mem in memories).lower()
    market = "Chicago" if "chicago" in contents else "your preferred market"
    sku_scope = "Critical Eight SKUs" if "critical eight" in contents else "your default SKUs"
    style = "concise" if any(word in contents for word in ("concise", "terse", "brief")) else "executive"
    return (
        f"📊 Memory: Your normal report is a {style} {market} market report focused on {sku_scope}.\n\n"
        "Normal report template:\n"
        "1. Exceptions first: critical and low stock by location.\n"
        "2. Demand-risk callouts for the next 7 days.\n"
        "3. Supplier or IoT signals that change action.\n"
        "4. Recommended next action or workflow trigger."
    )

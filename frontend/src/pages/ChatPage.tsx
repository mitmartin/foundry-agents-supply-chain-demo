/**
 * ChatPage — InventoryConcierge.
 *
 * The chat surface in the UI invokes the **Foundry hosted** (containerized)
 * InventoryConcierge through `/api/chat`, which proxies to
 * the data-plane Responses endpoint of `inventory-concierge-hosted`. Foundry
 * runs the container, mints a per-agent managed identity for it, and serves
 * traces in the portal — see the runtime card below the header for the
 * explainer the demo operator can read aloud.
 */
import { useEffect, useRef, useState } from "react";
import { api, postSSE } from "../api";
import { ReasoningPanel, type ReasoningStep } from "../components/ReasoningPanel";
import { RuntimeCard } from "../components/RuntimeCard";
import { TypingDots } from "../components/TypingDots";

const FOUNDRY_TRACE_URL_FALLBACK = "https://ai.azure.com/";

type Surface = "databricks" | "search" | "workflow";

type SurfaceMeta = {
  label: string;
  emoji: string;
  description: string;
  color: string;
};

const SURFACES: Record<Surface, SurfaceMeta> = {
  databricks: {
    label: "Databricks (operational)",
    emoji: "📊",
    description:
      "Live operational data — inventory, IoT bin weights, demand forecast, supplier orders — queried via the Databricks SQL Statements REST API. Falls back to local DuckDB when no Databricks workspace is configured.",
    color: "#4f9bff",
  },
  search: {
    label: "Azure AI Search",
    emoji: "📚",
    description:
      "Curated knowledge — customer specs, supplier SLAs, recall procedures, ops handbook — indexed in Azure AI Search and grounded with citations to the source markdown.",
    color: "#2ee3a4",
  },
  workflow: {
    label: "Multi-agent workflow",
    emoji: "🤖",
    description:
      "Dispatches the in-process SupplyOpsRouter multi-agent workflow (InventoryAnalyst → DemandForecaster → ProcurementPlanner) and returns the resulting reorder plan. Plans over the dollar threshold pause for human-in-the-loop approval, and the chat surfaces the approval link inline.",
    color: "#ffb84d",
  },
};

type StoryPrompt = {
  prompt: string;
  surface: Surface;
  caption: string;
};

const STORY_PROMPTS: StoryPrompt[] = [
  {
    prompt: "What's our beef-patty exposure at LOC-CHI-4521 right now?",
    surface: "databricks",
    caption: "Diagnose: pull the latest on-hand vs. safety-stock from the Databricks operational schema.",
  },
  {
    prompt: "What's the safety-stock policy for the Critical Eight SKUs?",
    surface: "search",
    caption: "Ground the answer in policy: hit Azure AI Search for the customer-spec doc.",
  },
  {
    prompt: "Are any IoT alerts open in the Chicago metro right now?",
    surface: "databricks",
    caption: "Check the IoT feed for cooler-temp / bin-weight alerts in LOC-CHI-*.",
  },
  {
    prompt: "Build me a reorder plan for the Chicago market for the next 7 days.",
    surface: "workflow",
    caption: "Take action: dispatch the SupplyOpsRouter workflow to build, price, and route the plan for HITL approval.",
  },
];

type Msg = {
  who: "user" | "agent";
  text: string;
  reasoning?: ReasoningStep[];
  traceUrl?: string;
  isStreaming?: boolean;
};

type ChatEvent = {
  type: string;
  delta?: string;
  text?: string;
  message?: string;
  name?: string;
  args?: unknown;
  result?: unknown;
  duration_ms?: number | null;
  call_id?: string;
  trace_url?: string;
};

const QUICK_PROMPTS = STORY_PROMPTS.map((p) => p.prompt);

function stepFromEvent(ev: ChatEvent): ReasoningStep {
  return {
    id: `${Date.now()}-${Math.random().toString(36).slice(2)}`,
    type: ev.type as ReasoningStep["type"],
    name: ev.name,
    args: ev.args,
    result: ev.result,
    duration_ms: ev.duration_ms,
    call_id: ev.call_id,
    text: ev.text,
  };
}

function joinReasoningText(current: string, next: string): string {
  const text = next.trim();
  if (!text) return current;
  if (!current) return text;
  if (/\s$/.test(current) || /^[.,;:!?)}\]'"`]/.test(text)) return current + text;
  return `${current} ${text}`;
}

function appendReasoningEvent(steps: ReasoningStep[], ev: ChatEvent): ReasoningStep[] {
  if (ev.type === "thinking") {
    const text = (ev.text ?? "").trim();
    if (!text) return steps;
    const last = steps[steps.length - 1];
    if (last?.type === "thinking") {
      return [...steps.slice(0, -1), { ...last, text: joinReasoningText(last.text ?? "", text) }];
    }
  }
  return [...steps, stepFromEvent(ev)];
}

export function ChatPage() {
  // We pull the per-agent Foundry portal URL from `/healthz` so the same code
  // works against any project (no hardcoded subscription / rg). The fallback
  // points to the new portal home, never the legacy `/build/agents` URL.
  const [foundryUrl, setFoundryUrl] = useState<string>(FOUNDRY_TRACE_URL_FALLBACK);
  useEffect(() => {
    api
      .health()
      .then((h) => {
        const url = h?.foundry_agent_urls?.["InventoryConcierge"];
        if (url) setFoundryUrl(url);
      })
      .catch(() => {});
  }, []);

  const [msgs, setMsgs] = useState<Msg[]>([
    {
      who: "agent",
      text: "Hi — I'm InventoryConcierge. Ask me about live inventory, IoT alerts, supplier orders, or kick off a reorder plan.",
      traceUrl: foundryUrl,
    },
  ]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    ref.current?.scrollTo({ top: ref.current.scrollHeight, behavior: "smooth" });
  }, [msgs]);

  function updateLastAgent(updater: (msg: Msg) => Msg) {
    setMsgs((m) => {
      const copy = [...m];
      for (let i = copy.length - 1; i >= 0; i -= 1) {
        if (copy[i].who === "agent") {
          copy[i] = updater(copy[i]);
          break;
        }
      }
      return copy;
    });
  }

  async function send(text?: string) {
    const message = (text ?? input).trim();
    if (!message || sending) return;
    setInput("");
    setSending(true);
    setMsgs((m) => [
      ...m,
      { who: "user", text: message },
      { who: "agent", text: "", reasoning: [], traceUrl: foundryUrl, isStreaming: true },
    ]);

    try {
      await postSSE("/api/chat", { message }, (raw) => {
        const ev = raw as ChatEvent;
        if (ev.type === "start") {
          updateLastAgent((msg) => ({ ...msg, traceUrl: ev.trace_url || msg.traceUrl || foundryUrl }));
        }
        if (ev.type === "chunk" && ev.delta) {
          updateLastAgent((msg) => ({ ...msg, text: msg.text + ev.delta }));
        }
        if (ev.type === "thinking" || ev.type === "tool_call" || ev.type === "tool_result") {
          updateLastAgent((msg) => ({ ...msg, reasoning: appendReasoningEvent(msg.reasoning ?? [], ev) }));
        }
        if (ev.type === "done") {
          updateLastAgent((msg) => ({
            ...msg,
            text: msg.text || ev.text || "",
            traceUrl: ev.trace_url || msg.traceUrl || foundryUrl,
            isStreaming: false,
          }));
        }
        if (ev.type === "error") {
          updateLastAgent((msg) => ({
            ...msg,
            text: msg.text || `(error: ${ev.message || "chat failed"})`,
            traceUrl: ev.trace_url || msg.traceUrl || foundryUrl,
            isStreaming: false,
          }));
        }
      });
    } catch (e) {
      updateLastAgent((msg) => ({ ...msg, text: msg.text || `(error: ${String(e)})`, isStreaming: false }));
    } finally {
      setSending(false);
      updateLastAgent((msg) => ({ ...msg, isStreaming: false }));
    }
  }

  return (
    <div>
      <h2>InventoryConcierge</h2>
      <div className="sub" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
        <span>
          The Inventory Concierge agent — grounded in the Databricks operational schema and the
          Azure AI Search policy index. Runs as a Foundry hosted container.
        </span>
        <a className="btn small" href={foundryUrl} target="_blank" rel="noreferrer">
          Open InventoryConcierge in Foundry ↗
        </a>
      </div>

      <RuntimeCard
        runtime="hosted"
        agentName="inventory-concierge-hosted"
        foundryUrl={foundryUrl}
      />

      <div className="panel chat-overview">
        <div className="bold" style={{ marginBottom: 6 }}>How the InventoryConcierge thinks</div>
        <div className="small muted" style={{ marginBottom: 12 }}>
          One agent, three surfaces. Each prompt routes to the right tool — see the reasoning panel after sending
          for the live tool calls and results.
        </div>
        <div className="surface-grid">
          {(Object.keys(SURFACES) as Surface[]).map((key) => {
            const s = SURFACES[key];
            return (
              <div key={key} className="surface-tile" style={{ borderColor: s.color }}>
                <div className="surface-tile-head" style={{ color: s.color }}>
                  <span className="surface-emoji">{s.emoji}</span>
                  <span>{s.label}</span>
                </div>
                <div className="surface-tile-desc">{s.description}</div>
              </div>
            );
          })}
        </div>
      </div>

      <div className="panel chat-story">
        <div className="bold" style={{ marginBottom: 6 }}>Sample analyst walkthrough</div>
        <div className="small muted" style={{ marginBottom: 10 }}>
          Four prompts in order. Each one demonstrates a different tool surface. Click any chip to send.
        </div>
        <ol className="story-list">
          {STORY_PROMPTS.map((p, i) => {
            const s = SURFACES[p.surface];
            return (
              <li key={p.prompt} className="story-item">
                <div className="story-num">{i + 1}</div>
                <div className="story-body">
                  <div className="story-prompt-line">
                    <span className="surface-pill" style={{ borderColor: s.color, color: s.color }}>
                      {s.emoji} {s.label}
                    </span>
                    <button className="story-prompt-btn" onClick={() => send(p.prompt)} disabled={sending}>
                      {p.prompt}
                    </button>
                  </div>
                  <div className="story-caption">{p.caption}</div>
                </div>
              </li>
            );
          })}
        </ol>
      </div>

      <div className="quick-prompts">
        {QUICK_PROMPTS.map((p) => (
          <span key={p} className="chip" onClick={() => send(p)}>
            {p}
          </span>
        ))}
      </div>

      <div className="chat">
        <div className="messages" ref={ref}>
          {msgs.map((m, i) => (
            <div key={i} className={`msg ${m.who}${m.isStreaming ? " streaming" : ""}`}>
              <div className="msg-body">
                <div className="msg-head">
                  <div className="who">{m.who === "user" ? "Operator" : "InventoryConcierge"}</div>
                  {m.who === "agent" && (
                    <a className="trace-link" href={m.traceUrl || foundryUrl} target="_blank" rel="noreferrer">
                      View trace in Foundry portal ↗
                    </a>
                  )}
                </div>
                <div className="bubble">{m.text || (m.who === "agent" && m.isStreaming ? <TypingDots label="Agent is responding" /> : "")}</div>
                {m.who === "agent" && (
                  <ReasoningPanel steps={m.reasoning ?? []} isStreaming={Boolean(m.isStreaming)} defaultExpanded />
                )}
              </div>
            </div>
          ))}
        </div>
        <div className="composer">
          <input
            className="input"
            placeholder="Ask about inventory, IoT alerts, supplier orders, reorder plans…"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                send();
              }
            }}
          />
          <button className="btn" onClick={() => send()} disabled={sending}>
            Send
          </button>
        </div>
      </div>
    </div>
  );
}

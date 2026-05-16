/**
 * AnalyticsPage — AnalyticsAdvisor.
 *
 * The chat surface invokes the **Foundry hosted** (containerized)
 * AnalyticsAdvisor through `/api/analytics/chat`. The
 * container holds the Fabric Data Agent client + AI Search clients with
 * its own per-agent managed identity.
 *
 * Setup is manual (one time): see FABRIC_DATA_AGENT_SETUP.md. If the
 * env vars are unset the page shows a yellow banner pointing the
 * operator at the setup guide.
 */
import { useEffect, useRef, useState } from "react";
import { api, postSSE } from "../api";
import { ReasoningPanel, type ReasoningStep } from "../components/ReasoningPanel";
import { RuntimeCard } from "../components/RuntimeCard";
import { TypingDots } from "../components/TypingDots";

const FOUNDRY_TRACE_URL_FALLBACK = "https://ai.azure.com/";

type StoryPrompt = { prompt: string; caption: string };

const STORY_PROMPTS: StoryPrompt[] = [
  {
    prompt: "What data sources and tables do you have access to? Give me a quick rundown of what I can ask.",
    caption: "Self-discovery: the Fabric Data Agent introspects its connected lakehouse + SQL DB schemas and tells the LLM what's queryable.",
  },
  {
    prompt: "What were the top 5 SKUs by total revenue in the most recent quarter?",
    caption: "Aggregation over the lakehouse historical_sales table — Data Agent translates NL → Spark SQL and ranks the result.",
  },
  {
    prompt: "Which QSR customer grew their revenue share the most over the last 6 months?",
    caption: "Time-series comparison on customer_mix — exercises month-over-month aggregation and ranking.",
  },
  {
    prompt: "Show me the SKUs with the highest year-over-year demand growth and which QSR customers are driving it.",
    caption: "Joins demand_trends back to QSR customer — surfaces growth signal the planner can act on.",
  },
  {
    prompt: "Which SKUs are at the highest risk of a stockout in the next 14 days, and what's their average daily velocity?",
    caption: "Read-through of sku_velocity — risk + velocity together so the Concierge can pre-emptively reorder.",
  },
  {
    prompt: "For our top 10 highest-velocity SKUs, what's the lead time and how does that compare to their stockout risk?",
    caption: "Cross-table reasoning across sku_velocity + historical_sales — the kind of question a category manager actually asks.",
  },
  {
    prompt: "Break down monthly revenue for Burger House over the last 12 months. Where are the spikes and dips?",
    caption: "Customer-specific time series on historical_sales filtered by qsr_customer — narrative pattern.",
  },
  {
    prompt: "Which carriers have the strongest on-time delivery and lowest claims rate?",
    caption: "Multi-source: this one hits the SQL DB (carrier/logistics) attached to the same Data Agent — proof the agent fans across data sources.",
  },
  {
    prompt: "Show me the FSMA + SmartWay coverage across our active carriers, and rank them by claims rate.",
    caption: "Compliance-style query on the carrier SQL DB combined with a ranking — shows the agent composing filter + sort + select.",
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
  fabric_data_agent_configured?: boolean;
};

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

export function AnalyticsPage() {
  // Per-agent Foundry portal URL pulled from /healthz. AnalyticsAdvisor is
  // a ChatAgent that calls a Fabric Data Agent service tool — its closest
  // Foundry portal counterpart is the hosted analytics-advisor-hosted, which is what `/healthz` returns
  // under the `AnalyticsAdvisor` key.
  const [foundryUrl, setFoundryUrl] = useState<string>(FOUNDRY_TRACE_URL_FALLBACK);
  useEffect(() => {
    api
      .health()
      .then((h) => {
        const url = h?.foundry_agent_urls?.["AnalyticsAdvisor"];
        if (url) setFoundryUrl(url);
      })
      .catch(() => {});
  }, []);

  const [msgs, setMsgs] = useState<Msg[]>([
    {
      who: "agent",
      text: "Hi — I'm AnalyticsAdvisor. Ask me an analytics question and I'll route it through the connected Fabric Data Agent. Try the prompts above to see what data is available.",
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
      await postSSE("/api/analytics/chat", { message }, (raw) => {
        const ev = raw as ChatEvent;
        if (ev.type === "start") {
          updateLastAgent((msg) => ({ ...msg, traceUrl: ev.trace_url || msg.traceUrl || foundryUrl }));
        }
        if (ev.type === "chunk" && ev.delta) {
          updateLastAgent((msg) => ({ ...msg, text: msg.text + ev.delta }));
        }
        if (ev.type === "thinking" || ev.type === "tool_call" || ev.type === "tool_result") {
          updateLastAgent((msg) => ({
            ...msg,
            reasoning: [...(msg.reasoning ?? []), stepFromEvent(ev)],
          }));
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
      <h2>AnalyticsAdvisor</h2>
      <div className="sub" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
        <span>
          Natural-language SQL over the Fabric analytics lakehouse, with grounding from the
          Azure AI Search policy index. Runs as a Foundry hosted container.
        </span>
        <a className="btn small" href={foundryUrl} target="_blank" rel="noreferrer">
          Open analytics-advisor-hosted in Foundry ↗
        </a>
      </div>

      <RuntimeCard
        runtime="hosted"
        agentName="analytics-advisor-hosted"
        foundryUrl={foundryUrl}
      />

      <div className="panel chat-overview">
        <div className="bold" style={{ marginBottom: 6 }}>Why a separate agent for analytics?</div>
        <div className="small muted">
          The InventoryConcierge handles operational lookups with hand-authored SQL tools (predictable shape, tight
          latency). For open-ended analytics — historical sales, demand trends, customer mix — we delegate to a
          Fabric Data Agent that already understands the lakehouse semantic layer. Same Agent Framework `ChatAgent`,
          different tool surface.
        </div>
      </div>

      <div className="panel chat-story">
        <div className="bold" style={{ marginBottom: 6 }}>Sample analytics walkthrough</div>
        <div className="small muted" style={{ marginBottom: 10 }}>
          Click any prompt to send. The first 7 hit the analytics lakehouse (historical_sales,
          demand_trends, customer_mix, sku_velocity); the last 2 fan out to the carrier SQL DB —
          same Data Agent, multiple sources.
        </div>
        <ol className="story-list">
          {STORY_PROMPTS.map((p, i) => (
            <li key={p.prompt} className="story-item">
              <div className="story-num">{i + 1}</div>
              <div className="story-body">
                <div className="story-prompt-line">
                  <span className="surface-pill" style={{ borderColor: "#7c4dff", color: "#7c4dff" }}>
                    🧪 Fabric Data Agent
                  </span>
                  <button className="story-prompt-btn" onClick={() => send(p.prompt)} disabled={sending}>
                    {p.prompt}
                  </button>
                </div>
                <div className="story-caption">{p.caption}</div>
              </div>
            </li>
          ))}
        </ol>
      </div>

      <div className="chat">
        <div className="messages" ref={ref}>
          {msgs.map((m, i) => (
            <div key={i} className={`msg ${m.who}${m.isStreaming ? " streaming" : ""}`}>
              <div className="msg-body">
                <div className="msg-head">
                  <div className="who">{m.who === "user" ? "Operator" : "AnalyticsAdvisor"}</div>
                  {m.who === "agent" && (
                    <a className="trace-link" href={m.traceUrl || foundryUrl} target="_blank" rel="noreferrer">
                      View trace in Foundry portal ↗
                    </a>
                  )}
                </div>
                <div className="bubble">{m.text || (m.who === "agent" && m.isStreaming ? <TypingDots label="AnalyticsAdvisor is querying Fabric" /> : "")}</div>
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
            placeholder="Ask a supply-chain analytics question — try carrier scorecards, supplier mix, on-time delivery…"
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

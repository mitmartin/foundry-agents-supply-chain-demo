/**
 * PolicyPage — PolicyAdvisor.
 *
 * Foundry PromptAgent v1 with the built-in Azure AI Search tool. The
 * Foundry runtime handles the search round-trip
 * and returns inline citations. Citations are clickable: chips that point
 * at our local `/api/policy/docs/{file}` endpoint open a side panel with
 * the source markdown; chips with external URLs open in a new tab.
 */
import { useEffect, useRef, useState } from "react";
import { api, postSSE } from "../api";
import { ReasoningPanel, type ReasoningStep } from "../components/ReasoningPanel";
import { RuntimeCard } from "../components/RuntimeCard";
import { TypingDots } from "../components/TypingDots";

type Citation = { title?: string; url?: string; source?: string };
type DocPanel = { title: string; url: string; content?: string; loading?: boolean; error?: string } | null;
type Msg = {
  who: "user" | "agent";
  text: string;
  citations?: Citation[];
  reasoning?: ReasoningStep[];
  traceUrl?: string;
  isStreaming?: boolean;
};

type PolicyEvent = {
  type: string;
  delta?: string;
  text?: string;
  message?: string;
  citations?: Citation[];
  trace_url?: string;
  thread_id?: string;
  run_id?: string;
  run_status?: string;
  source?: string;
};

const FOUNDRY_AGENT_URL_FALLBACK = "https://ai.azure.com/";

type KnowledgeArea = "cold_chain" | "haccp" | "supplier" | "approvals" | "incident" | "sustainability";

type AreaMeta = { label: string; emoji: string; doc: string; color: string; description: string };

const KNOWLEDGE_AREAS: Record<KnowledgeArea, AreaMeta> = {
  cold_chain: {
    label: "Cold chain SOP",
    emoji: "🧊",
    doc: "cold_chain_sop.md",
    color: "#4f9bff",
    description: "Temperature ranges, transit windows, breach response for every Critical Eight SKU.",
  },
  haccp: {
    label: "HACCP plan",
    emoji: "🦠",
    doc: "haccp_plan.md",
    color: "#7c4dff",
    description: "Hazard analysis, critical control points, monitoring & corrective actions across the chain.",
  },
  supplier: {
    label: "Supplier specs",
    emoji: "🤝",
    doc: "supplier_spec_*.md",
    color: "#2ee3a4",
    description: "Per-supplier qualification: protein, bakery, fries, packaging suppliers.",
  },
  approvals: {
    label: "Procurement policy",
    emoji: "💵",
    doc: "procurement_approvals.md",
    color: "#ffb84d",
    description: "Spend thresholds, who approves, how rush orders escalate.",
  },
  incident: {
    label: "Incident & recall",
    emoji: "🚨",
    doc: "recall_procedures.md",
    color: "#ff5c5c",
    description: "Recall categories, customer notification flow, market-quarantine playbook.",
  },
  sustainability: {
    label: "Sustainability",
    emoji: "🌱",
    doc: "sustainability_targets.md",
    color: "#4ecdc4",
    description: "Packaging, food-waste, scope-3 emissions targets the procurement plan must respect.",
  },
};

type StoryPrompt = { prompt: string; area: KnowledgeArea; caption: string };

const STORY_PROMPTS: StoryPrompt[] = [
  {
    prompt: "What's our cold chain SOP for transporting beef patties?",
    area: "cold_chain",
    caption: "Hits the cold chain SOP doc — search returns the temperature range and transit-window rules with citation.",
  },
  {
    prompt: "Summarize our HACCP policy",
    area: "haccp",
    caption: "Routes to the HACCP plan — answer cites critical control points and the corrective-action ladder.",
  },
  {
    prompt: "What are the procurement approval thresholds?",
    area: "approvals",
    caption: "Grounds against procurement policy — explains the HITL gate that drives the Approvals page.",
  },
  {
    prompt: "Summarize our supplier qualification policy",
    area: "supplier",
    caption: "Pulls supplier-spec docs — covers audits, food-safety certs, and onboarding gates.",
  },
];

const QUICK_PROMPTS = [
  "What's our cold chain SOP for transporting beef patties?",
  "What's the maximum allowed temperature variance for frozen storage?",
  "Summarize our supplier qualification policy",
  "What are the procurement approval thresholds?",
  "When does procurement need HITL approval?",
  "Summarize our HACCP policy",
];

function citationLabel(c: Citation): string {
  return c.title || c.source || "Policy";
}

function isPolicyDocUrl(url?: string): url is string {
  return Boolean(url?.startsWith("/api/policy/docs/"));
}

function stepFromEvent(ev: PolicyEvent): ReasoningStep {
  return {
    id: `${Date.now()}-${Math.random().toString(36).slice(2)}`,
    type: ev.type as ReasoningStep["type"],
    text: ev.text || ev.message,
    result: ev.source ? `source=${ev.source}` : undefined,
    call_id: ev.run_id || ev.thread_id,
  };
}

export function PolicyPage() {
  // Per-agent Foundry portal URL pulled from /healthz so the link works for
  // any project (no hardcoded subscription / rg). PolicyAdvisor is a real
  // PromptAgent v1 and shows up in the new portal under the same name.
  const [foundryUrl, setFoundryUrl] = useState<string>(FOUNDRY_AGENT_URL_FALLBACK);
  useEffect(() => {
    api
      .health()
      .then((h) => {
        const url = h?.foundry_agent_urls?.["PolicyAdvisor"];
        if (url) setFoundryUrl(url);
      })
      .catch(() => {});
  }, []);

  const [msgs, setMsgs] = useState<Msg[]>([
    {
      who: "agent",
      text: "Hi — I'm PolicyAdvisor. Ask me about Contoso Logistics policy, SOPs, approval thresholds, HACCP, incident response, or sustainability targets.",
      traceUrl: foundryUrl,
    },
  ]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [docPanel, setDocPanel] = useState<DocPanel>(null);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    ref.current?.scrollTo({ top: ref.current.scrollHeight, behavior: "smooth" });
  }, [msgs]);

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") setDocPanel(null);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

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

  async function openCitation(citation: Citation) {
    const title = citationLabel(citation);
    if (!citation.url) return;
    if (!isPolicyDocUrl(citation.url)) {
      window.open(citation.url, "_blank", "noopener,noreferrer");
      return;
    }

    setDocPanel({ title, url: citation.url, loading: true });
    try {
      const res = await fetch(citation.url);
      if (!res.ok) throw new Error(`${res.status} ${res.statusText}`.trim());
      setDocPanel({ title, url: citation.url, content: await res.text() });
    } catch (e) {
      setDocPanel({ title, url: citation.url, error: String(e) });
    }
  }

  async function send(text?: string) {
    const message = (text ?? input).trim();
    if (!message || sending) return;
    setInput("");
    setSending(true);
    setMsgs((m) => [
      ...m,
      { who: "user", text: message },
      { who: "agent", text: "", citations: [], reasoning: [], traceUrl: foundryUrl, isStreaming: true },
    ]);

    try {
      await postSSE("/api/policy/chat", { message }, (raw) => {
        const ev = raw as PolicyEvent;
        if (ev.type === "start" || ev.type === "trace") {
          updateLastAgent((msg) => ({ ...msg, traceUrl: ev.trace_url || msg.traceUrl || foundryUrl }));
        }
        if (ev.type === "thinking") {
          updateLastAgent((msg) => ({ ...msg, reasoning: [...(msg.reasoning ?? []), stepFromEvent(ev)] }));
        }
        if (ev.type === "chunk" && ev.delta) {
          updateLastAgent((msg) => ({ ...msg, text: msg.text + ev.delta }));
        }
        if (ev.type === "done") {
          updateLastAgent((msg) => ({
            ...msg,
            text: msg.text || ev.text || "",
            citations: ev.citations ?? msg.citations,
            traceUrl: ev.trace_url || msg.traceUrl || foundryUrl,
            reasoning: [
              ...(msg.reasoning ?? []),
              {
                id: `done-${Date.now()}`,
                type: "thinking",
                text: ev.thread_id ? `Foundry thread ${ev.thread_id} completed (${ev.run_status || "done"}).` : "PolicyAdvisor completed.",
                call_id: ev.run_id,
              } as ReasoningStep,
            ],
            isStreaming: false,
          }));
        }
        if (ev.type === "error") {
          updateLastAgent((msg) => ({
            ...msg,
            text: msg.text || `(error: ${ev.message || "policy chat failed"})`,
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
      <h2>PolicyAdvisor</h2>
      <div className="sub" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
        <span>
          Foundry PromptAgent backed by Azure AI Search over Contoso's policy library — grounded answers with
          clickable citations to the source markdown.
        </span>
        <a className="btn small" href={foundryUrl} target="_blank" rel="noreferrer">
          Open PolicyAdvisor in Foundry ↗
        </a>
      </div>

      <RuntimeCard
        runtime="promptagent"
        agentName="PolicyAdvisor"
        foundryUrl={foundryUrl}
      />

      <div className="panel chat-overview">
        <div className="bold" style={{ marginBottom: 6 }}>How PolicyAdvisor grounds its answers</div>
        <div className="small muted" style={{ marginBottom: 12 }}>
          A Foundry PromptAgent backed by an Azure AI Search index over Contoso's policy library. Every answer
          streams inline citations — click any chip to open the exact source markdown in a slideout. Six knowledge
          areas are indexed today:
        </div>
        <div className="surface-grid policy-area-grid">
          {(Object.keys(KNOWLEDGE_AREAS) as KnowledgeArea[]).map((key) => {
            const a = KNOWLEDGE_AREAS[key];
            return (
              <div key={key} className="surface-tile" style={{ borderColor: a.color }}>
                <div className="surface-tile-head" style={{ color: a.color }}>
                  <span className="surface-emoji">{a.emoji}</span>
                  <span>{a.label}</span>
                </div>
                <div className="surface-tile-desc">{a.description}</div>
                <div className="surface-tile-doc"><span className="mono">{a.doc}</span></div>
              </div>
            );
          })}
        </div>
      </div>

      <div className="panel chat-story">
        <div className="bold" style={{ marginBottom: 6 }}>Sample policy walkthrough — four prompts, four knowledge areas</div>
        <div className="small muted" style={{ marginBottom: 10 }}>
          Each prompt routes to a different doc set so the citation slideout shows different source markdown each time.
          Click a prompt to send it.
        </div>
        <ol className="story-list">
          {STORY_PROMPTS.map((p, i) => {
            const a = KNOWLEDGE_AREAS[p.area];
            return (
              <li key={p.prompt} className="story-item">
                <div className="story-num">{i + 1}</div>
                <div className="story-body">
                  <div className="story-prompt-line">
                    <span className="surface-pill" style={{ borderColor: a.color, color: a.color }}>
                      {a.emoji} {a.label}
                    </span>
                    <button
                      type="button"
                      className="story-prompt-btn"
                      disabled={sending}
                      onClick={() => send(p.prompt)}
                    >
                      “{p.prompt}”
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

      <div className="chat policy-chat">
        <div className="messages" ref={ref}>
          {msgs.map((m, i) => (
            <div key={i} className={`msg ${m.who}${m.isStreaming ? " streaming" : ""}`}>
              <div className="msg-body">
                <div className="msg-head">
                  <div className="who">{m.who === "user" ? "Operator" : "PolicyAdvisor"}</div>
                  {m.who === "agent" && (
                    <a className="trace-link" href={m.traceUrl || foundryUrl} target="_blank" rel="noreferrer">
                      Open Foundry agent ↗
                    </a>
                  )}
                </div>
                <div className="bubble">{m.text || (m.who === "agent" && m.isStreaming ? <TypingDots label="Agent is responding" /> : "")}</div>
                {m.who === "agent" && Boolean(m.citations?.length) && (
                  <div className="citation-list">
                    <div className="citation-title">Citations</div>
                    {m.citations!.map((c, idx) => (
                      <div className="citation" key={`${citationLabel(c)}-${idx}`}>
                        <button
                          className="citation-chip"
                          type="button"
                          disabled={!c.url}
                          onClick={() => void openCitation(c)}
                          title={c.url ? `Open ${citationLabel(c)}` : "No document link returned"}
                        >
                          📄 {citationLabel(c)} {c.url ? "↗" : ""}
                        </button>
                        <span className="citation-source">{c.source || (c.url ? "Source document" : "Azure AI Search")}</span>
                      </div>
                    ))}
                  </div>
                )}
                {m.who === "agent" && (
                  <ReasoningPanel steps={m.reasoning ?? []} isStreaming={Boolean(m.isStreaming)} defaultExpanded={false} />
                )}
              </div>
            </div>
          ))}
        </div>
        <div className="composer">
          <input
            className="input"
            placeholder="Ask about cold chain, HACCP, supplier qualification, approvals…"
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

      {docPanel && (
        <>
          <div className="policy-doc-backdrop" onClick={() => setDocPanel(null)} />
          <aside className="policy-doc-panel" aria-label="Policy source document">
            <div className="policy-doc-head">
              <div>
                <div className="policy-doc-title">{docPanel.title}</div>
                <a href={docPanel.url} target="_blank" rel="noreferrer">Open raw markdown ↗</a>
              </div>
              <button className="btn ghost" type="button" onClick={() => setDocPanel(null)}>Close</button>
            </div>
            {docPanel.loading && <div className="policy-doc-content">Loading source document…</div>}
            {docPanel.error && <div className="policy-doc-error">Could not load document: {docPanel.error}</div>}
            {docPanel.content && <pre className="policy-doc-content">{docPanel.content}</pre>}
          </aside>
        </>
      )}
    </div>
  );
}

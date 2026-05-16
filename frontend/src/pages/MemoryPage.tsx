import { useEffect, useMemo, useRef, useState } from "react";
import { postSSE } from "../api";
import { RuntimeCard } from "../components/RuntimeCard";
import { TypingDots } from "../components/TypingDots";

type Msg = { who: "user" | "agent"; text: string };
type Memory = {
  id: string;
  user_id: string;
  ts: number;
  kind: "preference" | "fact" | "query" | "topic" | string;
  content: string;
  score?: number;
};

const USER_ID = "demo-user";

type StoryStep = { phase: "seed" | "recall"; prompt: string; caption: string };

const STORY_STEPS: StoryStep[] = [
  {
    phase: "seed",
    prompt: "I prefer Chicago market reports",
    caption: "Stores a durable preference (kind=preference) — Chicago is the user's primary market.",
  },
  {
    phase: "seed",
    prompt: "I focus on the Critical Eight SKUs",
    caption: "Stores a fact about the user's scope — the agent will narrow future queries to these eight items.",
  },
  {
    phase: "seed",
    prompt: "Give me concise summaries",
    caption: "Stores a stylistic preference — future answers will be terse, no preamble.",
  },
  {
    phase: "recall",
    prompt: "What do you know about me?",
    caption: "Recall: agent retrieves prior memories and summarizes the user's profile back to them.",
  },
  {
    phase: "recall",
    prompt: "Show me my normal report",
    caption: "Recall + apply: pulls the Chicago market preference and Critical Eight scope to shape the report.",
  },
  {
    phase: "recall",
    prompt: "What have we discussed?",
    caption: "Recall: queries the topic/query memory store to remind the user of earlier conversation themes.",
  },
];

const SEED_PROMPTS = STORY_STEPS.map((s) => s.prompt);

const KIND_ORDER = ["preference", "fact", "query", "topic"];

const KIND_DESCRIPTIONS: Record<string, string> = {
  preference: "Durable likes/dislikes — formatting, defaults, what to lead with.",
  fact: "Stable facts about the user — role, scope, responsibilities.",
  query: "Recurring questions worth remembering verbatim.",
  topic: "Themes the user keeps coming back to.",
};

export function MemoryPage() {
  const [msgs, setMsgs] = useState<Msg[]>([
    {
      who: "agent",
      text: "Hi — I'm your PersonalSupplyAssistant. Tell me preferences, responsibilities, or recurring report defaults, then ask what I remember.",
    },
  ]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [memories, setMemories] = useState<Memory[]>([]);
  const [contextCount, setContextCount] = useState(0);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    loadMemories();
  }, []);

  useEffect(() => {
    ref.current?.scrollTo({ top: ref.current.scrollHeight, behavior: "smooth" });
  }, [msgs]);

  const grouped = useMemo(() => {
    const groups: Record<string, Memory[]> = {};
    for (const memory of memories) {
      groups[memory.kind] = groups[memory.kind] || [];
      groups[memory.kind].push(memory);
    }
    return groups;
  }, [memories]);

  async function loadMemories() {
    const res = await fetch(`/api/memory/list?user_id=${encodeURIComponent(USER_ID)}`);
    const data = await res.json();
    setMemories(data.memories || []);
  }

  async function clearMemory() {
    await fetch("/api/memory/clear", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ user_id: USER_ID }),
    });
    setContextCount(0);
    setMemories([]);
    setMsgs([
      { who: "agent", text: "Memory cleared. Seed it again with the example prompts." },
    ]);
  }

  async function send(text?: string) {
    const message = (text ?? input).trim();
    if (!message || sending) return;
    setInput("");
    setSending(true);
    setMsgs((m) => [...m, { who: "user", text: message }, { who: "agent", text: "" }]);

    try {
      await postSSE("/api/memory/chat", { message, user_id: USER_ID }, (ev) => {
        if (ev.type === "memory_context") {
          setContextCount((ev.memories || []).length);
        }
        if (ev.type === "chunk") {
          setMsgs((m) => {
            const copy = [...m];
            copy[copy.length - 1] = {
              who: "agent",
              text: copy[copy.length - 1].text + ev.delta,
            };
            return copy;
          });
        }
        if (ev.type === "memories_updated") {
          loadMemories();
        }
      });
    } catch (e) {
      setMsgs((m) => [...m, { who: "agent", text: `(error: ${String(e)})` }]);
    } finally {
      setSending(false);
      loadMemories();
    }
  }

  return (
    <div>
      <h2>PersonalSupplyAssistant · Long-term memory</h2>
      <div className="sub">
        Agent Framework agent with a SQLite memory store: retrieves relevant memories before each turn, then writes
        new durable facts after the response.
      </div>

      <RuntimeCard
        runtime="in-process"
        title="In-process Agent Framework agent (long-term memory)"
        body="Embedded inside the FastAPI backend so the memory loop (retrieve relevant memories → respond → store new facts) can work directly with the application's own per-user SQLite store — the same store that holds the app's other operational state. Same Foundry chat model and Agent Framework code as a hosted agent; embedding it here lets it share a single source of truth with the rest of the app, scope memories to the signed-in user without an extra round-trip, and persist durable preferences alongside the orders and approvals tables."
      />

      <div className="panel chat-overview">
        <div className="bold" style={{ marginBottom: 6 }}>How long-term memory works</div>
        <div className="small muted" style={{ marginBottom: 12 }}>
          Each turn runs three steps: <span className="bold">retrieve</span> (pull relevant memories scoped to{" "}
          <span className="mono">user_id=maria</span>) → <span className="bold">respond</span> (model gets memory as
          extra context) → <span className="bold">store</span> (durable facts/preferences extracted from the turn land
          in the SQLite memory store on the right). Four memory kinds:
        </div>
        <div className="surface-grid memory-kind-grid">
          {KIND_ORDER.map((kind) => (
            <div key={kind} className={`surface-tile memory-tile-${kind}`}>
              <div className="surface-tile-head">
                <span>{kind}</span>
              </div>
              <div className="surface-tile-desc">{KIND_DESCRIPTIONS[kind]}</div>
            </div>
          ))}
        </div>
      </div>

      <div className="panel chat-story">
        <div className="bold" style={{ marginBottom: 6 }}>Worked walkthrough — seed, then recall</div>
        <div className="small muted" style={{ marginBottom: 10 }}>
          Click prompts 1-3 in order to seed the user profile (watch the right panel fill up), then click prompts 4-6 to
          show the agent recalling and applying what it learned. Use <span className="bold">Clear memory</span> to reset.
        </div>
        <ol className="story-list">
          {STORY_STEPS.map((s, i) => (
            <li key={s.prompt} className="story-item">
              <div className="story-num" style={{ background: s.phase === "seed" ? "#7c4dff" : "#2ee3a4" }}>
                {i + 1}
              </div>
              <div className="story-body">
                <div className="story-prompt-line">
                  <span
                    className="surface-pill"
                    style={{
                      borderColor: s.phase === "seed" ? "#7c4dff" : "#2ee3a4",
                      color: s.phase === "seed" ? "#7c4dff" : "#2ee3a4",
                    }}
                  >
                    {s.phase === "seed" ? "📝 Seed" : "🔍 Recall"}
                  </span>
                  <button type="button" className="story-prompt-btn" disabled={sending} onClick={() => send(s.prompt)}>
                    “{s.prompt}”
                  </button>
                </div>
                <div className="story-caption">{s.caption}</div>
              </div>
            </li>
          ))}
        </ol>
      </div>

      <div className="memory-layout">
        <div className="memory-chat panel">
          <div className="flex between">
            <h3>Conversation</h3>
            <span className="pill subtle">{contextCount} memories injected</span>
          </div>
          <div className="quick-prompts">
            {SEED_PROMPTS.map((p) => (
              <span key={p} className="chip" onClick={() => send(p)}>
                {p}
              </span>
            ))}
          </div>

          <div className="chat memory-chat-box">
            <div className="messages" ref={ref}>
              {msgs.map((m, i) => (
                <div key={i} className={`msg ${m.who}`}>
                  <div>
                    <div className="who">
                      {m.who === "user" ? "Operator" : "PersonalSupplyAssistant"}
                    </div>
                    <div className="bubble">{m.text || (m.who === "agent" && sending ? <TypingDots label="Agent is responding" /> : "")}</div>
                  </div>
                </div>
              ))}
            </div>
            <div className="composer">
              <input
                className="input"
                placeholder="Tell me a preference, then ask what I remember…"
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

        <div className="memory-panel panel">
          <div className="flex between">
            <h3>Stored memory</h3>
            <button className="btn danger" onClick={clearMemory}>Clear memory</button>
          </div>
          <div className="memory-stats">
            <div><span className="value">{memories.length}</span><span className="label">total</span></div>
            <div><span className="value">{grouped.preference?.length || 0}</span><span className="label">prefs</span></div>
            <div><span className="value">{grouped.fact?.length || 0}</span><span className="label">facts</span></div>
          </div>

          {memories.length === 0 ? (
            <div className="empty-memory">No memories yet. Click the first three seed prompts, then ask “What do you know about me?”</div>
          ) : (
            KIND_ORDER.filter((kind) => grouped[kind]?.length).map((kind) => (
              <div key={kind} className="memory-group">
                <div className="memory-kind">{kind}</div>
                {grouped[kind].slice(0, 12).map((memory) => (
                  <div key={memory.id} className={`memory-card ${memory.kind}`}>
                    <div className="memory-content">{memory.content}</div>
                    <div className="memory-meta">
                      {new Date(memory.ts * 1000).toLocaleString()}
                      {memory.score != null ? ` · score ${memory.score}` : ""}
                    </div>
                  </div>
                ))}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  );
}

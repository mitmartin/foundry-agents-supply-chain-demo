import { useRef, useState } from "react";
import { api, fmtUsd, postSSE } from "../api";
import { RuntimeCard } from "../components/RuntimeCard";

type AgentSpec = {
  name: string;
  role: string;
  description: string;
  runningHint: string;
};

const AGENTS: AgentSpec[] = [
  {
    name: "InventoryAnalyst",
    role: "Reads stock & IoT bin signals",
    description:
      "Pulls latest inventory_history from the Databricks operational schema, correlates recent IoT bin-weight alerts, and produces a per-location shortfall list with severity.",
    runningHint: "Querying Databricks inventory + IoT readings…",
  },
  {
    name: "DemandForecaster",
    role: "Projects 7-day demand",
    description:
      "Consumes the shortfall list, queries demand_forecast for each affected location/SKU, and adds 7-day projected units plus a safety-stock gap calculation.",
    runningHint: "Forecasting next 7 days of demand for affected SKUs…",
  },
  {
    name: "ProcurementPlanner",
    role: "Builds the reorder plan",
    description:
      "Turns demand-adjusted shortfalls into a JSON reorder plan — cases per SKU, supplier, ETA, total spend — and routes it for HITL approval if it crosses the policy threshold.",
    runningHint: "Building reorder plan and checking approval policy…",
  },
];
const AGENT_NAMES = AGENTS.map((a) => a.name);

type AgentState = {
  status: "idle" | "running" | "done";
  output: string;
};

export function WorkflowPage() {
  const [prompt, setPrompt] = useState(
    "Build a reorder plan for the Chicago Burger House market for the next 7 days. Cover every store with a shortfall."
  );
  const [agents, setAgents] = useState<Record<string, AgentState>>(() =>
    Object.fromEntries(AGENT_NAMES.map((n) => [n, { status: "idle", output: "" }]))
  );
  const [running, setRunning] = useState(false);
  const [plan, setPlan] = useState<any | null>(null);
  const [hitlId, setHitlId] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  function reset() {
    setAgents(Object.fromEntries(AGENT_NAMES.map((n) => [n, { status: "idle", output: "" }])));
    setPlan(null);
    setHitlId(null);
  }

  async function run() {
    if (running) return;
    reset();
    setRunning(true);
    abortRef.current = new AbortController();
    try {
      await postSSE(
        "/api/workflows/reorder",
        { prompt, triggered_by: "chat" },
        (ev) => {
          if (ev.type === "agent_start") {
            setAgents((a) => ({ ...a, [ev.agent]: { status: "running", output: "" } }));
          } else if (ev.type === "agent_chunk") {
            setAgents((a) => ({
              ...a,
              [ev.agent]: { status: "running", output: (a[ev.agent]?.output ?? "") + ev.delta },
            }));
          } else if (ev.type === "agent_done") {
            setAgents((a) => ({ ...a, [ev.agent]: { status: "done", output: ev.output } }));
          } else if (ev.type === "hitl_required") {
            setPlan(ev.plan);
            setHitlId(ev.approval_id);
          } else if (ev.type === "auto_approved") {
            setPlan(ev.plan);
          }
        },
        abortRef.current.signal
      );
    } catch (e) {
      console.error(e);
    } finally {
      setRunning(false);
    }
  }

  async function decide(action: "approve" | "reject") {
    if (!hitlId) return;
    await api.decide(hitlId, action, "Procurement reviewer");
    setHitlId(null);
  }

  return (
    <div>
      <h2>Reorder workflow</h2>
      <div className="sub">
        Microsoft Agent Framework — InventoryAnalyst → DemandForecaster → ProcurementPlanner — streamed live
      </div>

      <RuntimeCard
        runtime="in-process"
        title="In-process Agent Framework workflow (multi-agent + HITL)"
        body="Embedded inside the FastAPI backend as an Agent Framework WorkflowBuilder graph. Three sub-agents hand off in sequence (Inventory → Forecast → Plan), the workflow streams per-agent events back to the React client over the same SSE connection you see below, and when a plan exceeds the policy threshold it routes through the app's own HITL approval queue. We chose in-process here so the workflow can share the FastAPI request context, the application DB session, and the approvals + supplier-orders code path — letting it pause mid-flow on a human decision and then resume into the same ordering logic the rest of the app uses. The InventoryConcierge chat dispatches this same workflow when a user asks to build a reorder plan. Same Foundry chat models back each sub-agent."
      />

      <div className="panel workflow-overview">
        <div className="bold" style={{ marginBottom: 6 }}>How this workflow runs</div>
        <div className="small muted" style={{ marginBottom: 12 }}>
          Three Agent Framework agents handed off in sequence. Each step's output becomes the next step's input.
          The final plan triggers a human-in-the-loop approval if it exceeds the policy threshold.
        </div>
        <div className="workflow-steps">
          {AGENTS.map((a, i) => (
            <div key={a.name} className="workflow-step">
              <div className="workflow-step-num">{i + 1}</div>
              <div className="workflow-step-body">
                <div className="workflow-step-name">{a.name}</div>
                <div className="workflow-step-role">{a.role}</div>
                <div className="workflow-step-desc">{a.description}</div>
              </div>
              {i < AGENTS.length - 1 && <div className="workflow-step-arrow">→</div>}
            </div>
          ))}
        </div>
      </div>

      <div className="flex gap-sm" style={{ marginBottom: 12 }}>
        <input
          className="input"
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          disabled={running}
        />
        <button className="btn" onClick={run} disabled={running}>
          {running ? "Running…" : "Run workflow"}
        </button>
      </div>

      <div className="swimlane">
        {AGENTS.map((spec) => {
          const s = agents[spec.name];
          return (
            <div key={spec.name} className={`agent-card ${s.status}`}>
              <div className="head">
                <div className="name">{spec.name}</div>
                {s.status === "running" && <div className="pulse" />}
                {s.status === "done" && <span className="tag ok">DONE</span>}
                {s.status === "idle" && <span className="tag pending">IDLE</span>}
              </div>
              <div className="agent-card-role">{spec.role}</div>
              {s.status === "running" && !s.output && (
                <div className="agent-card-hint">{spec.runningHint}</div>
              )}
              <div className="body">{s.output || (s.status === "idle" ? spec.description : "—")}</div>
            </div>
          );
        })}
      </div>

      {plan && (
        <div className="panel">
          <div className="flex between">
            <div>
              <div className="bold">
                Plan {plan.plan_id} · {fmtUsd(plan.total_usd)} · {plan.lines?.length ?? 0} lines
              </div>
              <div className="small muted">{plan.approval_reason ?? ""}</div>
            </div>
            {hitlId && (
              <div className="flex gap-sm">
                <span className="tag pending">HITL required</span>
                <button className="btn" onClick={() => decide("approve")}>
                  ✓ Approve
                </button>
                <button className="btn danger" onClick={() => decide("reject")}>
                  ✕ Reject
                </button>
              </div>
            )}
          </div>
          <pre className="json">{JSON.stringify(plan, null, 2)}</pre>
        </div>
      )}
    </div>
  );
}

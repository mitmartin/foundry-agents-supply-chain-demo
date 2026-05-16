/**
 * AgentsPage — unified Foundry control-plane view.
 *
 * One page that shows everything an operator (or customer audience) needs to
 * understand the agent estate behind this demo:
 *
 *   1. KPI strip — Foundry endpoint, model, HITL threshold, live integrations.
 *   2. Agent catalog (`/api/agents/status`) — one row per logical agent
 *      with its runtime, pattern, where it's used in the UI, and a Foundry
 *      portal deep link.
 *   3. Foundry hosted-agent operational status (`/api/hosted/agents`) — for
 *      the containerized agents only: live version, image short-tag, per-agent
 *      managed identity object IDs, status pill. This is the "control plane"
 *      story — the same view a Foundry SRE would have for these agents.
 *   4. Trigger surfaces / Data surfaces — how requests reach the agents.
 *   5. Foundry portal nav — quick jumps into the new portal.
 *
 * The previous standalone `/hosted` page was removed; chat with the hosted
 * agents now happens on `/chat` and `/analytics`. This page is the operational
 * lens.
 */
import { useEffect, useState } from "react";
import { api } from "../api";

type AgentRow = {
  name: string;
  agent_name?: string;
  kind: string;
  pattern?: string;
  tools?: string[];
  model?: string;
  used_by?: string[];
  runtime_note?: string;
  foundry_url?: string;
  configured?: boolean;
  fabric_data_agent_configured?: boolean;
  nodes?: string[];
};

type HostedAgentRow = {
  name: string;
  title: string;
  pattern: string;
  blurb: string;
  configured?: boolean;
  status?: string;
  version?: string | number;
  image_short?: string;
  instance_principal_id?: string;
  blueprint_principal_id?: string;
  error?: string;
  foundry_url?: string;
};

function StatusPill({ a }: { a: HostedAgentRow }) {
  if (a.error) {
    return (
      <span className="surface-pill" style={{ borderColor: "#ff7676", color: "#ff7676" }}>
        not deployed
      </span>
    );
  }
  const ok = (a.status || "").toLowerCase() === "active";
  const color = ok ? "#2ee3a4" : "#ffb84d";
  return (
    <span className="surface-pill" style={{ borderColor: color, color }}>
      {ok ? "✓ active" : a.status || "unknown"} · v{a.version ?? "?"}
    </span>
  );
}

function RuntimeChip({ kind }: { kind: string }) {
  const k = kind.toLowerCase();
  let color = "#6b7280";
  let label = kind;
  if (k.includes("hosted")) {
    color = "#4f9bff";
    label = "📦 hosted container";
  } else if (k.includes("promptagent")) {
    color = "#a76ef0";
    label = "🧠 PromptAgent";
  } else if (k.includes("workflow")) {
    color = "#ffb84d";
    label = "⚙️ in-process workflow";
  } else if (k.includes("in-process")) {
    color = "#ffb84d";
    label = "⚙️ in-process";
  }
  return (
    <span className="surface-pill" style={{ borderColor: color, color }}>
      {label}
    </span>
  );
}

export function AgentsPage() {
  const [agents, setAgents] = useState<AgentRow[]>([]);
  const [hosted, setHosted] = useState<HostedAgentRow[]>([]);
  const [health, setHealth] = useState<any | null>(null);

  async function refresh() {
    try {
      const [a, h] = await Promise.all([api.agentsStatus(), api.health()]);
      setAgents(a.agents || []);
      setHealth(h);
    } catch {}
    try {
      const r = await fetch("/api/hosted/agents").then((r) => r.json());
      setHosted(r.agents || []);
    } catch {}
  }

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 15000);
    return () => clearInterval(t);
  }, []);

  return (
    <div>
      <h2>Foundry agents — control plane</h2>
      <div className="sub">
        Every agent backing this demo, the runtime that hosts it, where it's invoked from in the UI,
        and live operational status from the Foundry data plane.
      </div>

      <div className="kpi-row">
        <div className="kpi">
          <div className="label">Foundry endpoint</div>
          <div className="value mono small" style={{ fontSize: 12, marginTop: 8 }}>
            {health?.foundry_endpoint?.replace("https://", "") || "—"}
          </div>
        </div>
        <div className="kpi">
          <div className="label">Model</div>
          <div className="value">{health?.foundry_model ?? "—"}</div>
        </div>
        <div className="kpi">
          <div className="label">HITL threshold</div>
          <div className="value">${(health?.hitl_threshold_usd ?? 0).toLocaleString()}</div>
        </div>
        <div className="kpi">
          <div className="label">Live integrations</div>
          <div className="value small" style={{ fontSize: 13 }}>
            {[
              ["Databricks", health?.databricks_live],
              ["FabricDataAgent", health?.fabric_data_agent_configured],
              ["AISearch", health?.ai_search_live],
              ["EventGrid", health?.event_grid_live],
            ]
              .map(([k, v]) => `${k}:${v ? "✓" : "·"}`)
              .join(" ")}
          </div>
        </div>
      </div>

      <div className="panel">
        <h3 style={{ marginTop: 0 }}>Agent catalog</h3>
        <div className="small muted" style={{ marginBottom: 10 }}>
          One row per logical agent. The chat surfaces (Inventory chat, Analytics chat, Policy advisor) all
          point at the same agents listed below — no hidden duplicates.
        </div>
        <table className="table">
          <thead>
            <tr>
              <th>Logical name</th>
              <th>Runtime</th>
              <th>Capability</th>
              <th>Used by</th>
              <th>Foundry</th>
            </tr>
          </thead>
          <tbody>
            {agents.map((a) => (
              <tr key={a.name}>
                <td>
                  <div className="bold">{a.name}</div>
                  {a.agent_name && (
                    <div className="small mono muted" style={{ fontSize: 11 }}>
                      {a.agent_name}
                    </div>
                  )}
                  {a.runtime_note && (
                    <div className="small muted" style={{ marginTop: 4, fontStyle: "italic" }}>
                      {a.runtime_note}
                    </div>
                  )}
                </td>
                <td>
                  <RuntimeChip kind={a.kind} />
                  <div className="small muted" style={{ marginTop: 4, fontSize: 11 }}>
                    {a.kind}
                  </div>
                </td>
                <td className="small muted">{a.pattern || "—"}</td>
                <td className="small">
                  {(a.used_by || []).map((u) => (
                    <div key={u}>{u}</div>
                  ))}
                </td>
                <td>
                  {a.foundry_url ? (
                    <a className="trace-link" href={a.foundry_url} target="_blank" rel="noreferrer">
                      Open ↗
                    </a>
                  ) : (
                    <span className="small muted">in-process only</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="panel">
        <h3 style={{ marginTop: 0 }}>Foundry hosted-agent runtime status</h3>
        <div className="small muted" style={{ marginBottom: 10 }}>
          Live state of each containerized agent registered with the Foundry project. This is the
          operator's view — same data the Foundry portal Agents pane shows. Refreshes every 15s.
        </div>
        <div className="surface-grid">
          {hosted.map((a) => (
            <div key={a.name} className="surface-tile" style={{ opacity: a.error ? 0.6 : 1 }}>
              <div className="surface-tile-head">
                <span className="surface-emoji">📦</span>
                <span>{a.title}</span>
                <span style={{ flex: 1 }} />
                <StatusPill a={a} />
              </div>
              <div className="surface-tile-desc">{a.blurb}</div>
              <div className="small mono muted" style={{ marginTop: 8, fontSize: 11, wordBreak: "break-all" }}>
                {a.image_short ? (
                  <>image: {a.image_short}</>
                ) : a.error ? (
                  a.error
                ) : (
                  ""
                )}
              </div>
              {a.instance_principal_id && (
                <div className="small mono muted" style={{ fontSize: 11 }}>
                  MI: {a.instance_principal_id.slice(0, 8)}…
                </div>
              )}
              {a.foundry_url && (
                <div style={{ marginTop: 8 }}>
                  <a
                    className="trace-link small"
                    href={a.foundry_url}
                    target="_blank"
                    rel="noreferrer"
                  >
                    Open in Foundry ↗
                  </a>
                </div>
              )}
            </div>
          ))}
          {hosted.length === 0 && (
            <div className="surface-tile">
              <div className="surface-tile-desc small muted">Loading hosted-agent status…</div>
            </div>
          )}
        </div>
      </div>

      <div className="panel">
        <h3>Trigger surfaces</h3>
        <table className="table">
          <tbody>
            <tr>
              <td className="bold">💬 Chat (Foundry hosted)</td>
              <td>Operator asks the InventoryConcierge or AnalyticsAdvisor</td>
              <td className="small muted">
                React chat → FastAPI <span className="mono">/api/chat</span> or{" "}
                <span className="mono">/api/analytics/chat</span> → proxy → Foundry data plane → container
              </td>
            </tr>
            <tr>
              <td className="bold">🧠 Chat (Foundry PromptAgent)</td>
              <td>Operator asks the PolicyAdvisor</td>
              <td className="small muted">
                React chat → FastAPI <span className="mono">/api/policy/chat</span> → AIProjectClient → Foundry
                PromptAgent run + AI Search citations
              </td>
            </tr>
            <tr>
              <td className="bold">⚙️ Workflow (in-process + HITL)</td>
              <td>Reorder workflow with multi-agent handoff and human approval</td>
              <td className="small muted">
                React workflow → FastAPI <span className="mono">/api/workflows/reorder</span> →
                WorkflowBuilder graph (3 sub-agents) → HITL gate
              </td>
            </tr>
            <tr>
              <td className="bold">⚡ IoT / Event Grid</td>
              <td>Auto-trigger when bin weight drops below safety stock</td>
              <td className="small muted">
                IoT sim → Event Grid → Logic App → <span className="mono">/api/events/iot</span> →
                same workflow as above
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div className="panel">
        <h3>Data &amp; knowledge surfaces</h3>
        <table className="table">
          <tbody>
            <tr>
              <td className="bold">📊 Databricks (operational)</td>
              <td>Live inventory, IoT, supplier orders, demand forecast</td>
              <td className="small muted">Databricks SQL Statements REST API · DuckDB fallback when unset</td>
            </tr>
            <tr>
              <td className="bold">🧪 Fabric Data Agent (analytics)</td>
              <td>Historical sales, demand trends, customer mix, SKU velocity</td>
              <td className="small muted">Microsoft Fabric Data Agent over a Lakehouse · NL SQL via REST</td>
            </tr>
            <tr>
              <td className="bold">📚 Azure AI Search (policy)</td>
              <td>Cold-chain SOPs, HACCP, supplier specs, approval thresholds</td>
              <td className="small muted">
                Index <span className="mono">{health?.policy_search_index_name ?? "contoso-policies"}</span> over
                the markdown in <span className="mono">knowledge/</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <div className="panel">
        <h3>Foundry portal</h3>
        <div className="small muted" style={{ marginBottom: 8 }}>
          Every agent above lives in the new Foundry portal at <span className="mono">ai.azure.com</span>.
          Use the per-agent links above to jump to a specific agent, or use the project-wide entry points below.
        </div>
        <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
          <a className="btn" href={health?.foundry_portal_url || "https://ai.azure.com/"} target="_blank" rel="noreferrer">
            Open project ↗
          </a>
          <a className="btn" href={health?.foundry_agents_url || "https://ai.azure.com/"} target="_blank" rel="noreferrer">
            Agents ↗
          </a>
          <a className="btn" href={health?.foundry_evaluations_url || "https://ai.azure.com/"} target="_blank" rel="noreferrer">
            Evaluations ↗
          </a>
          <a className="btn" href={health?.foundry_traces_url || "https://ai.azure.com/"} target="_blank" rel="noreferrer">
            Traces ↗
          </a>
          <a className="btn" href={health?.foundry_models_url || "https://ai.azure.com/"} target="_blank" rel="noreferrer">
            Models ↗
          </a>
        </div>
      </div>
    </div>
  );
}

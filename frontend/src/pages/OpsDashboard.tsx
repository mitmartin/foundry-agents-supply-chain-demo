/**
 * OpsDashboard — landing page.
 *
 * Shows the live operational state (Critical Eight inventory, IoT alerts,
 * open PO value) plus a tour of every agent in the reference architecture.
 *
 * The data on this page comes from the same Databricks operational schema
 * the InventoryConcierge agent reads — the Ops dashboard is just a hand-coded
 * view; the agents use the same tables programmatically.
 */
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, fmtNum, fmtTs, fmtUsd, InventorySnapshot, IoTAlert } from "../api";

const MARKETS = [
  { label: "Chicago", scope: "LOC-CHI-" },
  { label: "Detroit", scope: "LOC-DET-" },
  { label: "Indianapolis", scope: "LOC-IND-" },
  { label: "All markets", scope: "ALL" },
];

const APP_MODULES: Array<{ to: string; emoji: string; title: string; desc: string }> = [
  {
    to: "/chat",
    emoji: "💬",
    title: "InventoryConcierge",
    desc: "Foundry hosted container — chat-triggered ChatAgent grounded in the Databricks operational schema and an Azure AI Search policy index. Can also dispatch the in-process SupplyOpsRouter workflow when a user asks to build a reorder plan, then surface the resulting plan and HITL approval link inline.",
  },
  {
    to: "/analytics",
    emoji: "🧪",
    title: "AnalyticsAdvisor",
    desc: "Foundry hosted container — ChatAgent that delegates analytics questions (historical sales, demand trends, customer mix) to a Microsoft Fabric Data Agent.",
  },
  {
    to: "/policy",
    emoji: "📚",
    title: "PolicyAdvisor",
    desc: "Foundry PromptAgent + built-in AI Search tool over cold-chain SOPs, HACCP, supplier specs, approval thresholds.",
  },
  {
    to: "/workflow",
    emoji: "🔁",
    title: "Reorder workflow",
    desc: "Multi-agent in-process flow embedded directly in the FastAPI backend so it can stream per-agent events to React, share the app's DB session, and route plans through the app's own HITL queue. IoT alerts → InventoryAnalyst → DemandForecaster → ProcurementPlanner → human approval gate.",
  },
  {
    to: "/memory",
    emoji: "🧠",
    title: "PersonalSupplyAssistant",
    desc: "In-process ChatAgent that works directly with the backend's per-user memory store — durable preferences, facts, and recurring report defaults persisted in SQLite alongside the rest of the app's state.",
  },
  {
    to: "/approvals",
    emoji: "✅",
    title: "Approvals (HITL)",
    desc: "Reviewers approve plans the workflow flagged for human approval. Approve here → POs go out to suppliers automatically.",
  },
];

export function OpsDashboard() {
  const [scope, setScope] = useState("LOC-CHI-");
  const [snap, setSnap] = useState<InventorySnapshot | null>(null);
  const [alerts, setAlerts] = useState<IoTAlert[]>([]);
  const [orders, setOrders] = useState<any | null>(null);
  const [busy, setBusy] = useState(false);
  // Track first-load state per data source. While `*Loaded` is false we
  // render spinners instead of a literal "0" so the operator can tell
  // "still loading" apart from "everything is healthy / nothing happening".
  const [snapLoaded, setSnapLoaded] = useState(false);
  const [alertsLoaded, setAlertsLoaded] = useState(false);
  const [ordersLoaded, setOrdersLoaded] = useState(false);

  async function refresh() {
    // Fire the three calls in parallel and flip each `*Loaded` flag the
    // moment its own response lands so the card stops spinning even if a
    // sibling call is still in flight.
    api
      .inventory(scope, "CRITICAL_EIGHT")
      .then((s) => setSnap(s))
      .catch(() => {})
      .finally(() => setSnapLoaded(true));
    api
      .iotAlerts(20)
      .then((a) => setAlerts(a.alerts))
      .catch(() => {})
      .finally(() => setAlertsLoaded(true));
    api
      .orders()
      .then((o) => setOrders(o))
      .catch(() => {})
      .finally(() => setOrdersLoaded(true));
  }

  useEffect(() => {
    // Switching markets is a fresh load — reset the spinners so the user
    // sees the new market spin up (rather than the previous market's stale
    // numbers flicker).
    setSnap(null);
    setSnapLoaded(false);
    refresh();
    const t = setInterval(refresh, 4000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope]);

  async function fireIot() {
    setBusy(true);
    try {
      await api.simulateIot();
    } finally {
      setBusy(false);
    }
  }

  const critical = snap?.rows.filter((r) => r.status === "CRITICAL") ?? [];
  const low = snap?.rows.filter((r) => r.status === "LOW") ?? [];
  const ok = snap?.rows.filter((r) => r.status === "OK") ?? [];
  const openOrderValue = orders?.open_value_usd ?? 0;
  const Spinner = () => <span className="spinner" aria-label="loading" role="status" />;

  return (
    <div>
      <h2>Operations dashboard</h2>
      <div className="sub">Live inventory across the Contoso Logistics QSR network · Critical Eight SKUs</div>

      <div className="panel app-summary">
        <div className="app-summary-head">
          <div>
            <div className="app-summary-eyebrow">Reference architecture</div>
            <div className="app-summary-title">Contoso Logistics — AI-native supply operations on Foundry</div>
          </div>
          <span className="pill subtle">Foundry agents reference</span>
        </div>
        <p className="app-summary-lede">
          Contoso Logistics manages inventory and IoT for QSR customers like <span className="bold">Burger House</span> across
          dozens of distribution centers in <span className="bold">Chicago</span>, <span className="bold">Detroit</span>, and{" "}
          <span className="bold">Indianapolis</span>. Trucks and warehouses belong to partners — Contoso owns the supply
          signal, the supplier relationships, and the reorder decisions.
        </p>
        <div className="app-summary-grid">
          <div className="app-summary-block">
            <div className="app-summary-block-title">📦 The Critical Eight SKUs</div>
            <div className="app-summary-block-text">
              The eight high-velocity items every Burger House DC must keep stocked: beef patties, chicken patties, brioche
              buns, sesame buns, fries, paper cups, napkins, and ketchup packets. Stockouts on any of these halt service.
            </div>
          </div>
          <div className="app-summary-block">
            <div className="app-summary-block-title">🏭 The data plane</div>
            <div className="app-summary-block-text">
              Operational data (inventory, IoT bin weights, demand forecast, supplier orders) lives in{" "}
              <span className="bold">Azure Databricks</span> and is read directly via the Databricks SQL Statements API.
              Analytics data (historical sales, demand trends, customer mix) lives in a{" "}
              <span className="bold">Microsoft Fabric Lakehouse</span> queried through a{" "}
              <span className="bold">Fabric Data Agent</span>.
            </div>
          </div>
          <div className="app-summary-block">
            <div className="app-summary-block-title">🤖 The agent fleet</div>
            <div className="app-summary-block-text">
              Five Foundry / Agent Framework agents triggered by chat, IoT events, and schedules — with HITL on anything
              that spends real money. InventoryConcierge and AnalyticsAdvisor are the two chat surfaces; PolicyAdvisor
              grounds policy questions; SupplyOpsRouter orchestrates reorders. Click any module below to jump in.
            </div>
          </div>
          <div className="app-summary-block">
            <div className="app-summary-block-title">⚙️ Hosted in Foundry vs. in-process</div>
            <div className="app-summary-block-text">
              Most agents in this demo run as <span className="bold">Foundry hosted containers</span> or{" "}
              <span className="bold">PromptAgents</span> — Foundry owns scale, identity, traces, and versioning.
              A subset (the reorder workflow and the personal memory assistant) is{" "}
              <span className="bold">embedded in-process</span> inside the FastAPI backend so it can work directly with
              application code: share request state and the app DB session, route plans through the app's own HITL
              queue, stream rich per-step events over the same client connection, and call straight into the
              ordering and approvals APIs. The hosted InventoryConcierge can <span className="bold">dispatch the
              in-process SupplyOpsRouter</span> when a user asks for a reorder plan — best of both worlds in one
              conversation.
            </div>
          </div>
        </div>
        <div className="app-modules">
          {APP_MODULES.map((m) => (
            <Link key={m.to} to={m.to} className="app-module">
              <div className="app-module-head">
                <span className="app-module-emoji">{m.emoji}</span>
                <span className="app-module-title">{m.title}</span>
              </div>
              <div className="app-module-desc">{m.desc}</div>
            </Link>
          ))}
        </div>
      </div>

      <div className="flex between" style={{ marginBottom: 12 }}>
        <div className="flex gap-sm">
          {MARKETS.map((m) => (
            <button
              key={m.scope}
              className={`btn ${scope === m.scope ? "" : "subtle"}`}
              onClick={() => setScope(m.scope)}
            >
              {m.label}
            </button>
          ))}
        </div>
        <button className="btn ghost" onClick={fireIot} disabled={busy}>
          ⚡ Simulate IoT low-stock alert
        </button>
      </div>

      <div className="kpi-row">
        <div className="kpi">
          <div className="label">Locations tracked</div>
          <div className="value">{snapLoaded ? snap?.row_count ?? 0 : <Spinner />}</div>
        </div>
        <div className="kpi">
          <div className="label">Critical</div>
          <div className="value bad">{snapLoaded ? snap?.critical ?? 0 : <Spinner />}</div>
        </div>
        <div className="kpi">
          <div className="label">Low</div>
          <div className="value warn">{snapLoaded ? snap?.low ?? 0 : <Spinner />}</div>
        </div>
        <div className="kpi">
          <div className="label">Open PO value (30d)</div>
          <div className="value good">{ordersLoaded ? fmtUsd(openOrderValue) : <Spinner />}</div>
        </div>
      </div>

      {alertsLoaded && alerts.length > 0 && (
        <div className="banner warn">
          <div className="bold">⚡ IoT bin-weight alerts ({alerts.length})</div>
          <div className="small muted">
            Latest: <span className="mono">{alerts[0].location_id}</span> ·{" "}
            <span className="mono">{alerts[0].sku_id}</span> · {alerts[0].note ?? "below safety"}
          </div>
        </div>
      )}

      <div className="panel">
        <h3>
          {snapLoaded ? (
            <>Inventory hotspots — Critical ({critical.length}) / Low ({low.length}) / OK ({ok.length})</>
          ) : (
            <>Inventory hotspots — <Spinner /> <span className="small muted">loading…</span></>
          )}
        </h3>
        <table className="table">
          <thead>
            <tr>
              <th>Location</th>
              <th>SKU</th>
              <th className="right">On-hand</th>
              <th className="right">Safety stock</th>
              <th className="right">% of safety</th>
              <th>Supplier</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {!snapLoaded && (
              <tr>
                <td colSpan={7} className="loading-row">
                  <Spinner /> Querying Databricks for the latest snapshot…
                </td>
              </tr>
            )}
            {snapLoaded &&
              [...critical, ...low, ...ok.slice(0, 10)].map((r, i) => (
                <tr key={i}>
                  <td>
                    <div className="bold">{r.location_id}</div>
                    <div className="small muted">{r.location_name}</div>
                  </td>
                  <td>
                    <div className="mono">{r.sku_id}</div>
                    <div className="small muted">{r.sku_name}</div>
                  </td>
                  <td className="right mono">{fmtNum(r.on_hand_units)}</td>
                  <td className="right mono">{fmtNum(r.safety_stock_units)}</td>
                  <td className="right mono">
                    {((r.on_hand_units / Math.max(r.safety_stock_units, 1)) * 100).toFixed(0)}%
                  </td>
                  <td>{r.supplier ?? "—"}</td>
                  <td>
                    <span className={`tag ${r.status.toLowerCase()}`}>{r.status}</span>
                  </td>
                </tr>
              ))}
            {snapLoaded && snap && snap.row_count === 0 && (
              <tr>
                <td colSpan={7} className="muted">
                  No data yet — run <span className="mono">python data\load_to_local_duckdb.py</span> (local)
                  or <span className="mono">python data\load_to_databricks.py</span> (Databricks).
                </td>
              </tr>
            )}
          </tbody>
        </table>
        <div className="small muted" style={{ marginTop: 8 }}>
          Source: Databricks SQL warehouse (or local DuckDB fallback) ·
          last as_of: <span className="mono">{snap?.as_of ?? (snapLoaded ? "—" : "loading…")}</span>
        </div>
      </div>

      <div className="panel">
        <h3>Recent IoT alerts</h3>
        {!alertsLoaded && (
          <div className="loading-row">
            <Spinner /> Loading IoT bin-weight alerts…
          </div>
        )}
        {alertsLoaded && alerts.length === 0 && <div className="muted small">No alerts in the last hour.</div>}
        {alertsLoaded && alerts.length > 0 && (
          <table className="table">
            <tbody>
              {alerts.map((a, i) => (
                <tr key={i}>
                  <td className="mono small">{fmtTs(a.ts)}</td>
                  <td className="mono">{a.location_id}</td>
                  <td className="mono">{a.sku_id}</td>
                  <td>
                    <span className="tag low">{a.severity ?? "LOW"}</span>
                  </td>
                  <td className="small muted">{a.note ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

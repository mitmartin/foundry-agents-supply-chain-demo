/**
 * ApprovalsPage — human-in-the-loop gate for reorder plans.
 *
 * The reorder workflow flips `requires_human_approval=true` on plans that
 * exceed the procurement threshold. Those plans land in this queue. A
 * human reviewer approves or rejects; on approve the backend places the
 * supplier orders.
 */
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, Approval, fmtTs, fmtUsd } from "../api";

const APPROVAL_FLOW: Array<{ emoji: string; title: string; desc: string }> = [
  {
    emoji: "🔁",
    title: "1. Workflow proposes",
    desc: "SupplyOpsRouter chains InventoryAnalyst → DemandForecaster → ProcurementPlanner and produces a reorder plan with line items + total $.",
  },
  {
    emoji: "💵",
    title: "2. Threshold check",
    desc: "ProcurementPlanner compares total to the policy threshold. Plans over the threshold flip status=pending and are blocked from executing.",
  },
  {
    emoji: "✋",
    title: "3. Land here",
    desc: "Pending plans appear in this queue with full line-item detail, supplier breakdown, rush flags, and the trigger context.",
  },
  {
    emoji: "👤",
    title: "4. Reviewer decides",
    desc: "A procurement reviewer approves or rejects. The audit trail captures who and when on every plan.",
  },
  {
    emoji: "📦",
    title: "5. POs go out",
    desc: "On approve → backend calls supplier_tools.place_supplier_order() per line and the placed POs show up in Recent decisions.",
  },
];

const REVIEWER = "Procurement reviewer";

export function ApprovalsPage() {
  const [items, setItems] = useState<Approval[]>([]);
  const [busyId, setBusyId] = useState<string | null>(null);

  async function refresh() {
    try {
      const j = await api.approvals();
      setItems(j.approvals.slice().reverse());
    } catch {}
  }

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 3000);
    return () => clearInterval(t);
  }, []);

  async function decide(a: Approval, action: "approve" | "reject") {
    setBusyId(a.approval_id);
    try {
      await api.decide(a.approval_id, action, REVIEWER);
      await refresh();
    } finally {
      setBusyId(null);
    }
  }

  const pending = items.filter((x) => x.status === "pending");
  const decided = items.filter((x) => x.status !== "pending");

  return (
    <div>
      <h2>Approvals</h2>
      <div className="sub">
        Reorder plans above the HITL threshold land here. A reviewer approves → orders go out to suppliers.
      </div>

      <div className="panel chat-overview">
        <div className="bold" style={{ marginBottom: 6 }}>How approvals work — the human-in-the-loop gate</div>
        <div className="small muted" style={{ marginBottom: 12 }}>
          The reorder workflow can spend real money, so any plan over the procurement policy threshold pauses for a
          human decision before suppliers are pinged. The whole trip from IoT alert to placed PO runs in five steps:
        </div>
        <div className="approval-flow">
          {APPROVAL_FLOW.map((step, i) => (
            <div key={step.title} className="approval-step">
              <div className="approval-step-emoji">{step.emoji}</div>
              <div className="approval-step-title">{step.title}</div>
              <div className="approval-step-desc">{step.desc}</div>
              {i < APPROVAL_FLOW.length - 1 && <div className="approval-step-arrow">→</div>}
            </div>
          ))}
        </div>
        <div className="small muted" style={{ marginTop: 10 }}>
          To produce an approval live, run a Chicago reorder from <Link to="/chat" className="trace-link">Chat</Link> or
          fire an IoT alert from <Link to="/" className="trace-link">Operations</Link> — both can route a plan that
          exceeds the threshold straight here.
        </div>
      </div>

      {pending.length === 0 && (
        <div className="banner">
          No approvals pending. Run a Chicago reorder from Chat or fire an IoT alert from Ops.
        </div>
      )}

      {pending.map((a) => (
        <div className="panel" key={a.approval_id}>
          <div className="flex between">
            <div>
              <div className="bold">
                {a.plan.plan_id} · {fmtUsd(a.plan.total_usd)}
              </div>
              <div className="small muted">
                Triggered by {a.triggered_by} · created {fmtTs(a.created_ts)} ·{" "}
                <span className="mono">{a.approval_id}</span>
              </div>
              <div className="small" style={{ marginTop: 4 }}>{a.plan.approval_reason ?? ""}</div>
            </div>
            <div className="flex gap-sm">
              <button
                className="btn"
                disabled={busyId === a.approval_id}
                onClick={() => decide(a, "approve")}
              >
                ✓ Approve & place orders
              </button>
              <button
                className="btn danger"
                disabled={busyId === a.approval_id}
                onClick={() => decide(a, "reject")}
              >
                ✕ Reject
              </button>
            </div>
          </div>

          <table className="table" style={{ marginTop: 12 }}>
            <thead>
              <tr>
                <th>Location</th>
                <th>SKU</th>
                <th>Supplier</th>
                <th className="right">Cases</th>
                <th className="right">Unit $</th>
                <th className="right">Extended</th>
                <th>Rush</th>
              </tr>
            </thead>
            <tbody>
              {a.plan.lines.map((l, i) => (
                <tr key={i}>
                  <td className="mono">{l.location_id ?? "—"}</td>
                  <td className="mono">{l.sku_id}</td>
                  <td>{l.supplier}</td>
                  <td className="right mono">{l.qty_cases}</td>
                  <td className="right mono">{fmtUsd(l.unit_cost_usd)}</td>
                  <td className="right mono bold">{fmtUsd(l.extended_usd)}</td>
                  <td>{l.rush ? <span className="tag low">RUSH</span> : "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ))}

      {decided.length > 0 && (
        <div className="panel">
          <h3>Recent decisions</h3>
          <table className="table">
            <thead>
              <tr>
                <th>Plan</th>
                <th>Total</th>
                <th>Decided by</th>
                <th>Status</th>
                <th>Placed POs</th>
              </tr>
            </thead>
            <tbody>
              {decided.slice(0, 10).map((a) => (
                <tr key={a.approval_id}>
                  <td className="mono">{a.plan.plan_id}</td>
                  <td className="mono">{fmtUsd(a.plan.total_usd)}</td>
                  <td>{a.decided_by ?? "—"}</td>
                  <td>
                    <span className={`tag ${a.status}`}>{a.status}</span>
                  </td>
                  <td className="right">{a.placed_orders?.length ?? 0}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

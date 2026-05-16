/**
 * Shared types + tiny REST helper used by every page.
 * `postSSE` is the helper for streaming agent responses (POST + SSE).
 */
export type InventoryRow = {
  location_id: string;
  location_name: string;
  sku_id: string;
  sku_name: string;
  is_critical_eight?: number;
  supplier?: string;
  as_of?: string;
  on_hand_units: number;
  safety_stock_units: number;
  avg_units_window?: number;
  delta_vs_window?: number;
  status: "OK" | "LOW" | "CRITICAL";
};

export type InventorySnapshot = {
  as_of: string | null;
  row_count: number;
  critical: number;
  low: number;
  rows: InventoryRow[];
};

export type Activity = {
  ts: number;
  kind: string;
  agent: string | null;
  message: string;
  meta?: Record<string, unknown>;
};

export type IoTAlert = {
  alert_id?: string;
  ts?: number;
  location_id: string;
  sku_id: string;
  on_hand_units?: number;
  safety_stock_units?: number;
  sensor_id?: string | null;
  severity?: string | null;
  note?: string | null;
};

export type PlanLine = {
  location_id?: string;
  sku_id: string;
  sku_name?: string;
  supplier: string;
  qty_cases: number;
  unit_cost_usd?: number;
  extended_usd: number;
  rush?: boolean;
  reason?: string;
};

export type Plan = {
  plan_id: string;
  market?: string;
  total_usd: number;
  requires_human_approval: boolean;
  approval_reason?: string;
  lines: PlanLine[];
};

export type Approval = {
  approval_id: string;
  status: "pending" | "approved" | "rejected";
  created_ts: number;
  decided_ts?: number | null;
  decided_by?: string | null;
  decision_notes?: string | null;
  triggered_by: string;
  approver?: string | null;
  plan: Plan;
  raw?: string;
  placed_orders: any[];
};

export type EvaluationsResponse = {
  project_endpoint: string;
  portal_url: string;
  evaluators: string[];
  note?: string;
};

export type Health = {
  ok: boolean;
  ts: number;
  databricks_live: boolean;
  fabric_data_agent_configured: boolean;
  ai_search_live: boolean;
  event_grid_live: boolean;
  hitl_threshold_usd: number;
  foundry_endpoint: string;
  foundry_model: string;
  foundry_reasoning_model: string;
  policy_advisor_configured: boolean;
  policy_advisor_agent_name: string;
  policy_search_index_name: string;
  // Deep-links into the new Foundry portal (`ai.azure.com/nextgen/r/...`).
  // The legacy `ai.azure.com/build/agents` URLs route to the old portal,
  // which doesn't show our PromptAgent v1 / hosted agents — these point to
  // the new portal which does.
  foundry_portal_url?: string;
  foundry_agents_url?: string;
  foundry_evaluations_url?: string;
  foundry_traces_url?: string;
  foundry_models_url?: string;
  foundry_agent_urls?: Record<string, string>;
};

const J = (path: string) => fetch(path).then((r) => r.json());

export const api = {
  health: () => J("/healthz") as Promise<Health>,
  inventory: (scope = "LOC-CHI-", sku = "CRITICAL_EIGHT") =>
    J(`/api/inventory?scope=${encodeURIComponent(scope)}&sku=${encodeURIComponent(sku)}`) as Promise<InventorySnapshot>,
  locations: () => J("/api/locations"),
  skus: () => J("/api/skus"),
  orders: () => J("/api/orders?days=30"),
  iotAlerts: (limit = 30) => J(`/api/iot/alerts?limit=${limit}`) as Promise<{ alerts: IoTAlert[] }>,
  activity: (limit = 50) => J(`/api/agents/activity?limit=${limit}`) as Promise<{ activity: Activity[] }>,
  agentsStatus: () => J("/api/agents/status"),
  evaluations: () => J("/api/evaluations") as Promise<EvaluationsResponse>,
  analyticsHealth: () => J("/api/analytics/health") as Promise<{ configured: boolean; workspace_id: string | null; data_agent_id: string | null }>,
  approvals: (status?: string) =>
    J(`/api/approvals${status ? `?status=${status}` : ""}`) as Promise<{ approvals: Approval[] }>,
  approval: (id: string) => J(`/api/approvals/${id}`) as Promise<Approval>,
  decide: (id: string, action: "approve" | "reject", decided_by: string, notes?: string) =>
    fetch(`/api/approvals/${id}/decision`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ action, decided_by, notes }),
    }).then((r) => r.json()) as Promise<Approval>,
  simulateIot: () =>
    fetch("/api/events/iot/simulate", { method: "POST" }).then((r) => r.json()),
};

/**
 * SSE helper for POST endpoints. EventSource only supports GET, so we use
 * fetch + ReadableStream and parse the `data: {json}\n\n` frames manually.
 */
export async function postSSE(
  path: string,
  body: unknown,
  onEvent: (event: any) => void,
  signal?: AbortSignal
) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
    signal,
  });
  if (!res.body) return;
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf("\n\n")) !== -1) {
      const block = buf.slice(0, idx);
      buf = buf.slice(idx + 2);
      for (const line of block.split("\n")) {
        if (line.startsWith("data: ")) {
          try {
            onEvent(JSON.parse(line.slice(6)));
          } catch {
            // ignore malformed
          }
        }
      }
    }
  }
}

export function fmtUsd(n: number | undefined | null): string {
  if (n == null || isNaN(n)) return "—";
  return "$" + Math.round(n).toLocaleString();
}

export function fmtNum(n: number | undefined | null): string {
  if (n == null || isNaN(n)) return "—";
  return Math.round(n).toLocaleString();
}

export function pct(n: number, d: number): string {
  if (!d) return "—";
  return `${((n / d) * 100).toFixed(1)}%`;
}

export function fmtTs(ts?: number): string {
  if (!ts) return "—";
  const d = new Date(ts * 1000);
  return d.toLocaleTimeString();
}

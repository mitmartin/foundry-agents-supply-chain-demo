/**
 * App shell — sidebar navigation + routed content area + activity sidebar.
 *
 * Each page in this app maps to one of the agent patterns documented in
 * `backend/agents/README.md`:
 *
 *   /chat       → InventoryConcierge   (Foundry hosted container)
 *   /analytics  → AnalyticsAdvisor     (Foundry hosted container)
 *   /policy     → PolicyAdvisor        (Foundry PromptAgent v1 with built-in AI Search)
 *   /memory     → PersonalSupplyAssistant (long-term-memory wrapper around a ChatAgent, in-process)
 *   /workflow   → SupplyOpsRouter      (WorkflowBuilder graph + HITL, in-process)
 *   /agents     → Unified Foundry control-plane view (catalog + hosted-agent runtime status)
 */
import { NavLink, Route, Routes } from "react-router-dom";
import { ActivityFeed } from "./components/ActivityFeed";
import { AgentsPage } from "./pages/AgentsPage";
import { AnalyticsPage } from "./pages/AnalyticsPage";
import { ApprovalsPage } from "./pages/ApprovalsPage";
import { ChatPage } from "./pages/ChatPage";
import { MemoryPage } from "./pages/MemoryPage";
import { OpsDashboard } from "./pages/OpsDashboard";
import { PolicyPage } from "./pages/PolicyPage";
import { WorkflowPage } from "./pages/WorkflowPage";

const NAV = [
  { to: "/", label: "Operations" },
  { to: "/chat", label: "Inventory chat" },
  { to: "/analytics", label: "Analytics chat" },
  { to: "/workflow", label: "Reorder workflow" },
  { to: "/approvals", label: "Approvals" },
  { to: "/policy", label: "Policy advisor" },
  { to: "/memory", label: "Memory" },
  { to: "/agents", label: "Foundry agents" },
];

export default function App() {
  return (
    <div className="app">
      <div className="header">
        <h1>Contoso Logistics</h1>
        <span className="badge">Foundry agents reference</span>
      </div>

      <div className="nav">
        <div className="section">Console</div>
        {NAV.map((n) => (
          <NavLink
            key={n.to}
            to={n.to}
            end={n.to === "/"}
            className={({ isActive }) => `item ${isActive ? "active" : ""}`}
          >
            <span className="dot" />
            {n.label}
          </NavLink>
        ))}
      </div>

      <div className="main">
        <Routes>
          <Route path="/" element={<OpsDashboard />} />
          <Route path="/chat" element={<ChatPage />} />
          <Route path="/analytics" element={<AnalyticsPage />} />
          <Route path="/policy" element={<PolicyPage />} />
          <Route path="/memory" element={<MemoryPage />} />
          <Route path="/workflow" element={<WorkflowPage />} />
          <Route path="/approvals" element={<ApprovalsPage />} />
          <Route path="/agents" element={<AgentsPage />} />
        </Routes>
      </div>

      <div className="side">
        <ActivityFeed />
      </div>
    </div>
  );
}

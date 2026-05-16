/**
 * RuntimeCard — small explainer card that goes at the top of each agent page.
 *
 * Tells the operator (and the customer audience) exactly which runtime backs
 * this page's agent, why it was chosen, and where to find it in the Foundry
 * portal. Three flavors:
 *
 *  - "hosted"     — Foundry-managed container (InventoryConcierge,
 *                   AnalyticsAdvisor). Default story for the demo.
 *  - "promptagent"— Foundry PromptAgent v1 with a built-in tool
 *                   (PolicyAdvisor + AI Search).
 *  - "in-process" — runs inside the FastAPI backend. Chosen when we want
 *                   the agent to work directly with application code —
 *                   share request state, the DB session, the REST surface,
 *                   and stream rich events back to the same React client.
 */
import type { CSSProperties } from "react";

export type RuntimeKind = "hosted" | "promptagent" | "in-process";

type Props = {
  runtime: RuntimeKind;
  /** Foundry agent name (only meaningful for "hosted" / "promptagent"). */
  agentName?: string;
  /** Per-agent Foundry portal deep link. */
  foundryUrl?: string;
  /** Optional override for the headline (defaults pick from runtime). */
  title?: string;
  /** Optional override for the body text. */
  body?: string;
};

const PRESETS: Record<RuntimeKind, { title: string; tag: string; emoji: string; color: string; body: string }> = {
  hosted: {
    title: "Foundry hosted (containerized) agent",
    tag: "Hosted container",
    emoji: "📦",
    color: "#4f9bff",
    body:
      "This agent ships as a Docker image, runs inside the Foundry data plane, and exposes the OpenAI Responses protocol at a Foundry-managed URL. Foundry provisions a per-agent managed identity for it, so the agent can call Databricks / AI Search / the Fabric Data Agent with its own credentials — not the backend's. The portal shows live versions, traces, and evals.",
  },
  promptagent: {
    title: "Foundry PromptAgent v1",
    tag: "PromptAgent + built-in tool",
    emoji: "🧠",
    color: "#a76ef0",
    body:
      "This agent is defined declaratively in Foundry — instructions + model + a built-in tool (here, Azure AI Search). No custom container, no callback into our backend at runtime. Foundry handles invocation, threads, and grounding. Best when the tool you need is one of Foundry's built-ins.",
  },
  "in-process": {
    title: "In-process Agent Framework agent",
    tag: "In-process (FastAPI)",
    emoji: "⚙️",
    color: "#ffb84d",
    body:
      "This agent runs inside the FastAPI backend rather than as a Foundry-hosted container — a deliberate choice so it can work directly with application code and live request state. The same agent has a first-class seat at the table: it can share the FastAPI DB session and transaction, persist per-user memory into the app's own store, pause mid-flow for a human-in-the-loop approval routed through the app's REST surface, and stream rich events back to the React UI on the same connection. It's still Microsoft Agent Framework + the same Foundry chat model — just hosted where the app already lives so it can be a tight collaborator with the rest of the system instead of a remote service.",
  },
};

export function RuntimeCard({ runtime, agentName, foundryUrl, title, body }: Props) {
  const preset = PRESETS[runtime];
  const headerStyle: CSSProperties = { color: preset.color };

  return (
    <div className="panel runtime-card" style={{ borderLeft: `3px solid ${preset.color}` }}>
      <div className="runtime-card-head" style={headerStyle}>
        <span className="runtime-card-emoji">{preset.emoji}</span>
        <span className="runtime-card-title">{title || preset.title}</span>
        <span className="runtime-card-pattern">{preset.tag}</span>
      </div>
      <div className="runtime-card-body small">{body || preset.body}</div>
      {(agentName || foundryUrl) && (
        <div className="runtime-card-meta small mono">
          {agentName && (
            <span>
              <span className="muted">Foundry agent:</span> {agentName}
            </span>
          )}
          {foundryUrl && (
            <a href={foundryUrl} target="_blank" rel="noreferrer">
              View in Foundry portal ↗
            </a>
          )}
        </div>
      )}
    </div>
  );
}

import { useMemo, useState } from "react";
import { TypingDots } from "./TypingDots";

export type ReasoningStep = {
  id?: string;
  type: "thinking" | "tool_call" | "tool_result" | "done";
  name?: string;
  args?: unknown;
  result?: unknown;
  duration_ms?: number | null;
  duration?: number | null;
  call_id?: string;
  text?: string;
};

type Props = {
  steps: ReasoningStep[];
  defaultExpanded?: boolean;
  isStreaming?: boolean;
};

function formatValue(value: unknown): string {
  if (typeof value === "string") return JSON.stringify(value);
  if (value == null) return "null";
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function formatArgs(args: unknown): string {
  if (args == null) return "";
  if (typeof args === "string") return args;
  if (typeof args === "object" && !Array.isArray(args)) {
    const entries = Object.entries(args as Record<string, unknown>);
    if (!entries.length) return "";
    return entries.map(([key, value]) => `${key}=${formatValue(value)}`).join(", ");
  }
  return formatValue(args);
}

function formatResult(result: unknown): string {
  if (result == null) return "";
  if (typeof result === "string") {
    try {
      return JSON.stringify(JSON.parse(result), null, 2);
    } catch {
      return result;
    }
  }
  try {
    return JSON.stringify(result, null, 2);
  } catch {
    return String(result);
  }
}

function compactResult(result: unknown): string {
  const text = formatResult(result);
  return text.length > 1600 ? `${text.slice(0, 1600)}…` : text;
}

function duration(step?: ReasoningStep): string | null {
  const ms = step?.duration_ms ?? step?.duration;
  if (typeof ms !== "number") return null;
  return `${Math.round(ms).toLocaleString()} ms`;
}

export function ReasoningPanel({ steps, defaultExpanded = true, isStreaming = false }: Props) {
  const [expanded, setExpanded] = useState(defaultExpanded);
  const resultByCallId = useMemo(() => {
    const map = new Map<string, ReasoningStep>();
    for (const step of steps) {
      if (step.type === "tool_result" && step.call_id) map.set(step.call_id, step);
    }
    return map;
  }, [steps]);

  if (!steps.length && !isStreaming) return null;

  const matchedResultIds = new Set(
    steps
      .filter((step) => step.type === "tool_call" && step.call_id && resultByCallId.has(step.call_id))
      .map((step) => resultByCallId.get(step.call_id!)?.id)
      .filter(Boolean)
  );

  return (
    <details className="reasoning-panel" open={expanded} onToggle={(e) => setExpanded(e.currentTarget.open)}>
      <summary className="reasoning-summary">
        <span>🧠 Agent reasoning</span>
        {isStreaming && <span className="reasoning-live">thinking<TypingDots label="Agent thinking" /></span>}
        <span className="reasoning-count">{steps.length} step{steps.length === 1 ? "" : "s"}</span>
      </summary>

      <div className="reasoning-steps">
        {steps.map((step, index) => {
          if (step.type === "thinking") {
            return (
              <div key={step.id ?? `thinking-${index}`} className="reasoning-step thinking">
                <span className="reasoning-icon">💭</span>
                <span>{step.text || "Model reasoning update."}</span>
              </div>
            );
          }

          if (step.type === "done") {
            return (
              <div key={step.id ?? `done-${index}`} className="reasoning-step thinking">
                <span className="reasoning-icon">✅</span>
                <span>{step.text || "Agent completed."}</span>
              </div>
            );
          }

          if (step.type === "tool_call") {
            const result = step.call_id ? resultByCallId.get(step.call_id) : undefined;
            const elapsed = duration(result);
            return (
              <div key={step.id ?? `tool-${index}`} className={`reasoning-step tool-card ${result ? "complete" : "running"}`}>
                <div className="tool-call">
                  <span className="reasoning-icon">🔧</span>
                  <code>{step.name || "tool"}({formatArgs(step.args)})</code>
                  <span className="tool-status">{result ? "done" : "running"}</span>
                </div>
                {result ? (
                  <div className="tool-result">
                    <div className="tool-result-head">✅ Result{elapsed ? ` · ${elapsed}` : ""}</div>
                    <pre>{compactResult(result.result)}</pre>
                  </div>
                ) : (
                  <div className="tool-running">Executing tool<TypingDots label="Executing tool" /></div>
                )}
              </div>
            );
          }

          if (matchedResultIds.has(step.id)) return null;

          return (
            <div key={step.id ?? `result-${index}`} className="reasoning-step tool-card complete">
              <div className="tool-result standalone">
                <div className="tool-result-head">✅ Tool result{duration(step) ? ` · ${duration(step)}` : ""}</div>
                <pre>{compactResult(step.result)}</pre>
              </div>
            </div>
          );
        })}

        {isStreaming && (
          <div className="reasoning-step thinking">
            <span>Waiting for the next model update</span>
            <TypingDots label="Waiting for model update" />
          </div>
        )}
      </div>
    </details>
  );
}

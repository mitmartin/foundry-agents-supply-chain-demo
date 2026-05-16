import { useEffect, useState } from "react";
import { Activity, api, fmtTs } from "../api";

export function ActivityFeed() {
  const [items, setItems] = useState<Activity[]>([]);

  useEffect(() => {
    let cancel = false;
    async function tick() {
      try {
        const j = await api.activity(40);
        if (!cancel) setItems(j.activity);
      } catch {}
    }
    tick();
    const t = setInterval(tick, 2500);
    return () => {
      cancel = true;
      clearInterval(t);
    };
  }, []);

  return (
    <div className="panel">
      <h3>Agent activity</h3>
      <div className="feed scroll" style={{ maxHeight: "calc(100vh - 200px)" }}>
        {items.length === 0 && <div className="muted small">Idle.</div>}
        {items.map((a, i) => (
          <div key={i} className={`item ${a.kind}`}>
            <div className="who">
              {fmtTs(a.ts)} · {a.agent ?? "system"} · <span className="mono">{a.kind}</span>
            </div>
            <div className="msg">{a.message}</div>
          </div>
        ))}
      </div>
    </div>
  );
}

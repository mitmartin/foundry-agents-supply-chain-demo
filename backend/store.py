"""In-process state for the demo: pending plans, approvals, IoT alerts,
and recent agent activity. JSON-backed for cross-restart durability and
inspectability during the demo.

This is deliberately tiny — Postgres / Cosmos would be overkill for a
single-laptop demo. Everything is async-safe through a single asyncio.Lock.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any

from backend.config import get_settings


def _state_dir() -> Path:
    s = get_settings()
    p = s.repo_root / "data" / "state"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _approvals_file() -> Path:
    return _state_dir() / "approvals.json"


def _activity_file() -> Path:
    return _state_dir() / "activity.json"


def _alerts_file() -> Path:
    return _state_dir() / "iot_alerts.json"


_lock = asyncio.Lock()
_approvals: list[dict[str, Any]] = []
_activity: deque[dict[str, Any]] = deque(maxlen=200)
_alerts: deque[dict[str, Any]] = deque(maxlen=200)
_loaded = False


def _load() -> None:
    global _approvals, _loaded
    if _loaded:
        return
    f = _approvals_file()
    if f.exists():
        try:
            _approvals = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            _approvals = []
    af = _activity_file()
    if af.exists():
        try:
            for row in json.loads(af.read_text(encoding="utf-8"))[-200:]:
                _activity.append(row)
        except Exception:
            pass
    altf = _alerts_file()
    if altf.exists():
        try:
            for row in json.loads(altf.read_text(encoding="utf-8"))[-200:]:
                _alerts.append(row)
        except Exception:
            pass
    _loaded = True


def _persist_approvals() -> None:
    _approvals_file().write_text(
        json.dumps(_approvals, indent=2, default=str), encoding="utf-8"
    )


def _persist_activity() -> None:
    _activity_file().write_text(
        json.dumps(list(_activity), indent=2, default=str), encoding="utf-8"
    )


def _persist_alerts() -> None:
    _alerts_file().write_text(
        json.dumps(list(_alerts), indent=2, default=str), encoding="utf-8"
    )


# ----------------------------------------------------------------------------
# Approvals
# ----------------------------------------------------------------------------


async def create_approval(
    *,
    plan: dict[str, Any],
    raw: str,
    triggered_by: str = "chat",
    approver: str | None = "Procurement Director",
) -> dict[str, Any]:
    """Persist a pending approval and return it."""
    async with _lock:
        _load()
        approval_id = f"APR-{uuid.uuid4().hex[:8].upper()}"
        rec = {
            "approval_id": approval_id,
            "status": "pending",
            "created_ts": time.time(),
            "decided_ts": None,
            "decided_by": None,
            "decision_notes": None,
            "triggered_by": triggered_by,
            "approver": approver,
            "plan": plan,
            "raw": raw,
            "placed_orders": [],
        }
        _approvals.append(rec)
        _persist_approvals()
        return rec


async def list_approvals(status: str | None = None) -> list[dict[str, Any]]:
    async with _lock:
        _load()
        if status:
            return [a for a in _approvals if a["status"] == status]
        return list(_approvals)


async def get_approval(approval_id: str) -> dict[str, Any] | None:
    async with _lock:
        _load()
        return next((a for a in _approvals if a["approval_id"] == approval_id), None)


async def decide_approval(
    approval_id: str,
    *,
    action: str,
    decided_by: str = "demo-user",
    notes: str | None = None,
    placed_orders: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    async with _lock:
        _load()
        rec = next((a for a in _approvals if a["approval_id"] == approval_id), None)
        if rec is None:
            return None
        rec["status"] = "approved" if action == "approve" else "rejected"
        rec["decided_ts"] = time.time()
        rec["decided_by"] = decided_by
        rec["decision_notes"] = notes
        if placed_orders is not None:
            rec["placed_orders"] = placed_orders
        _persist_approvals()
        return rec


# ----------------------------------------------------------------------------
# Agent activity feed (UI sidebar)
# ----------------------------------------------------------------------------


async def log_activity(*, kind: str, agent: str | None = None, message: str, meta: dict[str, Any] | None = None) -> None:
    async with _lock:
        _load()
        _activity.append({
            "ts": time.time(),
            "kind": kind,
            "agent": agent,
            "message": message,
            "meta": meta or {},
        })
        _persist_activity()


async def recent_activity(limit: int = 50) -> list[dict[str, Any]]:
    async with _lock:
        _load()
        return list(_activity)[-limit:][::-1]


# ----------------------------------------------------------------------------
# IoT alert feed (Ops dashboard ribbon)
# ----------------------------------------------------------------------------


async def log_iot_alert(alert: dict[str, Any]) -> None:
    async with _lock:
        _load()
        rec = dict(alert)
        rec.setdefault("ts", time.time())
        rec.setdefault("alert_id", f"IOT-{uuid.uuid4().hex[:6].upper()}")
        _alerts.append(rec)
        _persist_alerts()


async def recent_alerts(limit: int = 50) -> list[dict[str, Any]]:
    async with _lock:
        _load()
        return list(_alerts)[-limit:][::-1]


async def reset_state() -> None:
    """Clear the in-memory + on-disk state (call from a CLI script in dev)."""
    async with _lock:
        global _approvals, _loaded
        _approvals = []
        _activity.clear()
        _alerts.clear()
        for f in (_approvals_file(), _activity_file(), _alerts_file()):
            if f.exists():
                f.unlink()
        _loaded = True

"""/api/v1/dashboard: read-only aggregation for the Home dashboard and Spend & Budgets page.

Everything here READS through existing public APIs (gate ledger + approvals on ``studio.db``,
``tmi.budgets.summary``, the orchestrator engine, ``tmi.task_records``, the v1 routines/memory
services). Nothing is written and no SQL is issued from this module. Every response passes through
the server's ``_clean`` redaction so configured secret values never leave the process. Each source is
read defensively: a missing or failing source yields zeros/empty lists instead of a 500.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Query

log = logging.getLogger(__name__)

PREFIX = "/api/v1/dashboard"
LOCAL_PROVIDERS = {"ollama", "local", "faster-whisper", "faster_whisper", "piper", "whisper-local", "llama.cpp"}
FAILED = {"failed", "error", "timeout", "invalid"}
DONE = {"completed", "done", "passed", "ok", "succeeded"}
BLOCKED = {"blocked", "needs_user_input", "paused"}
ACTIVE = {"received", "understanding", "planning", "ready", "executing", "validating", "running", "queued"}
RANGES = {"7d": 7, "30d": 30, "90d": 90}


def _ts(value: Any) -> float | None:
    """Epoch seconds from an epoch number (s or ms) or an ISO string; None when unknown."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        v = float(value)
        return v / 1000.0 if v > 1e12 else v
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def _safe(fn: Callable[[], Any], default: Any) -> Any:
    try:
        out = fn()
        return default if out is None else out
    except Exception:  # noqa: BLE001 - a dashboard source must never break the page
        log.debug("dashboard source failed", exc_info=True)
        return default


def _charged(row: dict) -> float:
    if row.get("mock"):
        return 0.0
    v = row.get("actual_usd")
    if v is None:
        v = row.get("estimated_usd")
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _is_local(provider: str) -> bool:
    p = (provider or "").lower()
    return p in LOCAL_PROVIDERS or p.startswith("local")


def build_router(app, studio) -> APIRouter:
    from tmi.web.server import _clean

    r = APIRouter(prefix=PREFIX, tags=["dashboard"])

    # ------------------------------------------------------------ sources (read-only)
    def ledger() -> list[dict]:
        return list(_safe(lambda: studio.db.ledger(), []))

    def approvals(status: str | None) -> list[dict]:
        return list(_safe(lambda: studio.db.approvals(status=status), []))

    def orch_tasks(limit: int = 500) -> list[dict]:
        o = getattr(app.state, "orchestrator", None)
        return list(_safe(lambda: o.list(None, limit), [])) if o is not None else []

    def orch_agents() -> list[dict]:
        o = getattr(app.state, "orchestrator", None)
        return list(_safe(lambda: o.registry.list(), [])) if o is not None else []

    def task_records(limit: int = 500) -> list[dict]:
        from tmi import task_records as tr
        return list(_safe(lambda: tr.store_for(studio.settings.data_dir).list(limit), []))

    def routines() -> list[dict]:
        v1 = getattr(app.state, "v1", None)
        eng = getattr(v1, "routines", None) if v1 is not None else None
        return list(_safe(lambda: eng.list(), [])) if eng is not None else []

    def memory_count() -> int:
        v1 = getattr(app.state, "v1", None)
        mem = getattr(v1, "memory", None) if v1 is not None else None
        return int(_safe(lambda: mem.count(), 0)) if mem is not None else 0

    def jobs(limit: int = 100) -> list[dict]:
        return list(_safe(lambda: studio.db.jobs(limit), []))

    def budget() -> dict:
        from tmi import budgets
        return dict(_safe(lambda: budgets.summary(studio.settings, studio.db), {}))

    def rate() -> float:
        return float(_safe(lambda: studio.settings.inr_per_usd, 84.0) or 84.0)

    def mode() -> str:
        return str(_safe(lambda: studio.settings.provider_mode, "mock") or "mock")

    def unified_tasks() -> list[dict]:
        """Orchestrator tasks plus task records, normalised to {id, title, status, agent, at, source}."""
        out = []
        for t in orch_tasks():
            agents = t.get("agents") or ([t["agent_id"]] if t.get("agent_id") else [])
            out.append({"id": t.get("id"), "title": str(t.get("request") or "")[:160], "status": str(t.get("status") or ""),
                        "agent": str(agents[0]) if agents else "auto", "at": _ts(t.get("updated_at")) or _ts(t.get("created_at")),
                        "cost_usd": float((t.get("usage") or {}).get("cost_usd") or 0), "source": "orchestrator"})
        seen = {x["id"] for x in out}
        for rec in task_records():
            tid = rec.get("id") or rec.get("task_id")
            if not tid or tid in seen:
                continue
            out.append({"id": tid, "title": str(rec.get("request") or "")[:160],
                        "status": str(rec.get("status") or rec.get("state") or "").lower(),
                        "agent": str(rec.get("agent") or "chat"), "at": _ts(rec.get("updated_at")) or _ts(rec.get("created_at")),
                        "cost_usd": 0.0, "source": "record"})
        return out

    # ------------------------------------------------------------ summary
    @r.get("/summary")
    def summary():
        now = time.time()
        today = _day(now)
        yesterday = _day(now - 86400)
        month = datetime.fromtimestamp(now).strftime("%Y-%m")
        prev_month = (datetime.fromtimestamp(now).replace(day=1) - timedelta(days=1)).strftime("%Y-%m")
        rows = ledger()
        spend = {"today_usd": 0.0, "yesterday_usd": 0.0, "month_usd": 0.0, "prev_month_usd": 0.0, "total_usd": 0.0}
        calls = {"local": 0, "cloud": 0, "mock": 0}
        spark: dict[str, float] = {_day(now - 86400 * i): 0.0 for i in range(13, -1, -1)}
        for row in rows:
            ts = _ts(row.get("ts"))
            amt = _charged(row)
            spend["total_usd"] += amt
            if row.get("mock"):
                calls["mock"] += 1
            elif _is_local(str(row.get("provider") or "")):
                calls["local"] += 1
            else:
                calls["cloud"] += 1
            if ts is None:
                continue
            d = _day(ts)
            spend["today_usd"] += amt if d == today else 0.0
            spend["yesterday_usd"] += amt if d == yesterday else 0.0
            spend["month_usd"] += amt if d.startswith(month) else 0.0
            spend["prev_month_usd"] += amt if d.startswith(prev_month) else 0.0
            if d in spark:
                spark[d] += amt
        b = budget()
        app_row = ((b.get("spend") or {}).get("application") or {})
        limit = app_row.get("limit_usd")
        spend = {k: round(v, 4) for k, v in spend.items()}
        spend.update(limit_usd=limit, remaining_usd=app_row.get("remaining_usd"),
                     used_pct=round(100 * spend["total_usd"] / limit, 1) if limit else None,
                     spark=[round(v, 4) for v in spark.values()])

        tasks = unified_tasks()
        week = now - 7 * 86400
        prev_week = now - 14 * 86400
        def bucket(lo: float, hi: float) -> dict:
            sel = [t for t in tasks if t["at"] and lo <= t["at"] < hi]
            c = sum(1 for t in sel if t["status"] in DONE)
            f = sum(1 for t in sel if t["status"] in FAILED)
            return {"completed": c, "failed": f, "total": len(sel)}
        this_w, last_w = bucket(week, now + 1), bucket(prev_week, week)
        settled = this_w["completed"] + this_w["failed"]
        tspark = {_day(now - 86400 * i): 0 for i in range(13, -1, -1)}
        for t in tasks:
            if t["at"] and t["status"] in DONE and _day(t["at"]) in tspark:
                tspark[_day(t["at"])] += 1
        task_kpi = {"completed_7d": this_w["completed"], "failed_7d": this_w["failed"],
                    "completed_prev_7d": last_w["completed"], "failed_prev_7d": last_w["failed"],
                    "active": sum(1 for t in tasks if t["status"] in ACTIVE),
                    "blocked": sum(1 for t in tasks if t["status"] in BLOCKED),
                    "total": len(tasks), "success_rate_7d": round(100 * this_w["completed"] / settled, 1) if settled else None,
                    "spark": list(tspark.values())}

        pend = approvals("pending")
        awaiting = [t for t in tasks if t["status"] == "awaiting_approval"]
        appr = {"pending": len(pend) + len(awaiting), "spend": sum(1 for a in pend if a.get("kind") == "spend"),
                "actions": sum(1 for a in pend if a.get("kind") != "spend"), "tasks": len(awaiting),
                "pending_usd": round(sum(float(a.get("amount_usd") or 0) for a in pend), 4)}

        agents = orch_agents()
        busy = {t["agent"] for t in tasks if t["status"] in ACTIVE}
        rts = routines()
        rt_kpi = {"total": len(rts), "enabled": sum(1 for x in rts if x.get("enabled") and not x.get("paused")),
                  "paused": sum(1 for x in rts if x.get("paused")),
                  "failing": sum(1 for x in rts if ((x.get("history") or [{}])[-1] or {}).get("status") in FAILED)}
        total_calls = calls["local"] + calls["cloud"]
        out = {"generated_at": now, "mode": mode(), "inr_per_usd": rate(), "spend": spend, "tasks": task_kpi,
               "approvals": appr, "agents": {"total": len(agents), "active": len(busy & {a.get("id") for a in agents}) or len(busy)},
               "routines": rt_kpi, "memory": {"facts": memory_count()},
               "models": {**calls, "local_share": round(100 * calls["local"] / total_calls, 1) if total_calls else None},
               "jobs": {"running": sum(1 for j in jobs() if j.get("status") == "running")}}
        return _clean(studio, out)

    # ------------------------------------------------------------ series
    @r.get("/series")
    def series(metric: str = "spend", span: str = Query("30d", alias="range")):
        if metric not in ("spend", "tasks"):
            raise HTTPException(400, "metric must be spend or tasks")
        if span not in RANGES:
            raise HTTPException(400, "range must be one of " + ", ".join(RANGES))
        days = RANGES[span]
        now = time.time()
        keys = [_day(now - 86400 * i) for i in range(days - 1, -1, -1)]
        start = keys[0]
        if metric == "spend":
            pts = {k: {"date": k, "value": 0.0, "count": 0} for k in keys}
            by_provider: dict[str, float] = {}
            for row in ledger():
                ts = _ts(row.get("ts"))
                if ts is None or _day(ts) < start:
                    continue
                p = pts.get(_day(ts))
                amt = _charged(row)
                if p is not None:
                    p["value"] = round(p["value"] + amt, 4)
                    p["count"] += 1
                name = "mock" if row.get("mock") else str(row.get("provider") or "unknown")
                by_provider[name] = round(by_provider.get(name, 0.0) + amt, 4)
            return _clean(studio, {"metric": metric, "range": span, "points": list(pts.values()),
                                   "by_provider": [{"name": k, "value": v} for k, v in sorted(by_provider.items(), key=lambda kv: -kv[1])]})
        pts2 = {k: {"date": k, "completed": 0, "failed": 0, "other": 0} for k in keys}
        by_agent: dict[str, dict] = {}
        names = {a.get("id"): a.get("name") or a.get("id") for a in orch_agents()}
        for t in unified_tasks():
            if not t["at"] or _day(t["at"]) < start:
                continue
            kind = "completed" if t["status"] in DONE else "failed" if t["status"] in FAILED else "other"
            p2 = pts2.get(_day(t["at"]))
            if p2 is not None:
                p2[kind] += 1
            a = by_agent.setdefault(t["agent"], {"agent": t["agent"], "name": names.get(t["agent"], t["agent"]),
                                                 "completed": 0, "failed": 0, "other": 0})
            a[kind] += 1
        agents_sorted = sorted(by_agent.values(), key=lambda x: -(x["completed"] + x["failed"] + x["other"]))
        return _clean(studio, {"metric": metric, "range": span, "points": list(pts2.values()), "by_agent": agents_sorted[:12]})

    # ------------------------------------------------------------ attention
    @r.get("/attention")
    def attention(limit: int = 20):
        items: list[dict] = []
        rt = rate()
        for a in approvals("pending"):
            usd = float(a.get("amount_usd") or 0)
            items.append({"kind": "approval", "id": a.get("id"), "severity": "warn",
                          "title": (f"Approve {a.get('provider') or ''} {a.get('operation') or ''}".strip()
                                    if a.get("kind") == "spend" else str(a.get("operation") or a.get("kind") or "Action")),
                          "detail": str(a.get("note") or "")[:200], "amount_usd": usd, "amount_inr": round(usd * rt, 2),
                          "at": _ts(a.get("created_at")), "link": "/approvals"})
        for t in unified_tasks():
            if t["status"] == "awaiting_approval":
                items.append({"kind": "task_approval", "id": t["id"], "severity": "warn", "title": t["title"] or t["id"],
                              "detail": "Task is waiting for your approval", "at": t["at"], "link": "/tasks"})
            elif t["status"] in FAILED and t["at"] and t["at"] > time.time() - 7 * 86400:
                items.append({"kind": "task_failed", "id": t["id"], "severity": "bad", "title": t["title"] or t["id"],
                              "detail": "Task failed", "at": t["at"], "link": "/tasks"})
            elif t["status"] in BLOCKED:
                items.append({"kind": "task_blocked", "id": t["id"], "severity": "warn", "title": t["title"] or t["id"],
                              "detail": "Task is " + t["status"].replace("_", " "), "at": t["at"], "link": "/tasks"})
        for x in routines():
            last = (x.get("history") or [None])[-1] or {}
            if x.get("paused") or last.get("status") in FAILED or last.get("status") == "waiting_approval":
                items.append({"kind": "routine", "id": x.get("id"), "severity": "bad" if last.get("status") in FAILED else "warn",
                              "title": str(x.get("name") or "Routine"),
                              "detail": "Paused" if x.get("paused") else f"Last run: {str(last.get('status')).replace('_', ' ')}",
                              "at": _ts(last.get("at")), "link": "/routines"})
        b = budget()
        app_row = ((b.get("spend") or {}).get("application") or {})
        if app_row.get("limit_usd") and app_row.get("spent_usd", 0) >= 0.8 * app_row["limit_usd"]:
            items.append({"kind": "budget", "id": "application", "severity": "bad" if app_row.get("remaining_usd") == 0 else "warn",
                          "title": "Application budget nearly used",
                          "detail": f"${app_row['spent_usd']:.2f} of ${app_row['limit_usd']:.2f}", "at": time.time(), "link": "/spend"})
        items.sort(key=lambda i: -(i.get("at") or 0))
        return _clean(studio, {"items": items[: max(1, min(int(limit), 100))], "total": len(items)})

    # ------------------------------------------------------------ activity
    @r.get("/activity")
    def activity(limit: int = 30):
        ev: list[dict] = []
        for row in ledger()[-200:]:
            ev.append({"kind": "spend", "id": f"l{row.get('id')}", "at": _ts(row.get("ts")),
                       "title": f"{row.get('provider') or 'provider'} · {row.get('operation') or ''}".strip(" ·"),
                       "status": "mock" if row.get("mock") else "settled" if row.get("actual_usd") is not None else "reserved",
                       "amount_usd": round(_charged(row), 4), "link": "/spend"})
        for t in unified_tasks()[:100]:
            ev.append({"kind": "task", "id": t["id"], "at": t["at"], "title": t["title"] or t["id"], "status": t["status"],
                       "agent": t["agent"], "link": "/tasks"})
        for a in approvals(None)[-100:]:
            if a.get("status") == "pending":
                continue
            ev.append({"kind": "approval", "id": a.get("id"), "at": _ts(a.get("updated_at")),
                       "title": f"{a.get('provider') or a.get('kind') or ''} {a.get('operation') or ''}".strip(),
                       "status": a.get("status"), "amount_usd": float(a.get("amount_usd") or 0), "link": "/approvals"})
        for x in routines():
            for h in (x.get("history") or [])[-5:]:
                ev.append({"kind": "routine", "id": f"{x.get('id')}:{h.get('run_id') or h.get('at')}", "at": _ts(h.get("at")),
                           "title": str(x.get("name") or "Routine"), "status": h.get("status"), "link": "/routines"})
        ev = [e for e in ev if e.get("at")]
        ev.sort(key=lambda e: -e["at"])
        return _clean(studio, {"items": ev[: max(1, min(int(limit), 200))]})

    # ------------------------------------------------------------ ledger (bank-statement view)
    @r.get("/ledger")
    def ledger_view(limit: int = 500, provider: str = "", status: str = ""):
        appr = {a.get("id"): a for a in approvals(None)}
        out = []
        for row in reversed(ledger()):
            a = appr.get(row.get("approval_id")) or {}
            st = "mock" if row.get("mock") else "settled" if row.get("actual_usd") is not None else "reserved"
            item = {"id": row.get("id"), "ts": row.get("ts"), "provider": row.get("provider") or "",
                    "model": row.get("model") or "", "operation": row.get("operation") or "",
                    "episode_id": row.get("episode_id") or "", "estimated_usd": row.get("estimated_usd"),
                    "actual_usd": row.get("actual_usd"), "charged_usd": round(_charged(row), 6), "mock": bool(row.get("mock")),
                    "approval_id": row.get("approval_id") or "", "approval_status": a.get("status") or "",
                    "status": st, "local": _is_local(str(row.get("provider") or "")), "note": str(row.get("note") or "")[:300]}
            if provider and item["provider"] != provider:
                continue
            if status and item["status"] != status:
                continue
            out.append(item)
            if len(out) >= max(1, min(int(limit), 5000)):
                break
        return _clean(studio, {"rows": out, "inr_per_usd": rate(), "mode": mode()})

    return r


__all__ = ["PREFIX", "build_router"]

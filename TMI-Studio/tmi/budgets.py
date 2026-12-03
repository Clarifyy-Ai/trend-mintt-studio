"""Multi-level spend limits (spec 18.3): application, project, episode, task and provider.

Limits live in the application DB (budgets.json is a rollback mirror) and are expressed in USD (the episode default is
kept in INR, Rs 5,000 per episode). The gate calls ``check`` before any transport is
used; a refusal names the exact level that would be exceeded. Limits are never raised
automatically: only an explicit ``save`` (owner action in the UI/API) changes them.

Task spend counts every approval tagged with the same task (granted, consumed or
pending excluded) so a large job cannot be split into many small approvals.
"""

from __future__ import annotations

import re
import threading
from pathlib import Path

from tmi.errors import BudgetExceeded

LEVELS = ("application", "project", "episode", "task", "provider")
DEFAULT_EPISODE_INR = 5000.0
TASK_TAG = re.compile(r"\[task:([A-Za-z0-9_.:-]{1,80})\]")
_lock = threading.Lock()


def path(settings) -> Path:
    return Path(settings.data_dir) / "budgets.json"


def defaults() -> dict:
    return {"application_usd": None, "episode_default_inr": DEFAULT_EPISODE_INR,
            "project_default_usd": None, "task_default_usd": None,
            "project": {}, "episode": {}, "task": {}, "provider": {}, "episode_projects": {}}


DOC_KEY = "budgets"


def _docs(settings):
    from tmi.db_core import app_db_path, docstore_for
    return docstore_for(app_db_path(settings.data_dir))


def load(settings) -> dict:
    """Limits live in the application DB (json_documents 'budgets'); budgets.json is imported once and
    kept as a mirror for rollback."""
    data = defaults()
    raw = _docs(settings).get(DOC_KEY, {}, legacy_json=path(settings))
    if isinstance(raw, dict):
        for key in data:
            if key in raw:
                data[key] = raw[key]
    return data


def _num(value, name):
    if value is None or value == "":
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number")
    if out < 0:
        raise ValueError(f"{name} must not be negative")
    return out


def save(settings, update: dict) -> dict:
    """Owner-initiated change. Validates and writes; never called by the gate."""
    with _lock:
        data = load(settings)
        for key in ("application_usd", "episode_default_inr", "project_default_usd", "task_default_usd"):
            if key in update:
                data[key] = _num(update[key], key)
        for key in ("project", "episode", "task", "provider"):
            if key in update:
                if not isinstance(update[key], dict):
                    raise ValueError(f"{key} must be an object of id -> USD limit")
                merged = dict(data.get(key) or {})
                for k, v in update[key].items():
                    val = _num(v, f"{key}.{k}")
                    if val is None:
                        merged.pop(str(k), None)
                    else:
                        merged[str(k)] = val
                data[key] = merged
        if "episode_projects" in update:
            if not isinstance(update["episode_projects"], dict):
                raise ValueError("episode_projects must be an object")
            data["episode_projects"] = {str(k): str(v) for k, v in update["episode_projects"].items() if v}
        _docs(settings).put(DOC_KEY, data, mirror=path(settings))
        return data


def task_of(approval: dict | None, fallback: str = "") -> str:
    m = TASK_TAG.search(str((approval or {}).get("note") or ""))
    return m.group(1) if m else fallback


def _charged(row: dict) -> float:
    if row.get("mock"):
        return 0.0
    return float(row["actual_usd"] if row.get("actual_usd") is not None else (row.get("estimated_usd") or 0))


def limits(settings, data: dict, *, provider: str, episode_id: str, task_id: str) -> list[tuple[str, str, float]]:
    """Applicable (level, label, limit_usd) triples."""
    out = []
    app_limit = data.get("application_usd")
    out.append(("application", "application", float(app_limit if app_limit is not None else settings.budget_usd)))
    project = (data.get("episode_projects") or {}).get(episode_id) if episode_id else None
    if project:
        lim = (data.get("project") or {}).get(project, data.get("project_default_usd"))
        if lim is not None:
            out.append(("project", f"project '{project}'", float(lim)))
    if episode_id:
        lim = (data.get("episode") or {}).get(episode_id)
        if lim is None and data.get("episode_default_inr") is not None:
            lim = float(data["episode_default_inr"]) / float(settings.inr_per_usd or 84.0)
        if lim is not None:
            out.append(("episode", f"episode '{episode_id}'", float(lim)))
    if task_id:
        lim = (data.get("task") or {}).get(task_id, data.get("task_default_usd"))
        if lim is not None:
            out.append(("task", f"task '{task_id}'", float(lim)))
    lim = (data.get("provider") or {}).get(provider)
    if lim is not None:
        out.append(("provider", f"provider '{provider}'", float(lim)))
    return out


def used(db, data: dict, level: str, *, provider: str, episode_id: str, task_id: str,
         exclude_approval: str = "") -> float:
    ledger = db.ledger()
    if level == "application":
        return db.spent_usd()
    if level == "episode":
        return sum(_charged(r) for r in ledger if r.get("episode_id") == episode_id)
    if level == "project":
        project = (data.get("episode_projects") or {}).get(episode_id)
        eps = {e for e, p in (data.get("episode_projects") or {}).items() if p == project}
        return sum(_charged(r) for r in ledger if r.get("episode_id") in eps)
    if level == "provider":
        return sum(_charged(r) for r in ledger if r.get("provider") == provider)
    if level == "task":
        # Anti-splitting: every granted/consumed approval in the task counts at its full
        # approved amount (or its real charge if larger), not just what was charged so far.
        total = 0.0
        for a in db.approvals(status=None):
            if a.get("kind") != "spend" or a["id"] == exclude_approval or a.get("status") not in ("granted", "consumed"):
                continue
            if task_of(a, a["id"]) != task_id:
                continue
            charged = sum(_charged(r) for r in ledger if r.get("approval_id") == a["id"])
            total += max(float(a.get("amount_usd") or 0), charged)
        return total
    return 0.0


def check(settings, db, *, provider: str, operation: str, estimate_usd: float, episode_id: str = "",
          task_id: str = "", exclude_approval: str = "", task_extra_usd: float = 0.0) -> None:
    """Raise BudgetExceeded naming the first level where estimate > remaining."""
    data = load(settings)
    for level, label, limit in limits(settings, data, provider=provider, episode_id=episode_id, task_id=task_id):
        spent = used(db, data, level, provider=provider, episode_id=episode_id, task_id=task_id,
                     exclude_approval=exclude_approval)
        if level == "task":
            spent += task_extra_usd
        if spent + estimate_usd - limit > 1e-9:
            remaining = max(0.0, limit - spent)
            raise BudgetExceeded(
                f"Refusing {provider}.{operation}: {level} budget exceeded ({label}): estimate "
                f"${estimate_usd:.4f} > remaining ${remaining:.4f} of ${limit:.4f}. "
                "Limits are never raised automatically. No request was sent.")


def summary(settings, db) -> dict:
    data = load(settings)
    ledger = db.ledger()
    rate = float(settings.inr_per_usd or 84.0)

    def row(limit, spent):
        return {"limit_usd": None if limit is None else round(limit, 4), "spent_usd": round(spent, 4),
                "remaining_usd": None if limit is None else round(max(0.0, limit - spent), 4),
                "spent_inr": round(spent * rate, 2)}

    app_limit = data["application_usd"] if data["application_usd"] is not None else settings.budget_usd
    out = {"application": row(float(app_limit), db.spent_usd()), "episode": {}, "project": {},
           "provider": {}, "task": {}}
    ep_default = (float(data["episode_default_inr"]) / rate) if data.get("episode_default_inr") is not None else None
    episodes = {r.get("episode_id") for r in ledger if r.get("episode_id")} | set(data.get("episode") or {})
    for e in sorted(episodes):
        lim = (data.get("episode") or {}).get(e, ep_default)
        out["episode"][e] = row(lim, sum(_charged(r) for r in ledger if r.get("episode_id") == e))
    projects = set((data.get("episode_projects") or {}).values()) | set(data.get("project") or {})
    for p in sorted(projects):
        eps = {e for e, pp in (data.get("episode_projects") or {}).items() if pp == p}
        out["project"][p] = row((data.get("project") or {}).get(p, data.get("project_default_usd")),
                                sum(_charged(r) for r in ledger if r.get("episode_id") in eps))
    providers = {r.get("provider") for r in ledger if r.get("provider") and not r.get("mock")} | set(data.get("provider") or {})
    for name in sorted(providers):
        out["provider"][name] = row((data.get("provider") or {}).get(name),
                                    sum(_charged(r) for r in ledger if r.get("provider") == name))
    tasks = set(data.get("task") or {}) | {task_of(a) for a in db.approvals(status=None) if task_of(a)}
    for t in sorted(tasks):
        out["task"][t] = row((data.get("task") or {}).get(t, data.get("task_default_usd")),
                             used(db, data, "task", provider="", episode_id="", task_id=t))
    return {"limits": data, "spend": out, "inr_per_usd": rate}

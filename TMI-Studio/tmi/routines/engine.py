"""Routine store + engine (<data_dir>/routines/routines.json and approvals.json).

Safety rule: a routine never auto-runs a step that needs approval. Steps marked
needs_approval/irreversible, steps whose cost exceeds the routine budget, and anything the
injected runner reports as pending approval are queued for the owner (and notified). Only
RoutineEngine.approve(), called on the owner's behalf, executes them.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import tempfile
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from tmi import paths
from tmi.redact import redact

from .cron import DEFAULT_TZ, CronExpr, get_tz, natural_to_trigger

HISTORY_CAP = 50
MISSED_GRACE = timedelta(hours=12)
MIN_INTERVAL_MINUTES = 15
WEBHOOK_MAX_BYTES = 64 * 1024
WEBHOOK_RATE_PER_MIN = 30
TRIGGER_TYPES = ("cron", "interval", "once", "webhook", "event")
ACTION_KINDS = ("prompt", "skill", "tools")

# runner(request) -> {"ok": bool, "output": str, "cost_inr": float, "pending_approvals": [step, ...]}
# request = {"routine_id", "kind", "prompt"|"skill"|"step", "payload", "policy": {...}}
Runner = Callable[[dict], dict]
# notifier(event, title, body, data) -> None   (e.g. NotificationCenter.notify)
Notifier = Callable[[str, str, str, dict], None]


class RoutineError(ValueError):
    pass


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds") if dt else None


def _dt(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


def _atomic_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def _mock_runner(request: dict) -> dict:
    what = request.get("prompt") or request.get("skill") or (request.get("step") or {}).get("tool")
    return {"ok": True, "output": f"[mock] ran {request.get('kind')}: {str(what)[:80]}", "cost_inr": 0.0}


def render_template(template: str, payload, trigger: dict | None = None) -> str:
    """Fill {{trigger.payload}} and {{trigger.payload.key}} / {{trigger.type}} placeholders."""
    ctx = {"payload": payload, **{k: v for k, v in (trigger or {}).items() if k != "secret"}}

    def sub(m):
        cur = ctx
        for part in m.group(1).split("."):
            if isinstance(cur, dict) and part in cur:
                cur = cur[part]
            else:
                return ""
        return cur if isinstance(cur, str) else json.dumps(cur, ensure_ascii=False)
    return re.sub(r"\{\{\s*trigger\.([\w.]+)\s*\}\}", sub, template or "")


def _filter_match(flt: dict, payload) -> bool:
    if not flt:
        return True
    if not isinstance(payload, dict):
        return False
    for k, want in flt.items():
        have = payload.get(k)
        if isinstance(want, str) and isinstance(have, str):
            if want.lower() not in have.lower():
                return False
        elif have != want:
            return False
    return True


class RoutineEngine:
    def __init__(self, root: Path | str | None = None, *, runner: Runner | None = None,
                 notifier: Notifier | None = None, clock: Callable[[], datetime] | None = None,
                 timezone_name: str = DEFAULT_TZ):
        self.root = Path(root) if root is not None else paths.data_dir() / "routines"
        self.root.mkdir(parents=True, exist_ok=True)
        self.runner = runner or _mock_runner
        self.notifier = notifier
        self.clock = clock or _utcnow
        self.timezone_name = timezone_name
        self._lock = threading.RLock()
        self._running: set[str] = set()
        self._hits: dict[str, deque] = {}
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # ---------------------------------------------------------------- io ---
    def _load(self, name: str) -> dict:
        try:
            return json.loads((self.root / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _routines(self) -> dict:
        return self._load("routines.json")

    def _save_routines(self, data: dict) -> None:
        _atomic_json(self.root / "routines.json", data)

    def _approvals(self) -> dict:
        return self._load("approvals.json")

    def _save_approvals(self, data: dict) -> None:
        _atomic_json(self.root / "approvals.json", data)

    def _notify(self, event: str, title: str, body: str = "", data: dict | None = None) -> None:
        if self.notifier:
            try:
                self.notifier(event, title, body, data or {})
            except Exception:
                pass

    # ---------------------------------------------------------- triggers ---
    def normalize_trigger(self, trig: dict | str) -> dict:
        if isinstance(trig, str):
            trig = {"type": "natural", "text": trig}
        trig = dict(trig or {})
        t = trig.get("type")
        if t == "natural":
            trig = {**natural_to_trigger(trig.get("text", "")), "timezone": trig.get("timezone")}
            t = trig["type"]
        if t not in TRIGGER_TYPES:
            raise RoutineError(f"trigger type must be one of {TRIGGER_TYPES}")
        trig["timezone"] = trig.get("timezone") or self.timezone_name
        get_tz(trig["timezone"])
        if t == "cron":
            CronExpr(trig.get("expr", ""))
        elif t == "interval":
            if int(trig.get("minutes", 0)) < MIN_INTERVAL_MINUTES:
                raise RoutineError(f"interval must be at least {MIN_INTERVAL_MINUTES} minutes")
        elif t == "once":
            self._once_at(trig)
        elif t == "event":
            if not trig.get("event"):
                raise RoutineError("event trigger needs an 'event' name")
            trig.setdefault("filter", {})
        elif t == "webhook":
            trig.setdefault("hmac", False)
        return trig

    def _once_at(self, trig: dict) -> datetime:
        at = datetime.fromisoformat(str(trig.get("at")))
        if at.tzinfo is None:
            at = at.replace(tzinfo=get_tz(trig.get("timezone")))
        return at

    def next_fire(self, trig: dict, after: datetime) -> datetime | None:
        t = trig["type"]
        tz = get_tz(trig.get("timezone"))
        if t == "cron":
            return CronExpr(trig["expr"]).next_after(after.astimezone(tz))
        if t == "interval":
            return after.replace(second=0, microsecond=0) + timedelta(minutes=int(trig["minutes"]))
        if t == "once":
            at = self._once_at(trig)
            return at if at > after else None
        return None  # webhook / event fire on demand

    def preview(self, trig: dict | str, n: int = 5) -> list[str]:
        """Next n fire times (ISO, in the trigger's timezone) for the create wizard."""
        trig = self.normalize_trigger(trig)
        tz = get_tz(trig["timezone"])
        out, cur = [], self.clock()
        for _ in range(n):
            nxt = self.next_fire(trig, cur)
            if not nxt:
                break
            out.append(nxt.astimezone(tz).isoformat(timespec="minutes"))
            cur = nxt
        return out

    # -------------------------------------------------------------- CRUD ---
    def _validate_action(self, action: dict) -> dict:
        action = dict(action or {})
        kind = action.get("kind")
        if kind not in ACTION_KINDS:
            raise RoutineError(f"action kind must be one of {ACTION_KINDS}")
        if kind == "prompt" and not str(action.get("prompt", "")).strip():
            raise RoutineError("prompt action needs a prompt")
        if kind == "skill" and not action.get("skill"):
            raise RoutineError("skill action needs a skill name")
        if kind == "tools":
            steps = action.get("steps") or []
            if not steps or not all(isinstance(s, dict) and s.get("tool") for s in steps):
                raise RoutineError("tools action needs steps with a 'tool'")
        return action

    def create(self, name: str, trigger: dict | str, action: dict, *, budget_inr: float = 0.0,
               missed_policy: str = "skip", overlap: str = "skip", enabled: bool = True,
               owner: str = "owner") -> dict:
        if missed_policy not in ("skip", "run_once"):
            raise RoutineError("missed_policy must be skip or run_once")
        if overlap not in ("skip", "allow"):
            raise RoutineError("overlap must be skip or allow")
        trig = self.normalize_trigger(trigger)
        rid = uuid.uuid4().hex[:12]
        r = {"id": rid, "name": redact(str(name or "Routine")), "owner": owner, "enabled": bool(enabled),
             "trigger": trig, "action": self._validate_action(action), "budget_inr": float(budget_inr),
             "missed_policy": missed_policy, "overlap": overlap, "created": _iso(self.clock()),
             "last_fire": None, "next_fire": None, "history": []}
        if trig["type"] == "webhook":
            r["webhook_secret"] = secrets.token_urlsafe(24)
        nxt = self.next_fire(trig, self.clock())
        r["next_fire"] = _iso(nxt)
        with self._lock:
            data = self._routines()
            data[rid] = r
            self._save_routines(data)
        return self.get(rid)

    def get(self, rid: str, *, reveal_secret: bool = False) -> dict | None:
        r = self._routines().get(rid)
        if not r:
            return None
        r = dict(r)
        if r.get("webhook_secret"):
            r["webhook_path"] = f"/hooks/{rid}/{r['webhook_secret'] if reveal_secret else '<secret>'}"
            if not reveal_secret:
                r.pop("webhook_secret")
        return r

    def list(self) -> list[dict]:
        return [self.get(rid) for rid in sorted(self._routines(), key=lambda k: self._routines()[k]["created"] or "")]

    def update(self, rid: str, **fields) -> dict:
        with self._lock:
            data = self._routines()
            r = data.get(rid)
            if not r:
                raise RoutineError("unknown routine")
            if fields.get("name") is not None:
                r["name"] = redact(str(fields["name"]))
            if fields.get("trigger") is not None:
                r["trigger"] = self.normalize_trigger(fields["trigger"])
                r["next_fire"] = _iso(self.next_fire(r["trigger"], self.clock()))
                if r["trigger"]["type"] == "webhook" and not r.get("webhook_secret"):
                    r["webhook_secret"] = secrets.token_urlsafe(24)
            if fields.get("action") is not None:
                r["action"] = self._validate_action(fields["action"])
            for k in ("budget_inr", "missed_policy", "overlap", "enabled"):
                if fields.get(k) is not None:
                    r[k] = fields[k]
            if fields.get("enabled") and not r.get("next_fire"):
                r["next_fire"] = _iso(self.next_fire(r["trigger"], self.clock()))
            self._save_routines(data)
        return self.get(rid)

    def pause(self, rid: str) -> dict:
        return self.update(rid, enabled=False)

    def resume(self, rid: str) -> dict:
        return self.update(rid, enabled=True)

    def delete(self, rid: str) -> bool:
        with self._lock:
            data = self._routines()
            if rid not in data:
                return False
            del data[rid]
            self._save_routines(data)
        return True

    def history(self, rid: str) -> list[dict]:
        r = self._routines().get(rid)
        return list(reversed(r["history"])) if r else []

    def _record(self, rid: str, entry: dict, *, last_fire: datetime | None = None,
                next_fire: datetime | None | str = "keep") -> None:
        with self._lock:
            data = self._routines()
            r = data.get(rid)
            if not r:
                return
            r["history"] = (r["history"] + [entry])[-HISTORY_CAP:]
            if last_fire:
                r["last_fire"] = _iso(last_fire)
            if next_fire != "keep":
                r["next_fire"] = _iso(next_fire)
                if next_fire is None and r["trigger"]["type"] == "once":
                    r["enabled"] = False
            self._save_routines(data)

    # ------------------------------------------------------------- firing ---
    def _queue_approval(self, r: dict, step: dict, payload, reason: str, run_id: str) -> dict:
        aid = uuid.uuid4().hex[:12]
        item = {"id": aid, "routine_id": r["id"], "routine_name": r["name"], "run_id": run_id,
                "step": json.loads(redact(json.dumps(step))), "payload": payload, "reason": reason,
                "status": "pending", "created": _iso(self.clock())}
        with self._lock:
            data = self._approvals()
            data[aid] = item
            self._save_approvals(data)
        self._notify("approval_waiting", f"Routine '{r['name']}' needs approval",
                     f"{step.get('tool') or step.get('summary') or 'an action'}: {reason}",
                     {"approval_id": aid, "routine_id": r["id"]})
        return item

    def _gate(self, r: dict, step: dict) -> str | None:
        if step.get("needs_approval") or step.get("irreversible"):
            return "needs owner approval (irreversible or approval-required)"
        if float(step.get("cost_inr", 0) or 0) > float(r.get("budget_inr", 0) or 0):
            return f"cost exceeds routine budget (₹{r.get('budget_inr', 0)})"
        return None

    def fire(self, rid: str, payload=None, *, reason: str = "manual") -> dict:
        """Fire a routine now (run-now, schedule, webhook or event). Approval-gated work is queued."""
        r = self._routines().get(rid)
        if not r:
            raise RoutineError("unknown routine")
        run_id = uuid.uuid4().hex[:10]
        started = self.clock()
        with self._lock:
            if rid in self._running and r.get("overlap") == "skip":
                entry = {"run_id": run_id, "at": _iso(started), "reason": reason, "status": "skipped_overlap"}
                self._record(rid, entry)
                return entry
            self._running.add(rid)
        policy = {"require_confirm_irreversible": True, "auto_approve": False,
                  "max_cost_inr": float(r.get("budget_inr", 0) or 0), "local_or_free_only": not r.get("budget_inr")}
        action, queued, outputs, cost, ok = r["action"], [], [], 0.0, True
        try:
            if action["kind"] == "tools":
                steps = action["steps"]
                for i, step in enumerate(steps):
                    why = self._gate(r, step)
                    if why:
                        # Pause the chain: this step and the rest wait for the owner.
                        queued.append(self._queue_approval(r, {**step, "remaining": steps[i + 1:]}, payload, why, run_id))
                        break
                    res = self.runner({"routine_id": rid, "kind": "tools", "step": step, "payload": payload,
                                       "policy": policy}) or {}
                    outputs.append(res.get("output", ""))
                    cost += float(res.get("cost_inr", 0) or 0)
                    for pend in res.get("pending_approvals") or []:
                        queued.append(self._queue_approval(r, pend, payload, "runner requested approval", run_id))
                    if not res.get("ok", True):
                        ok = False
                        break
            else:
                req = {"routine_id": rid, "kind": action["kind"], "payload": payload, "policy": policy}
                if action["kind"] == "prompt":
                    req["prompt"] = render_template(action["prompt"], payload, r["trigger"])
                else:
                    req["skill"] = action["skill"]
                    req["inputs"] = {**(action.get("inputs") or {}), "trigger_payload": payload}
                res = self.runner(req) or {}
                outputs.append(res.get("output", ""))
                cost = float(res.get("cost_inr", 0) or 0)
                ok = bool(res.get("ok", True))
                for pend in res.get("pending_approvals") or []:
                    queued.append(self._queue_approval(r, pend, payload, "runner requested approval", run_id))
        except Exception as e:
            ok, outputs = False, outputs + [f"error: {e}"]
        finally:
            with self._lock:
                self._running.discard(rid)
        status = "failed" if not ok else ("waiting_approval" if queued else "ok")
        entry = {"run_id": run_id, "at": _iso(started), "reason": reason, "status": status,
                 "output": redact("\n".join(o for o in outputs if o))[:2000], "cost_inr": round(cost, 2),
                 "approvals": [q["id"] for q in queued]}
        self._record(rid, entry, last_fire=started)
        if status == "ok" and entry["output"]:
            self._notify("routine_output", f"Routine '{r['name']}' finished", entry["output"][:300], {"routine_id": rid})
        elif status == "failed":
            self._notify("task_failed", f"Routine '{r['name']}' failed", entry["output"][:300], {"routine_id": rid})
        return entry

    def tick(self, now: datetime | None = None) -> list[dict]:
        """Fire every due time-based routine once. Missed runs older than MISSED_GRACE follow the
        routine's missed_policy (skip, or run once). Never catches up more than one run."""
        now = now or self.clock()
        fired = []
        for rid, r in list(self._routines().items()):
            if not r.get("enabled") or r["trigger"]["type"] not in ("cron", "interval", "once"):
                continue
            due = _dt(r.get("next_fire"))
            if not due or due > now:
                continue
            nxt = self.next_fire(r["trigger"], now)
            if now - due > MISSED_GRACE and r.get("missed_policy") == "skip":
                self._record(rid, {"at": _iso(now), "reason": "schedule", "status": "missed_skipped",
                                   "due": _iso(due)}, next_fire=nxt)
                continue
            entry = self.fire(rid, {"scheduled_for": _iso(due)}, reason="schedule")
            self._record_next(rid, nxt)
            fired.append(entry)
        return fired

    def _record_next(self, rid: str, nxt: datetime | None) -> None:
        with self._lock:
            data = self._routines()
            if rid in data:
                data[rid]["next_fire"] = _iso(nxt)
                if nxt is None and data[rid]["trigger"]["type"] == "once":
                    data[rid]["enabled"] = False
                self._save_routines(data)

    def emit_event(self, event: str, payload: dict | None = None) -> list[dict]:
        """Fire routines whose event trigger matches (name + payload filter)."""
        out = []
        for rid, r in list(self._routines().items()):
            t = r["trigger"]
            if r.get("enabled") and t["type"] == "event" and t.get("event") == event \
                    and _filter_match(t.get("filter") or {}, payload or {}):
                out.append(self.fire(rid, payload, reason=f"event:{event}"))
        return out

    def handle_webhook(self, rid: str, secret: str, body: bytes, signature: str | None = None) -> dict:
        """Verify and fire a webhook routine. Raises RoutineError with an http-ish code attribute."""
        r = self._routines().get(rid)
        if not r or r["trigger"]["type"] != "webhook" or not r.get("enabled"):
            raise _http(404, "unknown webhook")
        if not hmac.compare_digest(str(secret), str(r.get("webhook_secret", ""))):
            raise _http(404, "unknown webhook")
        if len(body or b"") > WEBHOOK_MAX_BYTES:
            raise _http(413, "payload too large")
        if r["trigger"].get("hmac"):
            want = hmac.new(r["webhook_secret"].encode(), body or b"", hashlib.sha256).hexdigest()
            got = (signature or "").removeprefix("sha256=")
            if not hmac.compare_digest(want, got):
                raise _http(401, "bad signature")
        q = self._hits.setdefault(rid, deque())
        t = time.monotonic()
        while q and t - q[0] > 60:
            q.popleft()
        if len(q) >= WEBHOOK_RATE_PER_MIN:
            raise _http(429, "rate limited")
        q.append(t)
        try:
            payload = json.loads(body.decode("utf-8")) if body else {}
        except (ValueError, UnicodeDecodeError):
            payload = {"raw": body.decode("utf-8", errors="replace")}
        return self.fire(rid, payload, reason="webhook")

    # ---------------------------------------------------------- approvals ---
    def list_approvals(self, status: str | None = "pending") -> list[dict]:
        items = list(self._approvals().values())
        return [a for a in items if status is None or a["status"] == status]

    def approve(self, aid: str, *, approver: str = "owner") -> dict:
        """Owner approved: execute the queued step (and any remaining chain) via the runner."""
        with self._lock:
            data = self._approvals()
            a = data.get(aid)
            if not a or a["status"] != "pending":
                raise RoutineError("no pending approval with that id")
            a["status"] = "approved"
            a["decided_by"], a["decided_at"] = approver, _iso(self.clock())
            self._save_approvals(data)
        step = dict(a["step"])
        remaining = step.pop("remaining", [])
        res = self.runner({"routine_id": a["routine_id"], "kind": "tools", "step": step, "payload": a["payload"],
                           "policy": {"approved_by": approver, "auto_approve": False}}) or {}
        outputs = [res.get("output", "")]
        r = self._routines().get(a["routine_id"])
        queued = []
        if r and res.get("ok", True):
            for i, nxt in enumerate(remaining):
                why = self._gate(r, nxt)
                if why:
                    queued.append(self._queue_approval(r, {**nxt, "remaining": remaining[i + 1:]}, a["payload"], why, a["run_id"]))
                    break
                rr = self.runner({"routine_id": a["routine_id"], "kind": "tools", "step": nxt, "payload": a["payload"],
                                  "policy": {"auto_approve": False}}) or {}
                outputs.append(rr.get("output", ""))
        result = {"approval_id": aid, "ok": bool(res.get("ok", True)),
                  "output": redact("\n".join(o for o in outputs if o))[:2000], "queued": [q["id"] for q in queued]}
        with self._lock:
            data = self._approvals()
            data[aid]["result"] = result
            data[aid]["status"] = "done" if result["ok"] else "failed"
            self._save_approvals(data)
        if r:
            self._record(r["id"], {"run_id": a["run_id"], "at": _iso(self.clock()), "reason": "approved",
                                   "status": data[aid]["status"], "output": result["output"]})
        return result

    def reject(self, aid: str, *, approver: str = "owner") -> dict:
        with self._lock:
            data = self._approvals()
            a = data.get(aid)
            if not a or a["status"] != "pending":
                raise RoutineError("no pending approval with that id")
            a.update({"status": "rejected", "decided_by": approver, "decided_at": _iso(self.clock())})
            self._save_approvals(data)
        return a

    # ------------------------------------------------------------ thread ---
    def start(self, interval_seconds: float = 30.0) -> None:
        """Background ticking thread (desktop mode). Server mode should call tick() from the
        scheduler process that holds the leader lock instead."""
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()

        def loop():
            while not self._stop.wait(interval_seconds):
                try:
                    self.tick()
                except Exception:
                    pass
        self._thread = threading.Thread(target=loop, name="routines", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)


def _http(code: int, msg: str) -> RoutineError:
    e = RoutineError(msg)
    e.status_code = code
    return e


_default: RoutineEngine | None = None
_default_lock = threading.Lock()


def default_engine() -> RoutineEngine:
    global _default
    with _default_lock:
        if _default is None:
            _default = RoutineEngine()
        return _default

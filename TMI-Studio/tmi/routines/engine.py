"""Routine store + engine (application DB json_documents "routines/{routines,approvals,idempotency,filewatch}.json";
the JSON files under <data_dir>/routines are imported once and kept as rollback mirrors).

Flow of one run:  trigger -> context -> condition -> action (agent / skill / tool steps) ->
validate -> record + notify.

Triggers
    time       once | daily | weekly | monthly | cron (5-field) | interval, each with a timezone
    event      app events (task_failed, approval_pending, any event-bus topic) + payload filter
    webhook    POST /hooks/{id}/{secret} (per-routine secret) + optional HMAC-SHA256 (X-Signature-256)
    file       a new file appears in a watched folder (polling; pattern, recursive, settle time)
    condition  any trigger may carry a safe expression on its payload (see conditions.py)

Reliability: persistent JSON store (survives restart; missed runs follow missed_policy),
idempotency keys (duplicate deliveries never run twice), per-routine rate limits, retries with
backoff, per-run timeouts, overlap protection, history.

Safety rule: a routine never auto-runs a step that needs approval. Steps marked
needs_approval/irreversible, steps whose cost exceeds the routine budget (0 = free/local only),
and anything the injected runner reports as pending approval are queued for the owner (and
notified). Only RoutineEngine.approve(), called on the owner's behalf, executes them.
"""

from __future__ import annotations

import fnmatch
import hashlib
import hmac
import json
import logging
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

from .conditions import ConditionError, compile_condition, evaluate
from .cron import DEFAULT_TZ, CronExpr, get_tz, natural_to_trigger

log = logging.getLogger("tmi.routines")

HISTORY_CAP = 50
MISSED_GRACE = timedelta(hours=12)
MIN_INTERVAL_MINUTES = 15
WEBHOOK_MAX_BYTES = 64 * 1024
WEBHOOK_RATE_PER_MIN = 30
WEBHOOK_MAX_SKEW_SECONDS = 300
IDEMPOTENCY_CAP = 500
IDEMPOTENCY_TTL = timedelta(days=7)
DEFAULT_TIMEOUT_SECONDS = 1800.0
MAX_RETRIES = 5
MAX_FILES_SCANNED = 5000
INR_PER_USD = 84.0
TIME_TYPES = ("cron", "interval", "once", "daily", "weekly", "monthly")
TRIGGER_TYPES = TIME_TYPES + ("webhook", "event", "file")
ACTION_KINDS = ("prompt", "skill", "tools")
RUN_STATUSES = ("ok", "failed", "waiting_approval", "timeout", "invalid")
IDEMPOTENCY_HEADERS = ("idempotency-key", "x-idempotency-key", "x-delivery-id", "x-github-delivery",
                       "x-request-id")
_TEMP_SUFFIXES = (".tmp", ".part", ".crdownload", ".partial", ".download")
_DOW = {d: i for i, d in enumerate(("sun", "mon", "tue", "wed", "thu", "fri", "sat"))}

# runner(request) -> {"ok": bool, "output": str, "cost_inr": float, "pending_approvals": [step, ...],
#                     "waiting": bool}   ("waiting": the run paused for the owner elsewhere, e.g. chat)
# request = {"routine_id", "kind", "prompt"|"skill"|"step", "payload", "policy": {...}, "context": {...}}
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
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        for attempt in range(10):  # Windows/OneDrive can briefly lock the target
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(0.05 * (attempt + 1))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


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


def app_event_aliases(topic: str) -> list[str]:
    """Friendly app-event names for raw event-bus topics (queue jobs publish e.g. 'job.job.failed')."""
    t = (topic or "").lower()
    out = []
    if t in ("task_failed", "task.failed") or (t.startswith("job.") and t.endswith(".failed")):
        out.append("task_failed")
    if t in ("task_done", "task.completed") or (t.startswith("job.") and t.endswith(".succeeded")):
        out.append("task_done")
    if t in ("approval_pending", "approval.pending", "approval.requested", "approval.created"):
        out.append("approval_pending")
    return [a for a in out if a != topic]


def _hm(text) -> tuple[int, int]:
    from tmi.scheduler import _parse_time
    try:
        return _parse_time(str(text or "09:00"), bare_ok=True)
    except ValueError as e:
        raise RoutineError(str(e)) from None


class RoutineEngine:
    def __init__(self, root: Path | str | None = None, *, runner: Runner | None = None,
                 notifier: Notifier | None = None, clock: Callable[[], datetime] | None = None,
                 timezone_name: str = DEFAULT_TZ, worker=None, sleep: Callable[[float], None] | None = None):
        self.root = Path(root) if root is not None else paths.data_dir() / "routines"
        self.root.mkdir(parents=True, exist_ok=True)
        self.runner = runner or _mock_runner
        self.notifier = notifier
        self.clock = clock or _utcnow
        self.timezone_name = timezone_name
        self._lock = threading.RLock()
        self._running: set[str] = set()
        self._hits: dict[str, deque] = {}
        self._halt = threading.Event()
        self._sleep = sleep
        self._worker = worker
        self._jobs: list[str] = []
        self._inflight: set[threading.Thread] = set()
        self._bus_unsub: Callable[[], None] | None = None
        self._event_cache: tuple[float, set[str]] = (-1.0, set())
        self._approval_listeners: list[Callable[[str, dict], None]] = []  # the one inbox (tmi.approval_inbox)

    def add_approval_listener(self, fn: Callable[[str, dict], None]) -> None:
        self._approval_listeners.append(fn)

    def _approval_changed(self, item: dict) -> None:
        for fn in list(self._approval_listeners):
            try:
                fn(item.get("status", ""), dict(item))
            except Exception:  # noqa: BLE001 - observers never break routines
                pass

    # ---------------------------------------------------------------- io ---
    # Storage: the application DB (json_documents "routines/<file>"); each <root>/<file>.json is imported
    # once and then kept as a mirror for rollback (tmi.db_core.docstore).
    def _docs(self):
        from tmi.db_core import app_db_path, docstore_for
        base = self.root.parent if self.root.name == "routines" else self.root
        return docstore_for(app_db_path(base))

    def _doc_key(self, name: str) -> str:
        return "routines/" + name if self.root.name == "routines" else f"routines[{self.root.name}]/{name}"

    def _load(self, name: str) -> dict:
        data = self._docs().get(self._doc_key(name), {}, legacy_json=self.root / name)
        return data if isinstance(data, dict) else {}

    def _save(self, name: str, data: dict) -> None:
        self._docs().put(self._doc_key(name), data, mirror=self.root / name)

    def _routines(self) -> dict:
        return self._load("routines.json")

    def _save_routines(self, data: dict) -> None:
        self._save("routines.json", data)

    def _approvals(self) -> dict:
        return self._load("approvals.json")

    def _save_approvals(self, data: dict) -> None:
        self._save("approvals.json", data)

    def _notify(self, event: str, title: str, body: str = "", data: dict | None = None) -> None:
        if self.notifier:
            try:
                self.notifier(event, title, body, data or {})
            except Exception:  # noqa: BLE001
                log.exception("routine notification failed")

    # ---------------------------------------------------------- triggers ---
    def normalize_trigger(self, trig: dict | str) -> dict:
        if isinstance(trig, str):
            trig = {"type": "natural", "text": trig}
        trig = dict(trig or {})
        t = trig.get("type")
        if t == "natural":
            try:
                trig = {**natural_to_trigger(trig.get("text", "")), "timezone": trig.get("timezone")}
            except ValueError as e:
                raise RoutineError(str(e)) from None
            t = trig["type"]
        if t not in TRIGGER_TYPES:
            raise RoutineError(f"trigger type must be one of {TRIGGER_TYPES}")
        trig["timezone"] = trig.get("timezone") or self.timezone_name
        try:
            get_tz(trig["timezone"])
        except ValueError as e:
            raise RoutineError(str(e)) from None
        try:
            if t == "cron":
                CronExpr(trig.get("expr", ""))
            elif t == "interval":
                if int(trig.get("minutes", 0)) < MIN_INTERVAL_MINUTES:
                    raise RoutineError(f"interval must be at least {MIN_INTERVAL_MINUTES} minutes")
            elif t == "once":
                self._once_at(trig)
            elif t == "daily":
                h, m = _hm(trig.get("time"))
                trig.update(time=f"{h:02d}:{m:02d}", expr=f"{m} {h} * * *")
            elif t == "weekly":
                days = trig.get("days") or [trig.get("day", "mon")]
                days = days if isinstance(days, list) else [days]
                nums = []
                for d in days:
                    key = str(d).strip().lower()[:3]
                    if key in _DOW:
                        nums.append(_DOW[key])
                    elif key.isdigit() and 0 <= int(key) <= 6:
                        nums.append(int(key))
                    else:
                        raise RoutineError(f"bad weekday {d!r}")
                h, m = _hm(trig.get("time"))
                names = sorted(set(nums))
                trig.update(time=f"{h:02d}:{m:02d}", days=[k for k, v in _DOW.items() if v in names],
                            expr=f"{m} {h} * * {','.join(str(n) for n in names)}")
                trig.pop("day", None)
            elif t == "monthly":
                day = int(trig.get("day", 1))
                if not 1 <= day <= 31:
                    raise RoutineError("monthly day must be 1..31")
                h, m = _hm(trig.get("time"))
                trig.update(day=day, time=f"{h:02d}:{m:02d}", expr=f"{m} {h} {day} * *")
            elif t == "event":
                if not trig.get("event"):
                    raise RoutineError("event trigger needs an 'event' name")
                trig.setdefault("filter", {})
            elif t == "webhook":
                # The path secret always authenticates; set hmac=true to also require a signature.
                # (Default stays off for existing callers, see tests/test_v1_wiring.py.)
                trig["hmac"] = bool(trig.get("hmac", False))
            elif t == "file":
                folder = Path(str(trig.get("path") or "")).expanduser()
                if not str(trig.get("path") or "").strip() or not folder.is_dir():
                    raise RoutineError("file trigger needs an existing folder 'path'")
                trig["path"] = str(folder.resolve())
                trig["pattern"] = str(trig.get("pattern") or "*")
                trig["recursive"] = bool(trig.get("recursive", False))
                trig["settle_seconds"] = max(0.0, float(trig.get("settle_seconds", 2.0)))
                trig["include_existing"] = bool(trig.get("include_existing", False))
        except (TypeError, ValueError) as e:
            if isinstance(e, RoutineError):
                raise
            raise RoutineError(str(e)) from None
        return trig

    def _once_at(self, trig: dict) -> datetime:
        at = datetime.fromisoformat(str(trig.get("at")))
        if at.tzinfo is None:
            at = at.replace(tzinfo=get_tz(trig.get("timezone")))
        return at

    def next_fire(self, trig: dict, after: datetime) -> datetime | None:
        t = trig["type"]
        tz = get_tz(trig.get("timezone"))
        if t in ("cron", "daily", "weekly", "monthly"):
            return CronExpr(trig["expr"]).next_after(after.astimezone(tz))
        if t == "interval":
            return after.replace(second=0, microsecond=0) + timedelta(minutes=int(trig["minutes"]))
        if t == "once":
            at = self._once_at(trig)
            return at if at > after else None
        return None  # webhook / event / file fire on demand

    def preview(self, trig: dict | str, n: int = 5) -> list[str]:
        """Next n fire times (ISO, in the trigger's timezone) for the create wizard."""
        trig = self.normalize_trigger(trig)
        tz = get_tz(trig["timezone"])
        out, cur = [], self.clock()
        for _ in range(max(0, min(int(n), 50))):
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
        if action.get("engine") not in (None, "auto", "agent", "orchestrator"):
            raise RoutineError("action engine must be auto, agent or orchestrator")
        return action

    def _validate_options(self, opts: dict) -> dict:
        out = {}
        if opts.get("missed_policy") is not None:
            if opts["missed_policy"] not in ("skip", "run_once"):
                raise RoutineError("missed_policy must be skip or run_once")
            out["missed_policy"] = opts["missed_policy"]
        if opts.get("overlap") is not None:
            if opts["overlap"] not in ("skip", "allow"):
                raise RoutineError("overlap must be skip or allow")
            out["overlap"] = opts["overlap"]
        if opts.get("budget_inr") is not None:
            if float(opts["budget_inr"]) < 0:
                raise RoutineError("budget_inr must be >= 0 (0 = free/local only)")
            out["budget_inr"] = float(opts["budget_inr"])
        if "condition" in opts and opts["condition"] is not None:
            cond = str(opts["condition"]).strip()
            if cond:
                try:
                    compile_condition(cond)
                except ConditionError as e:
                    raise RoutineError(str(e)) from None
            out["condition"] = cond
        if opts.get("retries") is not None:
            n = int(opts["retries"])
            if not 0 <= n <= MAX_RETRIES:
                raise RoutineError(f"retries must be 0..{MAX_RETRIES}")
            out["retries"] = n
        if opts.get("retry_backoff_seconds") is not None:
            out["retry_backoff_seconds"] = max(0.0, min(3600.0, float(opts["retry_backoff_seconds"])))
        if opts.get("timeout_seconds") is not None:
            v = float(opts["timeout_seconds"])
            if not 0 < v <= 24 * 3600:
                raise RoutineError("timeout_seconds must be between 0 and 86400")
            out["timeout_seconds"] = v
        if "rate_limit" in opts and opts["rate_limit"] is not None:
            rl = opts["rate_limit"] or {}
            if rl:
                mx, per = int(rl.get("max_runs", 0)), float(rl.get("per_seconds", 0))
                if mx < 1 or per <= 0:
                    raise RoutineError("rate_limit needs max_runs >= 1 and per_seconds > 0")
                out["rate_limit"] = {"max_runs": mx, "per_seconds": per}
            else:
                out["rate_limit"] = None
        if "validate" in opts and opts["validate"] is not None:
            v = dict(opts["validate"] or {})
            unknown = set(v) - {"non_empty", "min_chars", "must_include", "must_not_include", "condition"}
            if unknown:
                raise RoutineError(f"unknown validate keys {sorted(unknown)}")
            if v.get("condition"):
                try:
                    compile_condition(v["condition"])
                except ConditionError as e:
                    raise RoutineError(str(e)) from None
            out["validate"] = v
        return out

    def create(self, name: str, trigger: dict | str, action: dict, *, budget_inr: float = 0.0,
               missed_policy: str = "skip", overlap: str = "skip", enabled: bool = True,
               owner: str = "owner", condition: str | None = None, retries: int = 0,
               retry_backoff_seconds: float = 5.0, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
               rate_limit: dict | None = None, validate: dict | None = None) -> dict:
        opts = self._validate_options({
            "missed_policy": missed_policy, "overlap": overlap, "budget_inr": budget_inr, "condition": condition or "",
            "retries": retries, "retry_backoff_seconds": retry_backoff_seconds, "timeout_seconds": timeout_seconds,
            "rate_limit": rate_limit or {}, "validate": validate or {}})
        trig = self.normalize_trigger(trigger)
        rid = uuid.uuid4().hex[:12]
        r = {"id": rid, "name": redact(str(name or "Routine")), "owner": owner, "enabled": bool(enabled),
             "paused": False, "trigger": trig, "action": self._validate_action(action), **opts,
             "created": _iso(self.clock()), "last_fire": None, "next_fire": None, "history": []}
        if trig["type"] == "webhook":
            r["webhook_secret"] = secrets.token_urlsafe(24)
        r["next_fire"] = _iso(self.next_fire(trig, self.clock()))
        with self._lock:
            data = self._routines()
            data[rid] = r
            self._save_routines(data)
        if trig["type"] == "file":
            self._baseline_files(rid, trig)
        return self.get(rid)

    def get(self, rid: str, *, reveal_secret: bool = False) -> dict | None:
        r = self._routines().get(rid)
        if not r:
            return None
        return self._public(r, reveal_secret)

    @staticmethod
    def _public(r: dict, reveal_secret: bool = False) -> dict:
        r = dict(r)
        if r.get("webhook_secret"):
            r["webhook_path"] = f"/hooks/{r['id']}/{r['webhook_secret'] if reveal_secret else '<secret>'}"
            if not reveal_secret:
                r.pop("webhook_secret")
        return r

    def list(self) -> list[dict]:
        data = self._routines()
        return [self._public(data[k]) for k in sorted(data, key=lambda k: data[k].get("created") or "")]

    def update(self, rid: str, **fields) -> dict:
        new_file_trigger = None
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
                if r["trigger"]["type"] == "file":
                    new_file_trigger = r["trigger"]
            if fields.get("action") is not None:
                r["action"] = self._validate_action(fields["action"])
            r.update(self._validate_options({k: fields.get(k) for k in (
                "budget_inr", "missed_policy", "overlap", "condition", "retries", "retry_backoff_seconds",
                "timeout_seconds", "rate_limit", "validate")}))
            if fields.get("enabled") is not None:
                was = bool(r.get("enabled"))
                r["enabled"] = bool(fields["enabled"])
                if r["enabled"]:
                    r["paused"] = False
                    if not was or not r.get("next_fire"):
                        # Re-enabled: schedule from now; the disabled period is not caught up.
                        r["next_fire"] = _iso(self.next_fire(r["trigger"], self.clock()))
            if fields.get("paused") is not None:
                r["paused"] = bool(fields["paused"])
            self._save_routines(data)
        if new_file_trigger:
            self._baseline_files(rid, new_file_trigger)
        return self.get(rid)

    def pause(self, rid: str) -> dict:
        return self.update(rid, enabled=False, paused=True)

    def resume(self, rid: str) -> dict:
        return self.update(rid, enabled=True, paused=False)

    def enable(self, rid: str) -> dict:
        return self.update(rid, enabled=True)

    def disable(self, rid: str) -> dict:
        return self.update(rid, enabled=False, paused=False)

    def rotate_secret(self, rid: str) -> dict:
        with self._lock:
            data = self._routines()
            r = data.get(rid)
            if not r or r["trigger"]["type"] != "webhook":
                raise RoutineError("unknown webhook routine")
            r["webhook_secret"] = secrets.token_urlsafe(24)
            self._save_routines(data)
        return self.get(rid, reveal_secret=True)

    def delete(self, rid: str) -> bool:
        with self._lock:
            data = self._routines()
            if rid not in data:
                return False
            del data[rid]
            self._save_routines(data)
            for name in ("idempotency.json", "filewatch.json"):
                side = self._load(name)
                if side.pop(rid, None) is not None:
                    self._save(name, side)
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

    # -------------------------------------------------------- idempotency ---
    def _claim_key(self, rid: str, key: str, run_id: str) -> str | None:
        """Reserve an idempotency key. Returns the earlier run id if the key was already used."""
        key = str(key)[:200]
        now = self.clock()
        with self._lock:
            data = self._load("idempotency.json")
            keys = data.setdefault(rid, {})
            prev = keys.get(key)
            if prev and now - _dt(prev["at"]) <= IDEMPOTENCY_TTL:
                return prev["run_id"]
            keys[key] = {"run_id": run_id, "at": _iso(now)}
            cutoff = now - IDEMPOTENCY_TTL
            live = sorted(((k, v) for k, v in keys.items() if _dt(v["at"]) >= cutoff), key=lambda kv: kv[1]["at"])
            data[rid] = dict(live[-IDEMPOTENCY_CAP:])
            self._save("idempotency.json", data)
        return None

    def _rate_limited(self, r: dict, now: datetime) -> bool:
        rl = r.get("rate_limit")
        if not rl:
            return False
        since = now - timedelta(seconds=float(rl["per_seconds"]))
        n = sum(1 for h in r.get("history", []) if h.get("status") in RUN_STATUSES and h.get("at")
                and _dt(h["at"]) >= since)
        return n >= int(rl["max_runs"])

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
        self._approval_changed(item)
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

    def _call(self, req: dict, timeout: float | None) -> dict:
        """Run the runner with a timeout (the runner keeps a daemon thread if it overruns)."""
        if not timeout or timeout <= 0:
            return self.runner(req) or {}
        box: dict = {}

        def target():
            try:
                box["res"] = self.runner(req) or {}
            except BaseException as e:  # noqa: BLE001
                box["err"] = e
        t = threading.Thread(target=target, name=f"routine-run-{req.get('routine_id')}", daemon=True)
        t.start()
        t.join(timeout)
        if t.is_alive():
            raise TimeoutError(f"timed out after {timeout:g}s")
        if "err" in box:
            raise box["err"]
        return box["res"]

    def _context(self, r: dict, payload, reason: str, now: datetime) -> dict:
        trig = {k: v for k, v in r["trigger"].items() if k not in ("secret",)}
        return {"payload": payload if payload is not None else {}, "trigger": {**trig, "reason": reason},
                "routine": {"id": r["id"], "name": r["name"]}, "now": _iso(now)}

    def _run_action(self, r: dict, payload, policy: dict, run_id: str, context: dict) -> dict:
        """One attempt. Returns {ok, outputs, cost, queued, waiting, status}."""
        action, queued, outputs, cost, ok, waiting = r["action"], [], [], 0.0, True, False
        timeout = float(r.get("timeout_seconds") or DEFAULT_TIMEOUT_SECONDS)
        base = {"routine_id": r["id"], "routine_name": r["name"], "run_id": run_id, "payload": payload,
                "policy": policy, "context": context, "engine": action.get("engine", "auto"),
                "agent_id": action.get("agent_id", "")}
        status = None
        try:
            if action["kind"] == "tools":
                steps = action["steps"]
                for i, step in enumerate(steps):
                    why = self._gate(r, step)
                    if why:
                        # Pause the chain: this step and the rest wait for the owner.
                        queued.append(self._queue_approval(r, {**step, "remaining": steps[i + 1:]}, payload, why, run_id))
                        break
                    res = self._call({**base, "kind": "tools", "step": step}, timeout)
                    outputs.append(res.get("output", ""))
                    cost += float(res.get("cost_inr", 0) or 0)
                    waiting = waiting or bool(res.get("waiting"))
                    for pend in res.get("pending_approvals") or []:
                        queued.append(self._queue_approval(r, pend, payload, "runner requested approval", run_id))
                    if not res.get("ok", True):
                        ok = False
                        break
            else:
                req = {**base, "kind": action["kind"]}
                if action["kind"] == "prompt":
                    req["prompt"] = render_template(action["prompt"], payload, r["trigger"])
                else:
                    req["skill"] = action["skill"]
                    req["inputs"] = {**(action.get("inputs") or {}), "trigger_payload": payload}
                res = self._call(req, timeout)
                outputs.append(res.get("output", ""))
                cost = float(res.get("cost_inr", 0) or 0)
                ok = bool(res.get("ok", True))
                waiting = bool(res.get("waiting"))
                for pend in res.get("pending_approvals") or []:
                    queued.append(self._queue_approval(r, pend, payload, "runner requested approval", run_id))
        except TimeoutError as e:
            ok, status, outputs = False, "timeout", outputs + [f"error: {e}"]
        except Exception as e:  # noqa: BLE001
            ok, outputs = False, outputs + [f"error: {e}"]
        return {"ok": ok, "outputs": outputs, "cost": cost, "queued": queued, "waiting": waiting, "status": status}

    @staticmethod
    def _validate_output(r: dict, output: str, payload) -> str | None:
        v = r.get("validate") or {}
        if not v:
            return None
        text = output or ""
        if v.get("non_empty") and not text.strip():
            return "output is empty"
        if v.get("min_chars") and len(text.strip()) < int(v["min_chars"]):
            return f"output shorter than {int(v['min_chars'])} characters"
        for s in v.get("must_include") or []:
            if str(s).lower() not in text.lower():
                return f"output does not mention {s!r}"
        for s in v.get("must_not_include") or []:
            if str(s).lower() in text.lower():
                return f"output mentions forbidden {s!r}"
        if v.get("condition"):
            try:
                if not evaluate(v["condition"], {"output": text, "payload": payload}):
                    return "validation condition is false"
            except ConditionError as e:
                return str(e)
        return None

    def _wait(self, seconds: float) -> bool:
        """Backoff between retries. Returns False when the engine is stopping."""
        if seconds <= 0:
            return not self._halt.is_set()
        if self._sleep:
            self._sleep(seconds)
            return not self._halt.is_set()
        return not self._halt.wait(seconds)

    def fire(self, rid: str, payload=None, *, reason: str = "manual", idempotency_key: str | None = None,
             check_condition: bool = True) -> dict:
        """Fire a routine now (run-now, schedule, webhook, event or file). Approval-gated work is queued."""
        r = self._routines().get(rid)
        if not r:
            raise RoutineError("unknown routine")
        run_id = uuid.uuid4().hex[:10]
        started = self.clock()
        if idempotency_key:
            prev = self._claim_key(rid, idempotency_key, run_id)
            if prev:
                return {"run_id": prev, "at": _iso(started), "reason": reason, "status": "duplicate",
                        "duplicate": True}
        if reason != "run_now" and self._rate_limited(r, started):
            entry = {"run_id": run_id, "at": _iso(started), "reason": reason, "status": "rate_limited"}
            self._record(rid, entry)
            return entry
        with self._lock:
            if rid in self._running and r.get("overlap") == "skip":
                entry = {"run_id": run_id, "at": _iso(started), "reason": reason, "status": "skipped_overlap"}
                self._record(rid, entry)
                return entry
            self._running.add(rid)
        try:
            context = self._context(r, payload, reason, started)
            cond = (r.get("condition") or "").strip()
            if cond and check_condition:
                try:
                    passed = evaluate(cond, context)
                except ConditionError as e:
                    entry = {"run_id": run_id, "at": _iso(started), "reason": reason, "status": "condition_error",
                             "output": redact(str(e))[:500]}
                    self._record(rid, entry)
                    return entry
                if not passed:
                    entry = {"run_id": run_id, "at": _iso(started), "reason": reason, "status": "condition_false"}
                    self._record(rid, entry)
                    return entry
            budget = float(r.get("budget_inr", 0) or 0)
            policy = {"require_confirm_irreversible": True, "auto_approve": False, "max_cost_inr": budget,
                      "max_cost_usd": round(budget / INR_PER_USD, 4), "local_or_free_only": not budget}
            max_attempts = 1 + int(r.get("retries", 0) or 0)
            backoff = float(r.get("retry_backoff_seconds", 5.0) or 0)
            all_out, cost, attempt, res = [], 0.0, 0, {}
            for attempt in range(1, max_attempts + 1):
                res = self._run_action(r, payload, policy, run_id, context)
                cost += res["cost"]
                outs = [o for o in res["outputs"] if o]
                if res["ok"] and not res["queued"] and not res["waiting"]:
                    why = self._validate_output(r, "\n".join(outs), payload)
                    if why:
                        res.update(ok=False, status="invalid")
                        outs.append(f"validation failed: {why}")
                all_out = outs if attempt == 1 else all_out + [f"[attempt {attempt}]"] + outs
                if res["ok"] or res["queued"] or res["waiting"] or attempt == max_attempts:
                    break
                if not self._wait(backoff * attempt):
                    break
        finally:
            with self._lock:
                self._running.discard(rid)
        if not res["ok"]:
            status = res.get("status") or "failed"
        else:
            status = "waiting_approval" if (res["queued"] or res["waiting"]) else "ok"
        entry = {"run_id": run_id, "at": _iso(started), "reason": reason, "status": status,
                 "output": redact("\n".join(all_out))[:2000], "cost_inr": round(cost, 2),
                 "approvals": [q["id"] for q in res["queued"]], "attempts": attempt}
        if idempotency_key:
            entry["idempotency_key"] = str(idempotency_key)[:200]
        self._record(rid, entry, last_fire=started)
        if status == "ok" and entry["output"]:
            self._notify("routine_output", f"Routine '{r['name']}' finished", entry["output"][:300], {"routine_id": rid})
        elif status in ("failed", "timeout", "invalid"):
            self._notify("task_failed", f"Routine '{r['name']}' failed", entry["output"][:300], {"routine_id": rid})
        return entry

    # --------------------------------------------------------- scheduling ---
    def tick(self, now: datetime | None = None, *, dispatch: bool = False) -> list[dict]:
        """Fire every due time-based routine once. Missed runs older than MISSED_GRACE follow the
        routine's missed_policy (skip, or run once). Never catches up more than one run.
        dispatch=True (background worker) runs each fire in its own thread and returns []."""
        now = now or self.clock()
        fired = []
        for rid, r in list(self._routines().items()):
            if not r.get("enabled") or r.get("paused") or r["trigger"]["type"] not in TIME_TYPES:
                continue
            due = _dt(r.get("next_fire"))
            if not due or due > now:
                continue
            nxt = self.next_fire(r["trigger"], now)
            if now - due > MISSED_GRACE and r.get("missed_policy") == "skip":
                self._record(rid, {"at": _iso(now), "reason": "schedule", "status": "missed_skipped",
                                   "due": _iso(due)}, next_fire=nxt)
                continue
            missed = now - due > MISSED_GRACE
            # Advance first so a crash or a slow run never fires the same slot twice; the
            # idempotency key guards the slot across restarts as well.
            self._record_next(rid, nxt)
            payload = {"scheduled_for": _iso(due), **({"missed": True} if missed else {})}
            job = (lambda rid=rid, payload=payload, due=due:
                   self.fire(rid, payload, reason="schedule", idempotency_key=f"schedule:{_iso(due)}"))
            if dispatch:
                self._dispatch(job)
            else:
                fired.append(job())
        return fired

    def catch_up(self) -> list[dict]:
        """Startup: apply the missed-run policy to everything that came due while the app was closed."""
        return self.tick()

    def _dispatch(self, fn: Callable[[], object]) -> None:
        def run():
            try:
                fn()
            except Exception:  # noqa: BLE001
                log.exception("routine run failed")
            finally:
                with self._lock:
                    self._inflight.discard(threading.current_thread())
        t = threading.Thread(target=run, name="routine-fire", daemon=True)
        with self._lock:
            self._inflight.add(t)
        t.start()

    def _record_next(self, rid: str, nxt: datetime | None) -> None:
        with self._lock:
            data = self._routines()
            if rid in data:
                data[rid]["next_fire"] = _iso(nxt)
                if nxt is None and data[rid]["trigger"]["type"] == "once":
                    data[rid]["enabled"] = False
                self._save_routines(data)

    # ------------------------------------------------------------- events ---
    def _event_names(self) -> set[str]:
        try:
            mtime = float(self._docs().revision(self._doc_key("routines.json")))
        except Exception:  # noqa: BLE001
            return set()
        if self._event_cache[0] != mtime:
            names = {r["trigger"].get("event") for r in self._routines().values()
                     if r.get("enabled") and r["trigger"]["type"] == "event"}
            self._event_cache = (mtime, {n for n in names if n})
        return self._event_cache[1]

    def emit_event(self, event: str, payload: dict | None = None, *,
                   idempotency_key: str | None = None) -> list[dict]:
        """Fire routines whose event trigger matches (name or app-event alias + payload filter)."""
        names = {event, *app_event_aliases(event)}
        payload = payload if payload is not None else {}
        out = []
        for rid, r in list(self._routines().items()):
            t = r["trigger"]
            if not (r.get("enabled") and not r.get("paused") and t["type"] == "event" and t.get("event") in names):
                continue
            data = payload.get("data") if isinstance(payload, dict) and isinstance(payload.get("data"), dict) else {}
            if isinstance(payload, dict) and rid in (payload.get("routine_id"), data.get("routine_id")):
                continue  # loop guard: a routine never re-triggers itself through its own events
            if not _filter_match(t.get("filter") or {}, payload):
                continue
            key = idempotency_key
            if not key and isinstance(payload, dict) and (payload.get("event_id") or payload.get("id")):
                key = f"event:{t['event']}:{payload.get('event_id') or payload.get('id')}"
            out.append(self.fire(rid, payload, reason=f"event:{event}", idempotency_key=key))
        return out

    def attach_bus(self, bus) -> None:
        """Subscribe to the app event bus (tmi.events.EventBus) so app events trigger routines."""
        if self._bus_unsub:
            self._bus_unsub()

        def on_event(ev) -> None:
            topic = getattr(ev, "topic", "")
            if not ({topic, *app_event_aliases(topic)} & self._event_names()):
                return
            data = getattr(ev, "data", None)
            payload = dict(data) if isinstance(data, dict) else {"value": data}
            payload.setdefault("topic", topic)
            self._dispatch(lambda: self.emit_event(topic, payload))
        self._bus_unsub = bus.subscribe("*", on_event)

    def detach_bus(self) -> None:
        if self._bus_unsub:
            self._bus_unsub()
            self._bus_unsub = None

    # ----------------------------------------------------------- webhooks ---
    def handle_webhook(self, rid: str, secret: str, body: bytes, signature: str | None = None,
                       headers: dict | None = None) -> dict:
        """Verify and fire a webhook routine. Raises RoutineError with an http-ish code attribute.

        Signature: X-Signature-256: sha256=<hex HMAC-SHA256(secret, body)>. When the sender also
        sends X-TMI-Timestamp, the signature covers "<timestamp>.<body>" and stale requests (more
        than 5 minutes old) are rejected (replay protection). Idempotency-Key (or X-Delivery-Id /
        X-GitHub-Delivery / X-Request-Id) makes repeated deliveries a no-op."""
        headers = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        r = self._routines().get(rid)
        if not r or r["trigger"]["type"] != "webhook" or not r.get("enabled"):
            raise _http(404, "unknown webhook")
        if not hmac.compare_digest(str(secret), str(r.get("webhook_secret", ""))):
            raise _http(404, "unknown webhook")
        if len(body or b"") > WEBHOOK_MAX_BYTES:
            raise _http(413, "payload too large")
        if r["trigger"].get("hmac"):
            ts = headers.get("x-tmi-timestamp")
            signed = body or b""
            if ts:
                try:
                    skew = abs(time.time() - float(ts))
                except ValueError:
                    raise _http(401, "bad timestamp") from None
                if skew > WEBHOOK_MAX_SKEW_SECONDS:
                    raise _http(401, "stale request")
                signed = ts.encode() + b"." + signed
            want = hmac.new(r["webhook_secret"].encode(), signed, hashlib.sha256).hexdigest()
            got = (signature or headers.get("x-signature-256") or "").strip().removeprefix("sha256=")
            if not got or not hmac.compare_digest(want, got):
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
        key = next((headers[h] for h in IDEMPOTENCY_HEADERS if headers.get(h)), None)
        return self.fire(rid, payload, reason="webhook", idempotency_key=f"webhook:{key}" if key else None)

    # --------------------------------------------------------- file drops ---
    @staticmethod
    def _scan(trig: dict) -> dict[str, tuple[int, int, float]]:
        base = Path(trig["path"])
        out: dict[str, tuple[int, int, float]] = {}
        if not base.is_dir():
            return out
        it = base.rglob(trig.get("pattern") or "*") if trig.get("recursive") else base.glob(trig.get("pattern") or "*")
        for p in it:
            if len(out) >= MAX_FILES_SCANNED:
                break
            name = p.name
            if name.startswith(("~$", ".")) or name.lower().endswith(_TEMP_SUFFIXES):
                continue
            try:
                if not p.is_file():
                    continue
                st = p.stat()
            except OSError:
                continue
            out[p.relative_to(base).as_posix()] = (st.st_size, st.st_mtime_ns, st.st_mtime)
        return out

    def _baseline_files(self, rid: str, trig: dict) -> None:
        seen = {} if trig.get("include_existing") else {k: [v[0], v[1]] for k, v in self._scan(trig).items()}
        with self._lock:
            data = self._load("filewatch.json")
            data[rid] = {"path": trig["path"], "files": seen}
            self._save("filewatch.json", data)

    def poll_files(self, *, dispatch: bool = False) -> list[dict]:
        """Fire file-trigger routines for files that appeared since the last poll and have settled."""
        fired = []
        now_ts = time.time()
        for rid, r in list(self._routines().items()):
            trig = r["trigger"]
            if trig["type"] != "file" or not r.get("enabled") or r.get("paused"):
                continue
            with self._lock:
                watch = self._load("filewatch.json").get(rid)
            if watch is None or watch.get("path") != trig["path"]:
                self._baseline_files(rid, trig)
                continue
            known = watch.get("files", {})
            current = self._scan(trig)
            new = []
            for rel, (size, mtime_ns, mtime) in sorted(current.items()):
                prev = known.get(rel)
                if prev and prev[1] == mtime_ns:
                    continue
                if prev:  # an existing file changed: just remember it (triggers fire on new files only)
                    known[rel] = [size, mtime_ns]
                    continue
                if now_ts - mtime < float(trig.get("settle_seconds", 2.0)):
                    continue  # still being written; check again next poll
                new.append((rel, size, mtime_ns, mtime))
                known[rel] = [size, mtime_ns]
            for rel in [k for k in known if k not in current]:
                known.pop(rel)
            with self._lock:
                data = self._load("filewatch.json")
                if rid in data:
                    data[rid]["files"] = known
                    self._save("filewatch.json", data)
            for rel, size, mtime_ns, mtime in new:
                full = Path(trig["path"]) / rel
                payload = {"path": str(full), "name": full.name, "relative": rel, "folder": trig["path"],
                           "size": size, "extension": full.suffix.lower(),
                           "modified": datetime.fromtimestamp(mtime, timezone.utc).isoformat(timespec="seconds")}
                job = (lambda rid=rid, payload=payload, key=f"file:{rel}:{size}:{mtime_ns}":
                       self.fire(rid, payload, reason="file", idempotency_key=key))
                if dispatch:
                    self._dispatch(job)
                else:
                    fired.append(job())
        return fired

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
        self._approval_changed(data[aid])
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
        self._approval_changed(a)
        return a

    # ------------------------------------------------------------ worker ---
    @property
    def worker(self):
        if self._worker is None:
            from .worker import default_worker
            self._worker = default_worker()
        return self._worker

    @property
    def _thread(self):  # compatibility: the shared worker's thread while this engine is registered
        return self.worker._thread if self._jobs else None

    def start(self, interval_seconds: float = 30.0, file_poll_seconds: float = 5.0) -> None:
        """Register with the shared background worker: an immediate catch-up tick (missed-run
        policy), then schedule ticks every interval and folder polls every file_poll_seconds."""
        if self._jobs:
            return
        self._halt.clear()
        base = f"routines:{id(self)}"
        self._jobs = [f"{base}:tick", f"{base}:files"]
        self.worker.register(self._jobs[0], lambda: self.tick(dispatch=True), interval_seconds, run_now=True)
        self.worker.register(self._jobs[1], lambda: self.poll_files(dispatch=True), file_poll_seconds, run_now=True)

    def stop(self, timeout: float = 10.0) -> None:
        """Graceful shutdown: stop scheduling, cancel retry backoffs, wait for in-flight runs."""
        self._halt.set()
        for name in self._jobs:
            self.worker.unregister(name)
        self._jobs = []
        self.detach_bus()
        deadline = time.monotonic() + timeout
        with self._lock:
            inflight = list(self._inflight)
        for t in inflight:
            t.join(max(0.0, deadline - time.monotonic()))

    def status(self) -> dict:
        data = self._routines()
        types: dict[str, int] = {}
        for r in data.values():
            types[r["trigger"]["type"]] = types.get(r["trigger"]["type"], 0) + 1
        with self._lock:
            running, inflight = sorted(self._running), len(self._inflight)
        return {"routines": len(data), "enabled": sum(1 for r in data.values() if r.get("enabled")),
                "paused": sum(1 for r in data.values() if r.get("paused")), "by_trigger": types,
                "running": running, "inflight": inflight, "registered": bool(self._jobs),
                "pending_approvals": len(self.list_approvals()), "bus_attached": self._bus_unsub is not None,
                "worker": self.worker.status() if self._jobs else {"alive": False}}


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

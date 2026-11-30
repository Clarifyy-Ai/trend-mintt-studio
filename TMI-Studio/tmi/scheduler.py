"""Scheduled tasks ("every morning 8am summarize my WhatsApp") - the legacy /api/schedules API.

Consolidation: schedules tick on the shared routines background worker (tmi.routines.worker),
the same thread as tmi.routines.RoutineEngine, and run through the same agent entry point
(tmi.auto_agent.run_scheduled) as routine runs. New automation should use routines
(/api/v1/routines), which add event/webhook/file triggers, conditions, retries and idempotency.

Schedules live in <data_dir>/schedules.json (atomic writes). A Scheduler thread
ticks every 30s and calls run_callback(schedule) when one is due. Times are naive
local datetimes. Scheduled runs carry require_confirm_irreversible=True and a
per-run budget cap (max_cost_usd, default 0 = free/Ollama only).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

MIN_INTERVAL_MINUTES = 15
MISSED_GRACE = timedelta(hours=12)
HISTORY_CAP = 50
TICK_SECONDS = 30
DAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
_DAY_ALIASES = {d.lower(): i for i, d in enumerate(DAYS)}
_DAY_ALIASES.update({n: i for i, n in enumerate(
    ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"])})
_DAY_ALIASES.update({"tues": 1, "thur": 3, "thurs": 3})


# ---------------------------------------------------------------- parsing ----
def _parse_time(text: str, bare_ok: bool = False) -> tuple[int, int]:
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?", text.strip().lower())
    if not m:
        raise ValueError(f"bad time: {text!r}")
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap:
        if not 1 <= h <= 12:
            raise ValueError(f"bad time: {text!r}")
        h = h % 12 + (12 if ap.startswith("p") else 0)
    elif m.group(2) is None and not bare_ok:
        raise ValueError(f"time needs minutes or am/pm: {text!r}")
    if not (0 <= h < 24 and 0 <= mi < 60):
        raise ValueError(f"bad time: {text!r}")
    return h, mi


def parse_schedule(text: str) -> str:
    """Normalize a schedule phrase to a canonical form:
    'daily HH:MM' | 'weekdays HH:MM' | 'every N minutes' | 'weekly DAY HH:MM' | 'once YYYY-MM-DD HH:MM'.
    Raises ValueError if not understood."""
    s = " ".join(str(text or "").strip().lower().replace(",", " ").split())
    if not s:
        raise ValueError("empty schedule")
    m = re.fullmatch(r"once (\d{4}-\d{2}-\d{2})(?: at)? (.+)", s) or re.fullmatch(r"on (\d{4}-\d{2}-\d{2})(?: at)? (.+)", s)
    if m:
        datetime.strptime(m.group(1), "%Y-%m-%d")
        h, mi = _parse_time(m.group(2))
        return f"once {m.group(1)} {h:02d}:{mi:02d}"
    m = re.fullmatch(r"every (\d+) ?(?:minutes?|mins?|m)", s) or re.fullmatch(r"every (\d+) ?(?:hours?|hrs?|h)", s)
    if m:
        n = int(m.group(1)) * (60 if re.search(r"h", s.split(m.group(1), 1)[1]) else 1)
        if n < MIN_INTERVAL_MINUTES:
            raise ValueError(f"interval must be at least {MIN_INTERVAL_MINUTES} minutes")
        return f"every {n} minutes"
    if s in ("hourly", "every hour"):
        return "every 60 minutes"
    m = re.fullmatch(r"(?:every )?(weekdays?|every weekday|workdays?)(?: at)? (.+)", s)
    if m:
        h, mi = _parse_time(m.group(2))
        return f"weekdays {h:02d}:{mi:02d}"
    m = re.fullmatch(r"(?:daily|every day|everyday|each day|every morning|every evening|every night)(?: at)? (.+)", s)
    if m:
        t = m.group(1)
        h, mi = _parse_time(t, bare_ok=any(w in s for w in ("morning", "evening", "night")))
        if "evening" in s or "night" in s:
            if h < 12 and not re.search(r"am|a\.m\.", t):
                h += 12
        return f"daily {h:02d}:{mi:02d}"
    m = re.fullmatch(r"(?:weekly|every|on|each) (?:on )?([a-z]+)s?(?: at)? (.+)", s)
    if m and (m.group(1) in _DAY_ALIASES or m.group(1).rstrip("s") in _DAY_ALIASES):
        day = _DAY_ALIASES.get(m.group(1), _DAY_ALIASES.get(m.group(1).rstrip("s")))
        h, mi = _parse_time(m.group(2))
        return f"weekly {DAYS[day]} {h:02d}:{mi:02d}"
    m = re.fullmatch(r"(?:at )?(.+?) (?:daily|every day|each day)", s)
    if m:
        h, mi = _parse_time(m.group(1))
        return f"daily {h:02d}:{mi:02d}"
    raise ValueError(f"could not understand schedule: {text!r}")


def next_run(schedule: str, after: datetime) -> datetime | None:
    """First fire time strictly after `after` for a canonical schedule (None if a past 'once')."""
    parts = parse_schedule(schedule).split()
    kind = parts[0]
    if kind == "every":
        return after.replace(second=0, microsecond=0) + timedelta(minutes=int(parts[1]))
    if kind == "once":
        at = datetime.strptime(f"{parts[1]} {parts[2]}", "%Y-%m-%d %H:%M")
        return at if at > after else None
    h, mi = map(int, parts[-1].split(":"))
    cand = after.replace(hour=h, minute=mi, second=0, microsecond=0)
    if cand <= after:
        cand += timedelta(days=1)
    for _ in range(8):
        wd = cand.weekday()
        if kind == "daily" or (kind == "weekdays" and wd < 5) or (kind == "weekly" and wd == DAYS.index(parts[1])):
            return cand
        cand += timedelta(days=1)
    raise ValueError(f"cannot compute next run for {schedule!r}")


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat(timespec="seconds") if dt else None


def _dt(text) -> datetime | None:
    return datetime.fromisoformat(text) if text else None


# ------------------------------------------------------------------ store ----
class ScheduleStore:
    """JSON-backed schedule list with atomic writes. Thread-safe."""

    EDITABLE = ("name", "prompt", "schedule", "enabled", "max_cost_usd", "agent_id")

    def __init__(self, data_dir, clock: Callable[[], datetime] = datetime.now):
        self.path = Path(data_dir) / "schedules.json"
        self.clock = clock
        self.lock = threading.RLock()

    def _load(self) -> list[dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data.get("schedules", []) if isinstance(data, dict) else []
        except (OSError, ValueError):
            return []

    def _save(self, items: list[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".schedules-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"version": 1, "schedules": items}, fh, indent=2)
            for attempt in range(10):  # Windows/OneDrive may briefly lock the target
                try:
                    os.replace(tmp, self.path)
                    break
                except PermissionError:
                    if attempt == 9:
                        raise
                    import time
                    time.sleep(0.05 * (attempt + 1))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def list(self) -> list[dict]:
        with self.lock:
            return self._load()

    def get(self, sid: str) -> dict | None:
        return next((s for s in self.list() if s["id"] == sid), None)

    def create(self, name: str, prompt: str, schedule: str, max_cost_usd: float = 0.0,
               enabled: bool = True, agent_id: str = "") -> dict:
        if not str(prompt or "").strip():
            raise ValueError("prompt is required")
        canon = parse_schedule(schedule)
        cost = float(max_cost_usd or 0)
        if cost < 0:
            raise ValueError("max_cost_usd must be >= 0")
        now = self.clock()
        item = {"id": uuid.uuid4().hex[:12], "name": (name or prompt)[:80], "prompt": prompt,
                "schedule": canon, "schedule_text": schedule, "timezone": "local", "enabled": bool(enabled),
                "max_cost_usd": cost, "agent_id": agent_id, "require_confirm_irreversible": True,
                "created": _iso(now), "last_run": None, "next_run": _iso(next_run(canon, now)),
                "last_result": "", "running": False, "history": []}
        with self.lock:
            items = self._load()
            items.append(item)
            self._save(items)
        return item

    def _mutate(self, sid: str, fn) -> dict:
        with self.lock:
            items = self._load()
            for s in items:
                if s["id"] == sid:
                    fn(s)
                    self._save(items)
                    return s
        raise KeyError(f"unknown schedule {sid}")

    def update(self, sid: str, **changes) -> dict:
        def apply(s):
            for k, v in changes.items():
                if k not in self.EDITABLE or v is None:
                    continue
                if k == "schedule":
                    s["schedule_text"], s["schedule"] = v, parse_schedule(v)
                    s["next_run"] = _iso(next_run(s["schedule"], self.clock()))
                elif k == "max_cost_usd":
                    if float(v) < 0:
                        raise ValueError("max_cost_usd must be >= 0")
                    s[k] = float(v)
                elif k == "enabled":
                    s[k] = bool(v)
                    if s[k] and not s["next_run"]:
                        s["next_run"] = _iso(next_run(s["schedule"], self.clock()))
                else:
                    s[k] = v
            s["require_confirm_irreversible"] = True
        return self._mutate(sid, apply)

    def delete(self, sid: str) -> bool:
        with self.lock:
            items = self._load()
            kept = [s for s in items if s["id"] != sid]
            if len(kept) == len(items):
                return False
            self._save(kept)
            return True

    def record(self, sid: str, status: str, summary: str = "", at: datetime | None = None,
               advance: bool = True) -> dict:
        at = at or self.clock()

        def apply(s):
            s["history"] = (s.get("history", []) + [{"at": _iso(at), "status": status, "summary": summary[:500]}])[-HISTORY_CAP:]
            if status != "skipped":
                s["last_run"] = _iso(at)
                s["last_result"] = f"{status}: {summary}"[:500]
            if advance:
                s["next_run"] = _iso(next_run(s["schedule"], self.clock()))
                if s["next_run"] is None and s["schedule"].startswith("once"):
                    s["enabled"] = False
        return self._mutate(sid, apply)

    def set_running(self, sid: str, running: bool) -> None:
        self._mutate(sid, lambda s: s.__setitem__("running", running))


# -------------------------------------------------------------- scheduler ----
class Scheduler:
    """Background ticker. run_callback(schedule) -> result (str/dict summary) runs a due schedule.

    Never overlaps the same schedule; missed runs (app closed) fire once on start()
    if missed within 12h, otherwise are skipped and recorded."""

    def __init__(self, data_dir, run_callback: Callable[[dict], object],
                 clock: Callable[[], datetime] = datetime.now, tick_seconds: float = TICK_SECONDS,
                 threaded_runs: bool = True):
        self.store = ScheduleStore(data_dir, clock)
        self.clock = clock
        self.run_callback = run_callback
        self.tick_seconds = tick_seconds
        self.threaded_runs = threaded_runs
        self._active: set[str] = set()
        self._active_lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._worker = None
        self._job: str | None = None
        self._runs: set[threading.Thread] = set()

    # lifecycle
    def start(self) -> None:
        """Catch up missed runs, then tick on the shared routines background worker
        (tmi.routines.worker): one clock thread for schedules and routines alike."""
        if self._job:
            return
        self.catch_up()
        self._stop.clear()
        from tmi.routines.worker import default_worker
        self._worker = self._worker or default_worker()
        self._job = f"scheduler:{id(self)}"
        self._worker.register(self._job, self._safe_tick, self.tick_seconds)
        self._thread = self._worker._thread

    def stop(self, timeout: float = 5) -> None:
        self._stop.set()
        if self._job and self._worker is not None:
            self._worker.unregister(self._job)
        self._job = None
        self._thread = None
        deadline = time.monotonic() + timeout
        for t in list(self._runs):
            t.join(max(0.0, deadline - time.monotonic()))

    def _safe_tick(self) -> None:
        if self._stop.is_set():
            return
        try:
            self.tick()
        except Exception:  # keep ticking
            pass

    # core
    def catch_up(self) -> list[str]:
        """Startup policy for runs missed while closed. Returns ids fired."""
        now, fired = self.clock(), []
        for s in self.store.list():
            s_id = s["id"]
            if s.get("running"):
                self.store.set_running(s_id, False)  # stale flag from a crash
            nr = _dt(s.get("next_run"))
            if not s.get("enabled") or not nr or nr > now:
                continue
            if now - nr <= MISSED_GRACE:
                if self._fire(self.store.get(s_id), missed=True):
                    fired.append(s_id)
            else:
                self.store.record(s_id, "skipped", f"missed run at {_iso(nr)} (app closed > 12h)", at=now)
        return fired

    def due(self) -> list[dict]:
        now = self.clock()
        return [s for s in self.store.list()
                if s.get("enabled") and s.get("next_run") and _dt(s["next_run"]) <= now]

    def tick(self) -> list[str]:
        return [s["id"] for s in self.due() if self._fire(s)]

    def run_now(self, sid: str) -> bool:
        s = self.store.get(sid)
        if not s:
            raise KeyError(f"unknown schedule {sid}")
        return self._fire(s, advance=False)

    def is_running(self, sid: str) -> bool:
        with self._active_lock:
            return sid in self._active

    def _fire(self, s: dict, missed: bool = False, advance: bool = True) -> bool:
        with self._active_lock:
            if s["id"] in self._active:
                return False
            self._active.add(s["id"])
        if advance:  # move next_run forward now so the next tick doesn't refire
            self.store._mutate(s["id"], lambda x: x.__setitem__("next_run", _iso(next_run(x["schedule"], self.clock()))))
        self.store.set_running(s["id"], True)
        job = dict(s, missed=missed, require_confirm_irreversible=True)
        if self.threaded_runs:
            t = threading.Thread(target=self._execute, args=(job,), daemon=True)
            self._runs.add(t)
            t.start()
        else:
            self._execute(job)
        return True

    def _execute(self, s: dict) -> None:
        sid = s["id"]
        try:
            result = self.run_callback(s)
            if isinstance(result, dict):
                status = result.get("status", "ok")
                summary = str(result.get("summary") or result.get("final") or "")
            else:
                status, summary = "ok", str(result or "")
        except Exception as exc:
            status, summary = "error", f"{type(exc).__name__}: {exc}"
        try:
            self.store.set_running(sid, False)
            self.store.record(sid, status, summary, advance=False)
            cur = self.store.get(sid)
            if cur and cur["schedule"].startswith("once") and not cur.get("next_run"):
                self.store.update(sid, enabled=False)
        except KeyError:
            pass  # deleted while running
        finally:
            with self._active_lock:
                self._active.discard(sid)
            self._runs.discard(threading.current_thread())


# ------------------------------------------------------------------ tools ----
_DEFAULT: Scheduler | None = None


def set_default(scheduler: Scheduler | None) -> None:
    global _DEFAULT
    _DEFAULT = scheduler


def _ctx_get(ctx, key):
    return ctx.get(key) if isinstance(ctx, dict) else getattr(ctx, key, None)


def _sched(ctx) -> tuple[ScheduleStore, Scheduler | None]:
    sch = _ctx_get(ctx, "scheduler") or _DEFAULT
    if sch is not None:
        return sch.store, sch
    settings = _ctx_get(ctx, "settings")
    ddir = _ctx_get(ctx, "data_dir") or getattr(settings, "data_dir", None)
    if ddir is None:
        from tmi.paths import data_dir
        ddir = data_dir()
    return ScheduleStore(ddir), None


def _h_create(ctx, a):
    store, _ = _sched(ctx)
    return {"ok": True, "schedule": store.create(a.get("name", ""), a["prompt"], a["schedule"],
                                                 a.get("max_cost_usd", 0.0), a.get("enabled", True))}


def _h_list(ctx, a):
    return {"ok": True, "schedules": _sched(ctx)[0].list()}


def _h_update(ctx, a):
    store, _ = _sched(ctx)
    changes = {k: a.get(k) for k in ScheduleStore.EDITABLE if k in a}
    return {"ok": True, "schedule": store.update(a["id"], **changes)}


def _h_delete(ctx, a):
    return {"ok": _sched(ctx)[0].delete(a["id"])}


def _h_run_now(ctx, a):
    _, sch = _sched(ctx)
    if sch is None:
        return {"ok": False, "error": "scheduler is not running"}
    started = sch.run_now(a["id"])
    return {"ok": started, "error": "" if started else "already running"}


_ID = {"type": "string", "description": "Schedule id"}
TOOLS = [
    {"name": "schedule_create",
     "description": "Create a scheduled task. schedule: 'daily 08:00', 'weekdays 09:30', 'every 30 minutes' (min 15), "
                    "'weekly MON 09:00', 'once 2026-12-01 08:00', or phrases like 'every day at 8am'. "
                    "max_cost_usd caps paid spend per run (0 = free/Ollama only). Irreversible actions always pause for the user.",
     "parameters": {"type": "object", "properties": {
         "name": {"type": "string"}, "prompt": {"type": "string"}, "schedule": {"type": "string"},
         "max_cost_usd": {"type": "number", "minimum": 0, "default": 0}, "enabled": {"type": "boolean", "default": True}},
         "required": ["prompt", "schedule"]},
     "handler": _h_create},
    {"name": "schedule_list", "description": "List scheduled tasks with next/last run and recent history.",
     "parameters": {"type": "object", "properties": {}}, "handler": _h_list},
    {"name": "schedule_update", "description": "Update a scheduled task (name, prompt, schedule, enabled, max_cost_usd).",
     "parameters": {"type": "object", "properties": {
         "id": _ID, "name": {"type": "string"}, "prompt": {"type": "string"}, "schedule": {"type": "string"},
         "enabled": {"type": "boolean"}, "max_cost_usd": {"type": "number", "minimum": 0}}, "required": ["id"]},
     "handler": _h_update},
    {"name": "schedule_delete", "description": "Delete a scheduled task.",
     "parameters": {"type": "object", "properties": {"id": _ID}, "required": ["id"]}, "handler": _h_delete},
    {"name": "schedule_run_now", "description": "Run a scheduled task immediately (no overlap with a running instance).",
     "parameters": {"type": "object", "properties": {"id": _ID}, "required": ["id"]}, "handler": _h_run_now},
]

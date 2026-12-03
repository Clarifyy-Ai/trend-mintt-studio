"""SQLite notification center (<data_dir>/notifications/notifications.db)."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, time, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Callable

from tmi import paths
from tmi.redact import redact

EVENTS = ("approval_waiting", "task_done", "task_failed", "routine_output", "mention",
          "budget_80", "budget_100", "machine_offline", "general")
CHANNELS = ("in_app", "toast", "email", "push", "chat")
# Events that break through quiet hours.
URGENT = {"approval_waiting", "budget_100"}

DEFAULT_PREFS = {
    "timezone": "Asia/Kolkata",
    "quiet_hours": {"enabled": False, "start": "22:00", "end": "07:00"},
    "events": {
        "approval_waiting": ["in_app", "toast", "push"],
        "task_done": ["in_app", "toast"],
        "task_failed": ["in_app", "toast", "push"],
        "routine_output": ["in_app"],
        "mention": ["in_app", "push"],
        "budget_80": ["in_app"],
        "budget_100": ["in_app", "toast", "push"],
        "machine_offline": ["in_app"],
        "general": ["in_app"],
    },
}

# sender(channel, notification_dict) -> None; raise to mark a failed delivery.
Sender = Callable[[str, dict], None]

_FIXED = {"asia/kolkata": timedelta(hours=5, minutes=30), "utc": timedelta(0), "etc/utc": timedelta(0)}


def get_tz(name: str | None) -> tzinfo:
    """IANA zone via zoneinfo; falls back to fixed offsets when tzdata is missing (Windows)."""
    name = name or "Asia/Kolkata"
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        return timezone(_FIXED.get(name.lower(), timedelta(hours=5, minutes=30)), name)


def _hm(s: str) -> time:
    h, m = (int(x) for x in str(s).split(":"))
    return time(h, m)


def in_quiet_hours(prefs: dict, now: datetime | None = None) -> bool:
    q = prefs.get("quiet_hours") or {}
    if not q.get("enabled"):
        return False
    local = (now or datetime.now(timezone.utc)).astimezone(get_tz(prefs.get("timezone")))
    t, start, end = local.time(), _hm(q.get("start", "22:00")), _hm(q.get("end", "07:00"))
    return start <= t < end if start <= end else (t >= start or t < end)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_SCHEMA = """
CREATE TABLE IF NOT EXISTS notifications (
  id TEXT PRIMARY KEY, user_id TEXT, event TEXT, title TEXT, body TEXT, data TEXT, level TEXT,
  created TEXT, read_at TEXT);
CREATE TABLE IF NOT EXISTS deliveries (
  id INTEGER PRIMARY KEY AUTOINCREMENT, notification_id TEXT, channel TEXT, status TEXT, detail TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS prefs (user_id TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS push_devices (
  token TEXT PRIMARY KEY, user_id TEXT, platform TEXT, label TEXT, created TEXT);
"""


def _merge(base: dict, patch: dict) -> dict:
    out = json.loads(json.dumps(base))
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


class NotificationCenter:
    def __init__(self, root: Path | str | None = None, *, senders: dict[str, Sender] | None = None,
                 on_created: Callable[[dict], None] | None = None,
                 clock: Callable[[], datetime] | None = None):
        base = Path(root) if root is not None else paths.data_dir() / "notifications"
        base.mkdir(parents=True, exist_ok=True)
        self.path = base / "notifications.db"
        self.senders = dict(senders or {})
        self.on_created = on_created  # e.g. publish a notification.created event on the bus
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = threading.RLock()
        from tmi.db_core import connect, migrate
        from tmi.db_core.schemas import NOTIFICATIONS

        self._db = connect(self.path, shared=True)  # WAL + pragmas; access serialised by self._lock
        with self._lock:
            migrate(self._db, NOTIFICATIONS)  # v1 = the schema this store created before (tmi/db_core/schemas.py)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _q(self, sql, args=()):
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def _w(self, sql, args=()) -> int:
        with self._lock:
            n = self._db.execute(sql, args).rowcount
            self._db.commit()
            return n

    # ---------------------------------------------------------------- prefs ---
    def get_prefs(self, user_id: str = "owner") -> dict:
        r = self._q("SELECT value FROM prefs WHERE user_id=?", (user_id,))
        return _merge(DEFAULT_PREFS, json.loads(r[0]["value"]) if r else {})

    def update_prefs(self, patch: dict, user_id: str = "owner") -> dict:
        for ev, chans in ((patch or {}).get("events") or {}).items():
            if ev not in EVENTS:
                raise ValueError(f"unknown event {ev!r}")
            bad = [c for c in chans if c not in CHANNELS]
            if bad:
                raise ValueError(f"unknown channel(s) {bad}")
        q = (patch or {}).get("quiet_hours") or {}
        for k in ("start", "end"):
            if k in q:
                _hm(q[k])
        merged = _merge(self.get_prefs(user_id), patch or {})
        self._w("INSERT OR REPLACE INTO prefs VALUES (?,?)", (user_id, json.dumps(merged)))
        return merged

    # ---------------------------------------------------------------- notify ---
    @staticmethod
    def _row(r) -> dict:
        return {"id": r["id"], "user_id": r["user_id"], "event": r["event"], "title": r["title"], "body": r["body"],
                "data": json.loads(r["data"] or "{}"), "level": r["level"], "created": r["created"],
                "read": r["read_at"] is not None, "read_at": r["read_at"]}

    def notify(self, event: str, title: str, body: str = "", *, data: dict | None = None,
               level: str = "info", user_id: str = "owner") -> dict:
        """Create an in-app notification and fan out to the user's chosen channels.
        Quiet hours hold back non-urgent external channels (in-app is always stored)."""
        if event not in EVENTS:
            event = "general"
        nid = uuid.uuid4().hex[:12]
        title, body = redact(str(title)), redact(str(body or ""))
        data = json.loads(redact(json.dumps(data or {})))
        self._w("INSERT INTO notifications VALUES (?,?,?,?,?,?,?,?,NULL)",
                (nid, user_id, event, title, body, json.dumps(data), level, _now()))
        n = self.get(nid)
        prefs = self.get_prefs(user_id)
        quiet = in_quiet_hours(prefs, self.clock()) and event not in URGENT
        deliveries = []
        for ch in prefs["events"].get(event, ["in_app"]):
            if ch == "in_app":
                continue
            if quiet:
                status, detail = "held_quiet_hours", ""
            elif ch not in self.senders:
                status, detail = "no_sender", ""
            else:
                try:
                    self.senders[ch](ch, n)
                    status, detail = "sent", ""
                except Exception as e:  # a failing channel never breaks the others
                    status, detail = "failed", redact(str(e))[:300]
            self._w("INSERT INTO deliveries (notification_id, channel, status, detail, ts) VALUES (?,?,?,?,?)",
                    (nid, ch, status, detail, _now()))
            deliveries.append({"channel": ch, "status": status})
        n["deliveries"] = deliveries
        if self.on_created:
            try:
                self.on_created(n)
            except Exception:
                pass
        return n

    def get(self, nid: str) -> dict | None:
        r = self._q("SELECT * FROM notifications WHERE id=?", (nid,))
        return self._row(r[0]) if r else None

    def list(self, user_id: str = "owner", *, unread_only: bool = False, limit: int = 50) -> list[dict]:
        sql = "SELECT * FROM notifications WHERE user_id=?" + (" AND read_at IS NULL" if unread_only else "")
        return [self._row(r) for r in self._q(sql + " ORDER BY rowid DESC LIMIT ?", (user_id, int(limit)))]

    def unread_count(self, user_id: str = "owner") -> int:
        return self._q("SELECT COUNT(*) c FROM notifications WHERE user_id=? AND read_at IS NULL", (user_id,))[0]["c"]

    def mark_read(self, nid: str) -> bool:
        return self._w("UPDATE notifications SET read_at=? WHERE id=? AND read_at IS NULL", (_now(), nid)) > 0

    def mark_all_read(self, user_id: str = "owner") -> int:
        return self._w("UPDATE notifications SET read_at=? WHERE user_id=? AND read_at IS NULL", (_now(), user_id))

    def delete(self, nid: str) -> bool:
        return self._w("DELETE FROM notifications WHERE id=?", (nid,)) > 0

    def deliveries(self, nid: str) -> list[dict]:
        return [dict(r) for r in self._q("SELECT channel, status, detail, ts FROM deliveries WHERE notification_id=? ORDER BY id", (nid,))]

    # --------------------------------------------------------------- devices ---
    def register_device(self, token: str, platform: str, *, label: str = "", user_id: str = "owner") -> dict:
        if not token or platform not in ("fcm", "apns", "ntfy", "webpush"):
            raise ValueError("token and platform (fcm|apns|ntfy|webpush) required")
        self._w("INSERT OR REPLACE INTO push_devices VALUES (?,?,?,?,?)", (token, user_id, platform, label, _now()))
        return {"platform": platform, "label": label, "token": "****" + token[-4:]}

    def devices(self, user_id: str = "owner") -> list[dict]:
        return [{"platform": r["platform"], "label": r["label"], "token": "****" + r["token"][-4:], "created": r["created"]}
                for r in self._q("SELECT * FROM push_devices WHERE user_id=?", (user_id,))]

    def device_tokens(self, user_id: str = "owner") -> list[tuple[str, str]]:
        """Raw tokens for push senders (server-side only; never returned by the API)."""
        return [(r["platform"], r["token"]) for r in self._q("SELECT * FROM push_devices WHERE user_id=?", (user_id,))]


_default: NotificationCenter | None = None
_default_lock = threading.Lock()


def default_center() -> NotificationCenter:
    global _default
    with _default_lock:
        if _default is None:
            _default = NotificationCenter()
        return _default

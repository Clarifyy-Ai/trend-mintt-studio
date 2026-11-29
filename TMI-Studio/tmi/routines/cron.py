"""5-field cron expressions, natural-language schedules (via tmi.scheduler.parse_schedule) and
timezone helpers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone, tzinfo

DEFAULT_TZ = "Asia/Kolkata"
_FIXED = {"asia/kolkata": timedelta(hours=5, minutes=30), "utc": timedelta(0), "etc/utc": timedelta(0)}
_MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
_DOWS = {d: i for i, d in enumerate("sun mon tue wed thu fri sat".split())}


def get_tz(name: str | None) -> tzinfo:
    """IANA zone via zoneinfo, with fixed-offset fallback when tzdata is unavailable."""
    name = name or DEFAULT_TZ
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        if name.lower() not in _FIXED:
            raise ValueError(f"unknown timezone {name!r} (install tzdata)")
        return timezone(_FIXED[name.lower()], name)


def _field(text: str, lo: int, hi: int, names: dict | None = None) -> set[int]:
    out: set[int] = set()
    for part in text.lower().split(","):
        step = 1
        if "/" in part:
            part, s = part.split("/", 1)
            step = int(s)
            if step < 1:
                raise ValueError("bad step")
        if part in ("*", ""):
            a, b = lo, hi
        elif "-" in part:
            x, y = part.split("-", 1)
            a, b = _val(x, names), _val(y, names)
        else:
            a = _val(part, names)
            b = hi if step > 1 else a
        if a < lo or b > hi or a > b:
            raise ValueError(f"value out of range in {text!r}")
        out.update(range(a, b + 1, step))
    return out


def _val(x: str, names: dict | None) -> int:
    x = x.strip()
    if names and x[:3] in names:
        return names[x[:3]]
    return int(x)


class CronExpr:
    def __init__(self, expr: str):
        parts = str(expr or "").split()
        if len(parts) != 5:
            raise ValueError("cron needs 5 fields: minute hour day-of-month month day-of-week")
        self.expr = " ".join(parts)
        self.minutes = _field(parts[0], 0, 59)
        self.hours = _field(parts[1], 0, 23)
        self.doms = _field(parts[2], 1, 31)
        self.months = _field(parts[3], 1, 12, _MONTHS)
        dows = _field(parts[4], 0, 7, _DOWS)
        self.dows = {0 if d == 7 else d for d in dows}
        self._dom_star = parts[2] == "*"
        self._dow_star = parts[4] == "*"

    def _day_ok(self, d: datetime) -> bool:
        if d.month not in self.months:
            return False
        cron_dow = (d.weekday() + 1) % 7  # Mon=1 .. Sun=0
        dom_ok, dow_ok = d.day in self.doms, cron_dow in self.dows
        if self._dom_star or self._dow_star:
            return dom_ok and dow_ok
        return dom_ok or dow_ok  # classic cron: either matches when both are restricted

    def next_after(self, after: datetime) -> datetime:
        """Next fire strictly after `after` (aware datetime), evaluated in after's timezone."""
        t = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
        for _ in range(366 * 5):
            if self._day_ok(t):
                for h in sorted(self.hours):
                    if h < t.hour:
                        continue
                    for m in sorted(self.minutes):
                        if h == t.hour and m < t.minute:
                            continue
                        return t.replace(hour=h, minute=m)
            t = (t + timedelta(days=1)).replace(hour=0, minute=0)
        raise ValueError(f"cron {self.expr!r} never fires")


def natural_to_trigger(text: str) -> dict:
    """'every weekday 8am' -> {'type': 'cron', 'expr': '0 8 * * 1-5'}; also interval and once."""
    from tmi.scheduler import DAYS, parse_schedule
    canon = parse_schedule(text).split()
    kind = canon[0]
    if kind == "every":
        return {"type": "interval", "minutes": int(canon[1])}
    if kind == "once":
        return {"type": "once", "at": f"{canon[1]}T{canon[2]}"}
    h, m = (int(x) for x in canon[-1].split(":"))
    if kind == "daily":
        return {"type": "cron", "expr": f"{m} {h} * * *"}
    if kind == "weekdays":
        return {"type": "cron", "expr": f"{m} {h} * * 1-5"}
    if kind == "weekly":
        return {"type": "cron", "expr": f"{m} {h} * * {(DAYS.index(canon[1]) + 1) % 7}"}
    raise ValueError(f"unsupported schedule {text!r}")

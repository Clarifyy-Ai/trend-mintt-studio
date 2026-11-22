import threading
from datetime import datetime, timedelta

import pytest

from tmi import scheduler as S


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


@pytest.mark.parametrize("text,canon", [
    ("daily 08:00", "daily 08:00"),
    ("every day at 8am", "daily 08:00"),
    ("every morning 8am", "daily 08:00"),
    ("every evening at 7", "daily 19:00"),
    ("weekdays 9:30", "weekdays 09:30"),
    ("every weekday at 9:30am", "weekdays 09:30"),
    ("every 15 minutes", "every 15 minutes"),
    ("every 2 hours", "every 120 minutes"),
    ("weekly MON 09:00", "weekly MON 09:00"),
    ("every monday 9:30", "weekly MON 09:30"),
    ("every Friday at 5pm", "weekly FRI 17:00"),
    ("once 2026-12-01 08:00", "once 2026-12-01 08:00"),
    ("12:30am daily", "daily 00:30"),
])
def test_parse(text, canon):
    assert S.parse_schedule(text) == canon


@pytest.mark.parametrize("bad", ["", "every 5 minutes", "sometimes", "daily 25:00", "every blursday 9am"])
def test_parse_bad(bad):
    with pytest.raises(ValueError):
        S.parse_schedule(bad)


def test_next_run():
    fri = datetime(2026, 11, 20, 10, 0)  # Friday
    assert S.next_run("daily 08:00", fri) == datetime(2026, 11, 21, 8, 0)
    assert S.next_run("daily 11:00", fri) == datetime(2026, 11, 20, 11, 0)
    assert S.next_run("weekdays 08:00", fri) == datetime(2026, 11, 23, 8, 0)
    assert S.next_run("weekly WED 09:00", fri) == datetime(2026, 11, 25, 9, 0)
    assert S.next_run("weekly FRI 10:00", fri) == datetime(2026, 11, 27, 10, 0)
    assert S.next_run("every 30 minutes", fri) == datetime(2026, 11, 20, 10, 30)
    assert S.next_run("once 2026-12-01 08:00", fri) == datetime(2026, 12, 1, 8, 0)
    assert S.next_run("once 2026-01-01 08:00", fri) is None


def make(tmp_path, t, cb=None):
    clock = Clock(t)
    calls = []
    sch = S.Scheduler(tmp_path, cb or (lambda s: calls.append(s["id"]) or "done"), clock=clock, threaded_runs=False)
    return sch, clock, calls


def test_due_firing_and_persistence(tmp_path):
    sch, clock, calls = make(tmp_path, datetime(2026, 11, 20, 7, 0))
    s = sch.store.create("wa", "summarize my WhatsApp", "every day at 8am", max_cost_usd=0)
    assert s["require_confirm_irreversible"] is True and s["max_cost_usd"] == 0
    assert sch.tick() == []
    clock.t = datetime(2026, 11, 20, 8, 0, 20)
    assert sch.tick() == [s["id"]]
    assert sch.tick() == []
    again = S.ScheduleStore(tmp_path).get(s["id"])
    assert again["last_result"] == "ok: done"
    assert again["next_run"] == "2026-11-21T08:00:00"
    assert len(again["history"]) == 1 and not again["running"]


def test_no_overlap(tmp_path):
    release, entered = threading.Event(), threading.Event()
    calls = []

    def cb(s):
        calls.append(1)
        entered.set()
        release.wait(5)
        return "ok"

    clock = Clock(datetime(2026, 11, 20, 8, 0))
    sch = S.Scheduler(tmp_path, cb, clock=clock, threaded_runs=True)
    s = sch.store.create("x", "p", "every 15 minutes")
    clock.t += timedelta(minutes=16)
    assert sch.tick() == [s["id"]]
    entered.wait(5)
    clock.t += timedelta(minutes=16)
    assert sch.tick() == []
    assert sch.run_now(s["id"]) is False
    release.set()
    for _ in range(100):
        if not sch.is_running(s["id"]):
            break
        threading.Event().wait(0.02)
    assert len(calls) == 1


def test_missed_policy(tmp_path):
    sch, clock, calls = make(tmp_path, datetime(2026, 11, 20, 7, 0))
    recent = sch.store.create("a", "p", "daily 08:00")
    old = sch.store.create("b", "p", "daily 07:30")
    clock.t = datetime(2026, 11, 20, 19, 0)  # 11h after recent, 11.5h after old
    clock.t = datetime(2026, 11, 20, 19, 45)  # recent missed 11h45 ago; old 12h15 ago
    fired = sch.catch_up()
    assert fired == [recent["id"]]
    o = sch.store.get(old["id"])
    assert o["history"][-1]["status"] == "skipped" and o["last_run"] is None
    assert o["next_run"] == "2026-11-21T07:30:00"


def test_disable_and_once(tmp_path):
    sch, clock, calls = make(tmp_path, datetime(2026, 11, 20, 7, 0))
    d = sch.store.create("d", "p", "daily 08:00")
    sch.store.update(d["id"], enabled=False)
    o = sch.store.create("o", "p", "once 2026-11-20 09:00")
    clock.t = datetime(2026, 11, 20, 9, 1)
    assert sch.tick() == [o["id"]]
    assert calls == [o["id"]]
    assert sch.store.get(o["id"])["enabled"] is False
    clock.t += timedelta(days=1)
    assert sch.tick() == []


def test_error_recorded_and_history_cap(tmp_path):
    def boom(s):
        raise RuntimeError("nope")
    sch, clock, _ = make(tmp_path, datetime(2026, 11, 20, 7, 0), cb=boom)
    s = sch.store.create("e", "p", "every 15 minutes")
    for _ in range(60):
        clock.t += timedelta(minutes=15)
        sch.tick()
    got = sch.store.get(s["id"])
    assert len(got["history"]) == S.HISTORY_CAP
    assert got["last_result"].startswith("error: RuntimeError")


def test_tools(tmp_path):
    sch, clock, calls = make(tmp_path, datetime(2026, 11, 20, 7, 0))
    t = {x["name"]: x["handler"] for x in S.TOOLS}
    ctx = {"scheduler": sch}
    sid = t["schedule_create"](ctx, {"prompt": "hi", "schedule": "every monday 9:30"})["schedule"]["id"]
    assert len(t["schedule_list"](ctx, {})["schedules"]) == 1
    assert t["schedule_update"](ctx, {"id": sid, "schedule": "daily 10:00"})["schedule"]["schedule"] == "daily 10:00"
    assert t["schedule_run_now"](ctx, {"id": sid})["ok"] and calls == [sid]
    assert t["schedule_delete"](ctx, {"id": sid})["ok"]
    assert t["schedule_list"]({"data_dir": tmp_path}, {})["schedules"] == []


def test_start_stop(tmp_path):
    sch, _, _ = make(tmp_path, datetime(2026, 11, 20, 7, 0))
    sch.tick_seconds = 0.01
    sch.start()
    sch.stop()
    assert sch._thread is None

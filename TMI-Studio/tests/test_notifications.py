from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.notifications import NotificationCenter, create_router
from tmi.notifications.store import in_quiet_hours


def _center(tmp_path, **kw):
    return NotificationCenter(tmp_path / "n", **kw)


def test_notify_fans_out_and_redacts(tmp_path):
    sent = []
    c = _center(tmp_path, senders={"toast": lambda ch, n: sent.append((ch, n["title"]))})
    n = c.notify("task_done", "Done with key sk-ABCDEFGHIJKLMN", "ok")
    assert "sk-ABC" not in n["title"]
    assert sent == [("toast", n["title"])]
    assert {d["channel"]: d["status"] for d in n["deliveries"]} == {"toast": "sent"}
    assert c.unread_count() == 1
    assert c.mark_read(n["id"]) and c.unread_count() == 0


def test_failing_sender_does_not_break_others(tmp_path):
    def boom(ch, n):
        raise RuntimeError("smtp down")
    got = []
    c = _center(tmp_path, senders={"toast": boom, "push": lambda ch, n: got.append(ch)})
    n = c.notify("task_failed", "Render failed")
    st = {d["channel"]: d["status"] for d in n["deliveries"]}
    assert st == {"toast": "failed", "push": "sent"} and got == ["push"]


def test_quiet_hours_hold_non_urgent(tmp_path):
    # 23:30 IST == 18:00 UTC
    clock = lambda: datetime(2026, 11, 25, 18, 0, tzinfo=timezone.utc)
    sent = []
    c = _center(tmp_path, senders={"toast": lambda ch, n: sent.append(n["event"]), "push": lambda ch, n: sent.append(n["event"])},
                clock=clock)
    c.update_prefs({"quiet_hours": {"enabled": True, "start": "22:00", "end": "07:00"}})
    assert in_quiet_hours(c.get_prefs(), clock())
    n = c.notify("task_done", "late")
    assert all(d["status"] == "held_quiet_hours" for d in n["deliveries"])
    c.notify("approval_waiting", "urgent")
    assert "approval_waiting" in sent and "task_done" not in sent


def test_prefs_validation_and_devices(tmp_path):
    c = _center(tmp_path)
    with pytest.raises(ValueError):
        c.update_prefs({"events": {"nope": ["in_app"]}})
    with pytest.raises(ValueError):
        c.update_prefs({"events": {"task_done": ["pigeon"]}})
    p = c.update_prefs({"events": {"task_done": ["in_app", "email"]}})
    assert p["events"]["task_done"] == ["in_app", "email"] and p["events"]["mention"]
    n = c.notify("task_done", "x")
    assert n["deliveries"] == [{"channel": "email", "status": "no_sender"}]
    d = c.register_device("tok-1234567890", "fcm", label="phone")
    assert d["token"].startswith("****") and c.device_tokens() == [("fcm", "tok-1234567890")]


def test_router(tmp_path):
    c = _center(tmp_path)
    app = FastAPI()
    app.include_router(create_router(lambda: c))
    cl = TestClient(app)
    n = cl.post("/notifications", json={"event": "mention", "title": "hi"}).json()
    assert cl.get("/notifications").json()["unread"] == 1
    assert cl.post(f"/notifications/{n['id']}/read").status_code == 200
    assert cl.get("/notifications", params={"unread_only": True}).json()["items"] == []
    assert cl.patch("/notifications/preferences", json={"timezone": "UTC"}).json()["timezone"] == "UTC"
    assert cl.patch("/notifications/preferences", json={"events": {"bad": []}}).status_code == 400
    r = cl.post("/push/register", json={"token": "abcdefgh1234", "platform": "ntfy"}).json()
    assert "abcdefgh" not in r["token"]
    assert cl.post("/notifications/zzz/read").status_code == 404

import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.routines import CronExpr, RoutineEngine, RoutineError, create_router, create_webhook_router, natural_to_trigger, render_template

IST = timezone(timedelta(hours=5, minutes=30))


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def _engine(tmp_path, runner=None, notes=None, clock=None):
    return RoutineEngine(tmp_path / "r", runner=runner,
                         notifier=(lambda *a: notes.append(a)) if notes is not None else None,
                         clock=clock or Clock(datetime(2026, 11, 25, 0, 0, tzinfo=timezone.utc)))


def test_cron_parsing_and_next():
    c = CronExpr("0 8 * * 1-5")
    wed_7am = datetime(2026, 11, 25, 7, 0, tzinfo=IST)  # Wednesday
    assert c.next_after(wed_7am) == datetime(2026, 11, 25, 8, 0, tzinfo=IST)
    fri_9 = datetime(2026, 11, 27, 9, 0, tzinfo=IST)
    assert c.next_after(fri_9) == datetime(2026, 11, 30, 8, 0, tzinfo=IST)  # Monday
    assert CronExpr("*/15 * * * *").next_after(datetime(2026, 1, 1, 10, 7, tzinfo=IST)).minute == 15
    assert CronExpr("30 9 1 jan *").next_after(datetime(2026, 2, 1, tzinfo=IST)) == datetime(2027, 1, 1, 9, 30, tzinfo=IST)
    for bad in ("* * *", "61 * * * *", "* * * * 9"):
        with pytest.raises(ValueError):
            CronExpr(bad)


def test_natural_language_triggers():
    assert natural_to_trigger("every weekday 8am") == {"type": "cron", "expr": "0 8 * * 1-5"}
    assert natural_to_trigger("every monday at 9:30") == {"type": "cron", "expr": "30 9 * * 1"}
    assert natural_to_trigger("every 2 hours") == {"type": "interval", "minutes": 120}


def test_preview_next_five_in_ist(tmp_path):
    e = _engine(tmp_path)  # clock: 2026-11-25 05:30 IST
    nxt = e.preview("every day at 8am")
    assert len(nxt) == 5 and nxt[0] == "2026-11-25T08:00+05:30" and nxt[4].startswith("2026-11-29T08:00")


def test_template_rendering():
    assert render_template("New mail: {{trigger.payload.subject}} / {{trigger.type}}", {"subject": "Hi"},
                           {"type": "event", "secret": "x"}) == "New mail: Hi / event"


def test_tick_fires_due_and_reschedules(tmp_path):
    clock = Clock(datetime(2026, 11, 25, 0, 0, tzinfo=timezone.utc))
    seen = []
    e = _engine(tmp_path, runner=lambda req: seen.append(req) or {"ok": True, "output": "summary"}, clock=clock)
    r = e.create("Morning", "every day at 8am", {"kind": "prompt", "prompt": "Summarize {{trigger.payload}}"})
    assert e.tick() == []
    clock.t = datetime(2026, 11, 25, 2, 31, tzinfo=timezone.utc)  # 08:01 IST
    fired = e.tick()
    assert len(fired) == 1 and fired[0]["status"] == "ok"
    assert seen[0]["policy"]["require_confirm_irreversible"] and seen[0]["policy"]["max_cost_inr"] == 0
    assert "scheduled_for" in seen[0]["prompt"]
    assert e.get(r["id"])["next_fire"].startswith("2026-11-26T02:30")
    assert e.tick() == []


def test_missed_run_policy(tmp_path):
    clock = Clock(datetime(2026, 11, 25, 0, 0, tzinfo=timezone.utc))
    e = _engine(tmp_path, clock=clock)
    skip = e.create("a", "every day at 8am", {"kind": "prompt", "prompt": "x"}, missed_policy="skip")
    once = e.create("b", "every day at 8am", {"kind": "prompt", "prompt": "x"}, missed_policy="run_once")
    clock.t += timedelta(days=3)
    fired = e.tick()
    assert len(fired) == 1
    assert e.history(skip["id"])[0]["status"] == "missed_skipped"
    assert e.history(once["id"])[0]["status"] == "ok"


def test_approval_required_steps_are_queued_never_run(tmp_path):
    ran, notes = [], []
    e = _engine(tmp_path, runner=lambda req: ran.append(req["step"]["tool"]) or {"ok": True, "output": req["step"]["tool"]},
                notes=notes)
    r = e.create("Order groceries", "every 1 hours" if False else "every 60 minutes", {"kind": "tools", "steps": [
        {"tool": "web.search"},
        {"tool": "commerce.checkout", "irreversible": True},
        {"tool": "email.send_receipt"},
    ]})
    out = e.fire(r["id"])
    assert out["status"] == "waiting_approval" and ran == ["web.search"]
    pending = e.list_approvals()
    assert len(pending) == 1 and pending[0]["step"]["tool"] == "commerce.checkout"
    assert notes and notes[0][0] == "approval_waiting"
    res = e.approve(pending[0]["id"])
    assert res["ok"] and ran == ["web.search", "commerce.checkout", "email.send_receipt"]
    with pytest.raises(RoutineError):
        e.approve(pending[0]["id"])


def test_budget_gate_and_runner_requested_approval(tmp_path):
    e = _engine(tmp_path, runner=lambda req: {"ok": True, "pending_approvals": [{"tool": "email.send", "summary": "send"}]})
    r = e.create("Paid", "every 60 minutes", {"kind": "tools", "steps": [{"tool": "image.generate", "cost_inr": 5}]})
    assert e.fire(r["id"])["status"] == "waiting_approval"
    assert "budget" in e.list_approvals()[0]["reason"]
    r2 = e.create("Prompt", "every 60 minutes", {"kind": "prompt", "prompt": "draft and send"})
    assert e.fire(r2["id"])["status"] == "waiting_approval"
    assert len(e.list_approvals()) == 2
    e.reject(e.list_approvals()[0]["id"])
    assert len(e.list_approvals()) == 1


def test_event_trigger_filter(tmp_path):
    e = _engine(tmp_path)
    e.create("Invoice mail", {"type": "event", "event": "email.received", "filter": {"subject": "invoice"}},
             {"kind": "skill", "skill": "inbox-cleanup"})
    assert e.emit_event("email.received", {"subject": "Hello"}) == []
    assert len(e.emit_event("email.received", {"subject": "Your INVOICE #4"})) == 1
    assert e.emit_event("other", {"subject": "invoice"}) == []


def test_overlap_skip(tmp_path):
    holder = {}

    def runner(req):
        return holder["e"].fire(holder["rid"]) and {"ok": True}
    e = _engine(tmp_path, runner=runner)
    holder["e"] = e
    holder["rid"] = e.create("x", "every 60 minutes", {"kind": "prompt", "prompt": "p"})["id"]
    e.fire(holder["rid"])
    assert [h["status"] for h in e.history(holder["rid"])] == ["ok", "skipped_overlap"]


def test_history_cap_and_once_disables(tmp_path):
    e = _engine(tmp_path)
    r = e.create("x", "every 60 minutes", {"kind": "prompt", "prompt": "p"})
    for _ in range(55):
        e.fire(r["id"])
    assert len(e.history(r["id"])) == 50
    clock = Clock(datetime(2026, 11, 25, 0, 0, tzinfo=timezone.utc))
    e2 = _engine(tmp_path / "b", clock=clock)
    o = e2.create("once", {"type": "once", "at": "2026-11-25T09:00"}, {"kind": "prompt", "prompt": "p"})
    clock.t = datetime(2026, 11, 25, 4, 0, tzinfo=timezone.utc)
    assert len(e2.tick()) == 1 and e2.get(o["id"])["enabled"] is False


def test_validation(tmp_path):
    e = _engine(tmp_path)
    with pytest.raises(RoutineError):
        e.create("x", {"type": "interval", "minutes": 1}, {"kind": "prompt", "prompt": "p"})
    with pytest.raises(RoutineError):
        e.create("x", "every 60 minutes", {"kind": "shell"})
    with pytest.raises(RoutineError):
        e.create("x", {"type": "event"}, {"kind": "prompt", "prompt": "p"})


def test_routes_and_webhook(tmp_path):
    e = _engine(tmp_path)
    app = FastAPI()
    app.include_router(create_router(lambda: e))
    app.include_router(create_webhook_router(lambda: e))
    c = TestClient(app)
    assert len(c.post("/routines/preview", json={"trigger": "every weekday 8am"}).json()["next"]) == 5
    r = c.post("/routines", json={"name": "hook", "trigger": {"type": "webhook", "hmac": True},
                                  "action": {"kind": "prompt", "prompt": "Got {{trigger.payload.x}}"}}).json()
    assert "<secret>" in r["webhook_path"]
    secret = c.get(f"/routines/{r['id']}", params={"reveal_secret": True}).json()["webhook_secret"]
    body = json.dumps({"x": 1}).encode()
    sig = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    assert c.post(f"/hooks/{r['id']}/wrong", content=body).status_code == 404
    assert c.post(f"/hooks/{r['id']}/{secret}", content=body, headers={"x-signature-256": "sha256=bad"}).status_code == 401
    ok = c.post(f"/hooks/{r['id']}/{secret}", content=body, headers={"x-signature-256": f"sha256={sig}"})
    assert ok.status_code == 200 and ok.json()["status"] == "ok"
    assert c.post(f"/hooks/{r['id']}/{secret}", content=b"x" * (65 * 1024)).status_code == 413
    assert c.post(f"/routines/{r['id']}/pause").json()["enabled"] is False
    assert c.post(f"/hooks/{r['id']}/{secret}", content=body).status_code == 404
    assert c.get(f"/routines/{r['id']}/history").json()[0]["reason"] == "webhook"
    assert c.post("/routines", json={"name": "bad", "trigger": "whenever", "action": {"kind": "prompt", "prompt": "p"}}).status_code == 400
    assert c.delete(f"/routines/{r['id']}").status_code == 200

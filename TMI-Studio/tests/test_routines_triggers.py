"""Routines engine: every trigger type, conditions, idempotency, restart persistence, retries,
timeouts, rate limits, background worker and the real (Studio) runner. Free/offline only."""

import hashlib
import hmac
import json
import os
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.events import EventBus
from tmi.routines import (BackgroundWorker, ConditionError, RoutineEngine, RoutineError, create_router,
                          create_webhook_router, evaluate_condition)
from tmi.routines.runner import StudioRunner

UTC = timezone.utc


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def eng(tmp_path, runner=None, clock=None, notes=None, **kw):
    return RoutineEngine(tmp_path / "r", runner=runner, clock=clock or Clock(datetime(2026, 11, 25, 0, 0, tzinfo=UTC)),
                         notifier=(lambda *a: notes.append(a)) if notes is not None else None,
                         sleep=lambda s: None, **kw)


P = {"kind": "prompt", "prompt": "do {{trigger.payload.name}}"}


# ------------------------------------------------------------------ time ---
def test_daily_weekly_monthly_cron_with_timezone(tmp_path):
    e = eng(tmp_path)  # now = 2026-11-25 (Wed) 05:30 IST
    assert e.preview({"type": "daily", "time": "8am"}, 2) == ["2026-11-25T08:00+05:30", "2026-11-26T08:00+05:30"]
    wk = e.preview({"type": "weekly", "days": ["mon", "fri"], "time": "09:30"}, 3)
    assert wk == ["2026-11-27T09:30+05:30", "2026-11-30T09:30+05:30", "2026-12-04T09:30+05:30"]
    assert e.preview({"type": "monthly", "day": 1, "time": "07:00"}, 2) == ["2026-12-01T07:00+05:30",
                                                                           "2027-01-01T07:00+05:30"]
    ny = e.preview({"type": "cron", "expr": "0 9 * * *", "timezone": "America/New_York"}, 1)
    assert ny == ["2026-11-25T09:00-05:00"]
    for bad in ({"type": "weekly", "days": ["funday"]}, {"type": "monthly", "day": 32},
                {"type": "daily", "time": "25:00"}, {"type": "cron", "expr": "* *"},
                {"type": "daily", "time": "08:00", "timezone": "Mars/Base"}):
        with pytest.raises(RoutineError):
            e.create("x", bad, P)


def test_once_and_daily_fire_on_tick(tmp_path):
    clock = Clock(datetime(2026, 11, 25, 0, 0, tzinfo=UTC))
    seen = []
    e = eng(tmp_path, runner=lambda r: seen.append(r) or {"ok": True, "output": "done"}, clock=clock)
    o = e.create("once", {"type": "once", "at": "2026-11-25T07:00", "timezone": "Asia/Kolkata"}, P)
    d = e.create("daily", {"type": "daily", "time": "06:00", "timezone": "UTC"}, P)
    clock.t = datetime(2026, 11, 25, 6, 1, tzinfo=UTC)
    fired = e.tick()
    assert {f["status"] for f in fired} == {"ok"} and len(fired) == 2
    assert e.get(o["id"])["enabled"] is False and e.get(d["id"])["next_fire"].startswith("2026-11-26T06:00")
    assert seen[0]["policy"]["max_cost_usd"] == 0 and seen[0]["policy"]["local_or_free_only"]


# --------------------------------------------------------------- webhook ---
def _client(e):
    app = FastAPI()
    app.include_router(create_router(lambda: e))
    app.include_router(create_webhook_router(lambda: e))
    return TestClient(app)


def test_webhook_hmac_reject_accept_replay_and_idempotency(tmp_path):
    e = eng(tmp_path)
    c = _client(e)
    plain = c.post("/routines", json={"name": "plain", "trigger": {"type": "webhook"}, "action": P}).json()
    assert plain["trigger"]["hmac"] is False  # path secret only unless HMAC is requested
    r = c.post("/routines", json={"name": "hook", "trigger": {"type": "webhook", "hmac": True}, "action": P}).json()
    secret = c.get(f"/routines/{r['id']}", params={"reveal_secret": True}).json()["webhook_secret"]
    body = json.dumps({"name": "order-1"}).encode()
    sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    url = f"/hooks/{r['id']}/{secret}"
    assert c.post(url, content=body).status_code == 401  # unsigned
    assert c.post(url, content=body, headers={"x-signature-256": "sha256=" + "0" * 64}).status_code == 401
    assert c.post(f"/hooks/{r['id']}/{'x' * len(secret)}", content=body,
                  headers={"x-signature-256": sig}).status_code == 404  # wrong path secret
    ok = c.post(url, content=body, headers={"x-signature-256": sig, "Idempotency-Key": "evt-1"})
    assert ok.status_code == 200 and ok.json()["status"] == "ok" and not ok.json()["duplicate"]
    dup = c.post(url, content=body, headers={"x-signature-256": sig, "Idempotency-Key": "evt-1"}).json()
    assert dup["duplicate"] and dup["run_id"] == ok.json()["run_id"]
    assert len([h for h in e.history(r["id"]) if h["status"] == "ok"]) == 1
    # timestamped signatures: fresh accepted, stale rejected (replay protection)
    ts = str(int(time.time()))
    tsig = "sha256=" + hmac.new(secret.encode(), ts.encode() + b"." + body, hashlib.sha256).hexdigest()
    assert c.post(url, content=body, headers={"x-signature-256": tsig, "x-tmi-timestamp": ts}).status_code == 200
    old = str(int(time.time()) - 3600)
    osig = "sha256=" + hmac.new(secret.encode(), old.encode() + b"." + body, hashlib.sha256).hexdigest()
    assert c.post(url, content=body, headers={"x-signature-256": osig, "x-tmi-timestamp": old}).status_code == 401
    # rotating the secret invalidates the old URL
    new = c.post(f"/routines/{r['id']}/rotate-secret").json()["webhook_secret"]
    assert new != secret and c.post(url, content=body, headers={"x-signature-256": sig}).status_code == 404


# ----------------------------------------------------------------- files ---
def _old(path, seconds=60):
    t = time.time() - seconds
    os.utime(path, (t, t))


def test_file_drop_trigger(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (inbox / "existing.pdf").write_text("old")
    seen = []
    e = eng(tmp_path, runner=lambda r: seen.append(r["payload"]) or {"ok": True, "output": r["payload"]["name"]})
    r = e.create("pdf drop", {"type": "file", "path": str(inbox), "pattern": "*.pdf"}, P)
    assert e.poll_files() == []  # files present at creation are the baseline
    new = inbox / "invoice.pdf"
    new.write_text("new")
    (inbox / "notes.txt").write_text("ignored by pattern")
    (inbox / "partial.pdf.part").write_text("temp")
    assert e.poll_files() == []  # not settled yet (just written)
    _old(new)
    fired = e.poll_files()
    assert len(fired) == 1 and fired[0]["status"] == "ok" and seen[0]["name"] == "invoice.pdf"
    assert seen[0]["extension"] == ".pdf" and seen[0]["size"] == 3
    assert e.poll_files() == []  # seen once only
    # the snapshot persists: a restarted engine does not re-fire the same file
    e2 = eng(tmp_path, runner=lambda r: seen.append(r) or {"ok": True})
    assert e2.poll_files() == []
    with pytest.raises(RoutineError):
        e.create("bad", {"type": "file", "path": str(tmp_path / "missing")}, P)
    assert e.history(r["id"])[0]["reason"] == "file"


# ---------------------------------------------------------------- events ---
def test_app_event_triggers_aliases_and_loop_guard(tmp_path):
    e = eng(tmp_path)
    tf = e.create("on fail", {"type": "event", "event": "task_failed"}, P)
    ap = e.create("on approval", {"type": "event", "event": "approval_pending"}, P)
    assert len(e.emit_event("job.job.failed", {"id": "j1", "kind": "render"})) == 1  # queue topic -> alias
    assert e.emit_event("job.job.failed", {"id": "j1"})[0]["status"] == "duplicate"  # same job id
    assert len(e.emit_event("approval.pending", {"id": "a1"})) == 1
    assert e.emit_event("task_failed", {"routine_id": tf["id"]}) == []  # never re-triggers itself
    assert e.history(ap["id"])[0]["reason"] == "event:approval.pending"


def test_event_bus_subscription_runs_in_background(tmp_path):
    done = threading.Event()
    e = eng(tmp_path, runner=lambda r: done.set() or {"ok": True})
    e.create("bus", {"type": "event", "event": "task_failed"}, P)
    bus = EventBus()
    e.attach_bus(bus)
    bus.publish("job.progress", {"id": "x"})  # unrelated topics are ignored cheaply
    bus.publish("job.job.failed", {"id": "j9"})
    assert done.wait(5)
    e.stop()


# ------------------------------------------------------------- condition ---
def test_conditional_trigger(tmp_path):
    e = eng(tmp_path)
    r = e.create("big pdfs", {"type": "event", "event": "file.added"}, P,
                 condition='payload.size > 1000 and endswith(payload.name, ".pdf")')
    assert e.emit_event("file.added", {"size": 10, "name": "a.pdf"})[0]["status"] == "condition_false"
    assert e.emit_event("file.added", {"size": 5000, "name": "b.PDF"})[0]["status"] == "ok"
    assert e.emit_event("file.added", {"name": "c.pdf"})[0]["status"] == "condition_false"  # missing field
    assert e.fire(r["id"], {}, reason="run_now", check_condition=False)["status"] == "ok"
    with pytest.raises(RoutineError):
        e.create("x", "every 60 minutes", P, condition="__import__('os').system('x')")
    for bad in ("payload.__class__", "open('x')", "[x for x in payload]", "lambda: 1"):
        with pytest.raises(ConditionError):
            evaluate_condition(bad, {"payload": {}})
    assert evaluate_condition('"urgent" in lower(payload.subject) or payload.amount >= 500',
                              {"payload": {"subject": "URGENT: pay", "amount": 1}})


# ---------------------------------------------------- restart + missed run ---
def test_restart_persistence_and_missed_run_policy(tmp_path):
    clock = Clock(datetime(2026, 11, 25, 0, 0, tzinfo=UTC))
    e1 = eng(tmp_path, clock=clock)
    skip = e1.create("skip", {"type": "daily", "time": "08:00"}, P, missed_policy="skip")
    once = e1.create("once", {"type": "daily", "time": "08:00"}, P, missed_policy="run_once")
    e1.fire(skip["id"], {}, idempotency_key="k-1")
    e1.stop()  # "app closed"
    clock.t = datetime(2026, 11, 28, 9, 0, tzinfo=UTC)  # 3 days later
    e2 = eng(tmp_path, clock=clock)  # new process, same store
    assert {r["name"] for r in e2.list()} == {"skip", "once"}
    fired = e2.catch_up()
    assert [f["status"] for f in fired] == ["ok"]
    assert e2.history(skip["id"])[0]["status"] == "missed_skipped"
    h = e2.history(once["id"])[0]
    assert h["status"] == "ok" and h["reason"] == "schedule"
    assert e2.catch_up() == []  # never catches up more than once
    assert e2.fire(skip["id"], {}, idempotency_key="k-1")["status"] == "duplicate"  # keys survive restart
    for r in (skip, once):
        assert e2.get(r["id"])["next_fire"] > "2026-11-28T09:00"
    # missed by less than the 12h grace: even a "skip" routine runs once after restart
    c3 = Clock(datetime(2026, 11, 25, 0, 0, tzinfo=UTC))
    e3 = eng(tmp_path / "g", clock=c3)
    recent = e3.create("recent", {"type": "daily", "time": "08:00", "timezone": "UTC"}, P, missed_policy="skip")
    c3.t = datetime(2026, 11, 25, 11, 0, tzinfo=UTC)
    e4 = eng(tmp_path / "g", clock=c3)
    assert [f["status"] for f in e4.catch_up()] == ["ok"] and e4.history(recent["id"])[0]["status"] == "ok"


def test_schedule_slot_idempotency(tmp_path):
    clock = Clock(datetime(2026, 11, 25, 0, 0, tzinfo=UTC))
    e = eng(tmp_path, clock=clock)
    r = e.create("d", {"type": "daily", "time": "06:00", "timezone": "UTC"}, P)
    slot = e.get(r["id"])["next_fire"]
    clock.t = datetime(2026, 11, 25, 6, 5, tzinfo=UTC)
    assert len(e.tick()) == 1
    # a second engine that still sees the old next_fire (e.g. crash before save) cannot re-run the slot
    assert e.fire(r["id"], {}, reason="schedule", idempotency_key=f"schedule:{slot}")["status"] == "duplicate"


# ------------------------------------------- retries, timeouts, rate, validate ---
def test_retries_timeout_validation_and_rate_limit(tmp_path):
    calls = {"n": 0}

    def flaky(req):
        calls["n"] += 1
        return {"ok": calls["n"] >= 3, "output": f"try {calls['n']}"}
    e = eng(tmp_path, runner=flaky)
    r = e.create("flaky", "every 60 minutes", P, retries=2, retry_backoff_seconds=1)
    out = e.fire(r["id"])
    assert out["status"] == "ok" and out["attempts"] == 3

    e2 = eng(tmp_path / "t", runner=lambda req: time.sleep(1.5) or {"ok": True})
    t = e2.create("slow", "every 60 minutes", P, timeout_seconds=0.2)
    assert e2.fire(t["id"])["status"] == "timeout"

    notes = []
    e3 = eng(tmp_path / "v", runner=lambda req: {"ok": True, "output": "short"}, notes=notes)
    v = e3.create("check", "every 60 minutes", P, validate={"must_include": ["sources"]}, retries=1)
    res = e3.fire(v["id"])
    assert res["status"] == "invalid" and res["attempts"] == 2 and notes[-1][0] == "task_failed"

    e4 = eng(tmp_path / "rl")
    rl = e4.create("limited", {"type": "event", "event": "ping"}, P, rate_limit={"max_runs": 2, "per_seconds": 3600})
    st = [e4.emit_event("ping")[0]["status"] for _ in range(3)]
    assert st == ["ok", "ok", "rate_limited"]
    assert e4.fire(rl["id"], reason="run_now")["status"] == "ok"  # owner run-now is not rate limited


def test_pause_resume_enable_disable(tmp_path):
    clock = Clock(datetime(2026, 11, 25, 0, 0, tzinfo=UTC))
    e = eng(tmp_path, clock=clock)
    r = e.create("d", {"type": "daily", "time": "06:00", "timezone": "UTC"}, P)
    assert e.pause(r["id"])["paused"] is True
    clock.t = datetime(2026, 11, 27, 7, 0, tzinfo=UTC)
    assert e.tick() == []
    resumed = e.resume(r["id"])
    assert resumed["enabled"] and not resumed["paused"] and resumed["next_fire"].startswith("2026-11-28T06:00")
    assert e.disable(r["id"])["enabled"] is False and e.enable(r["id"])["enabled"] is True


# ---------------------------------------------------------- background ---
def test_background_worker_runs_file_trigger_and_stops_gracefully(tmp_path):
    inbox = tmp_path / "drop"
    inbox.mkdir()
    done = threading.Event()
    worker = BackgroundWorker("test-worker")
    e = RoutineEngine(tmp_path / "r", runner=lambda r: done.set() or {"ok": True}, worker=worker)
    e.create("drop", {"type": "file", "path": str(inbox), "settle_seconds": 0}, P)
    e.start(interval_seconds=0.05, file_poll_seconds=0.05)
    assert worker.alive and e.status()["registered"]
    (inbox / "a.csv").write_text("x")
    assert done.wait(5)
    e.stop(timeout=5)
    assert not worker.alive and e._thread is None


# ---------------------------------------------------- real studio runner ---
def test_studio_runner_uses_agent_and_existing_approval_flow(tmp_path, monkeypatch):
    from tmi import auto_agent
    jobs = []

    def fake_run_scheduled(studio, job):
        jobs.append(job)
        return {"status": "waiting", "summary": "(run r1) waiting for your approval in the Scheduled chat",
                "run_id": "r1"}
    monkeypatch.setattr(auto_agent, "run_scheduled", fake_run_scheduled)

    class Settings:
        inr_per_usd = 84.0
    studio = type("S", (), {"settings": Settings()})()
    runner = StudioRunner(studio)
    e = eng(tmp_path, runner=runner)
    r = e.create("agent", "every 60 minutes", {"kind": "prompt", "prompt": "Summarize", "engine": "agent"},
                 budget_inr=42)
    out = e.fire(r["id"])
    assert out["status"] == "waiting_approval" and e.list_approvals() == []  # no second approval queue
    assert jobs[0]["prompt"] == "Summarize" and jobs[0]["max_cost_usd"] == pytest.approx(0.5)
    assert jobs[0]["require_confirm_irreversible"] is True
    monkeypatch.setattr(auto_agent, "run_scheduled", lambda s, j: {"status": "skipped", "summary": "skipped: no free AI"})
    assert e.fire(r["id"])["status"] == "failed"

    unbound = StudioRunner()
    unbound.bind_wait_seconds = 0.01
    assert unbound({"kind": "prompt", "prompt": "x"})["ok"] is False


def test_api_extras(tmp_path):
    e = eng(tmp_path)
    c = _client(e)
    r = c.post("/routines", json={"name": "c", "trigger": {"type": "event", "event": "x"}, "action": P,
                                  "condition": "payload.n > 1", "retries": 1, "rate_limit": {"max_runs": 5, "per_seconds": 60},
                                  "validate": {"non_empty": True}}).json()
    assert r["condition"] == "payload.n > 1" and r["validate"] == {"non_empty": True}
    assert c.post("/routines", json={"name": "bad", "trigger": "every 60 minutes", "action": P,
                                     "condition": "import os"}).status_code == 400
    assert c.post(f"/routines/{r['id']}/run").json()["status"] == "ok"  # run-now skips the condition
    assert c.post(f"/routines/{r['id']}/disable").json()["enabled"] is False
    assert c.post(f"/routines/{r['id']}/enable").json()["enabled"] is True
    assert c.patch(f"/routines/{r['id']}", json={"condition": "payload.n > 5"}).json()["condition"] == "payload.n > 5"
    assert c.post("/routines/conditions/test", json={"condition": "payload.n > 5", "payload": {"n": 9}}).json()["result"]
    assert c.post("/routines/events", json={"event": "x", "payload": {"n": 9}, "idempotency_key": "e1"}).json()[0]["status"] == "ok"
    assert c.post("/routines/events", json={"event": "x", "payload": {"n": 9}, "idempotency_key": "e1"}).json()[0]["status"] == "duplicate"
    assert c.get("/routines/status").json()["routines"] == 1
    assert c.post("/routines/poll-files").json() == []


def test_studio_runner_sends_skills_to_orchestrator(tmp_path, monkeypatch):
    import tmi.orchestrator as orch_pkg
    from tmi.skills import SkillRegistry
    from pathlib import Path

    created = []

    class FakeOrch:
        def create_task(self, request, *, mode="auto", limits=None, **kw):
            created.append({"request": request, "mode": mode, "limits": limits})
            return {"id": "ot_1", "status": "received"}

        def run(self, task_id):
            return {"id": task_id, "status": "completed", "outputs": {"final": "audit done"},
                    "usage": {"cost_usd": 0.0}}
    monkeypatch.setattr(orch_pkg, "get_orchestrator", lambda studio: FakeOrch())
    skills = SkillRegistry(tmp_path / "skills", builtin_dir=Path(__file__).resolve().parents[1] / "skills")

    class Settings:
        inr_per_usd = 84.0
    runner = StudioRunner(type("S", (), {"settings": Settings()})(), skills=skills)
    e = eng(tmp_path, runner=runner)
    r = e.create("audit", "every 60 minutes", {"kind": "skill", "skill": "website-audit",
                                                "inputs": {"url": "https://example.com"}})
    out = e.fire(r["id"])
    assert out["status"] == "ok" and out["output"] == "audit done"
    assert "website-audit" in created[0]["request"] and created[0]["limits"] == {"max_spend_usd": 0.0}
    assert skills.usage("website-audit")[0]["source"] == "routine"

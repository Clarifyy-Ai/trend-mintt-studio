"""Health dashboard API: response shape, probe isolation, storage/DB checks, recent errors,
graceful worker shutdown, and that no secret value can ever appear in the output."""

import json
import logging
import sqlite3
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.observability import health as H
from tmi.observability import health_api
from tmi.observability import logging as olog
from tmi.routines import BackgroundWorker

SECRET = "sk-test-SUPERSECRETVALUE1234567890"


def test_health_shape_timeouts_and_failures(tmp_path):
    def slow():
        time.sleep(3)
        return {"status": "ok"}

    svc = H.HealthService({"good": lambda: {"status": "ok", "n": 1}, "boom": lambda: 1 / 0, "slow": slow,
                           "weird": lambda: {"status": "great"}}, timeout=0.3)
    out = svc.collect()
    assert set(out) >= {"status", "ok", "generated_at", "summary", "components"}
    assert out["components"]["good"]["status"] == "ok" and "checked_ms" in out["components"]["good"]
    assert out["components"]["boom"]["status"] == "unknown" and "ZeroDivisionError" in out["components"]["boom"]["detail"]
    assert out["components"]["slow"]["status"] == "unknown" and "timed out" in out["components"]["slow"]["detail"]
    assert out["components"]["weird"]["status"] == "unknown"
    assert out["status"] == "ok"  # unknown is not a failure
    assert H.HealthService({"storage": lambda: {"status": "down"}}).collect()["status"] == "down"
    assert H.HealthService({"voice": lambda: {"status": "degraded"}}).collect()["status"] == "degraded"


def test_never_leaks_secrets(tmp_path, monkeypatch):
    olog.register_secret_provider(lambda: [SECRET])
    try:
        svc = H.HealthService({"leaky": lambda: {
            "status": "degraded", "api_key": SECRET, "OPENAI_API_KEY": SECRET, "headers": {"Authorization": "Bearer x"},
            "detail": f"request failed with key {SECRET}", "nested": [{"token": "abc"}, f"url?key={SECRET}"],
            "other_shaped": "sk-proj-ABCDEFGHIJKLMNOPQRSTUV", "has_key": True}})
        text = json.dumps(svc.collect())
        assert SECRET not in text and "sk-proj-ABCDEFGHIJKLMNOP" not in text and "Bearer x" not in text
        assert '"has_key": true' in text  # booleans about secrets are fine
    finally:
        olog.clear_secret_providers()


def test_storage_probe_disk_and_db_integrity(tmp_path):
    good = tmp_path / "studio.db"
    con = sqlite3.connect(good)
    con.execute("create table t(x)")
    con.commit()
    con.close()
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "broken.db").write_bytes(b"this is not sqlite" * 100)
    res = H.storage_probe(tmp_path)()
    assert res["disk_free_gb"] > 0 and 0 <= res["disk_used_percent"] <= 100
    dbs = {d["file"]: d["integrity"] for d in res["databases"]}
    assert dbs["studio.db"] == "ok" and not dbs["sub/broken.db"].startswith("ok")
    assert res["status"] == "degraded"


def test_recent_errors_from_structured_logs(tmp_path):
    olog.configure(tmp_path)
    olog.register_secret_provider(lambda: [SECRET])
    try:
        lg = logging.getLogger("tmi.test_health")
        lg.info("all good")
        lg.error("provider call failed with %s", SECRET)
        try:
            raise RuntimeError("disk on fire")
        except RuntimeError:
            lg.exception("render crashed")
        for h in logging.getLogger("tmi").handlers:
            h.flush()
        errs = olog.recent_errors(limit=5)
        assert [e["event"] for e in errs][:2] == ["render crashed", "provider call failed with ***"] or \
            errs[0]["event"] == "render crashed"
        assert errs[0]["exc"].startswith("RuntimeError") and SECRET not in json.dumps(errs)
        probe = H.errors_probe()()
        assert probe["status"] == "degraded" and probe["last_hour"] >= 2
    finally:
        olog.shutdown()
        olog.clear_secret_providers()


def test_scheduler_probe_and_graceful_worker_stop():
    w = BackgroundWorker("health-test")
    ran = []
    w.register("job", lambda: (ran.append(1), time.sleep(0.2)), 0.01, run_now=True)
    time.sleep(0.05)
    assert w.alive and w.status()["jobs"][0]["name"] == "job"
    assert w.stop(timeout=5) and not w.alive and ran  # the running job finished before exit
    res = H.scheduler_probe(None, None)()
    assert res["status"] in ("ok", "down") and "worker" in res


def test_health_endpoint_and_wiring(tmp_path, monkeypatch):
    from tmi.routines import runner as runner_mod
    monkeypatch.setattr(runner_mod, "_default", runner_mod.StudioRunner())  # keep the global runner clean
    app = FastAPI()

    class Settings:
        data_dir = tmp_path
        provider_mode = "mock"

        def secret_values(self):
            return [SECRET]

    app.state.studio = type("Studio", (), {"settings": Settings()})()
    svc = H.HealthService({**H.default_probes(data_dir=tmp_path), "leaky": lambda: {"status": "ok", "detail": SECRET}})
    app.state.health = svc
    app.include_router(health_api.create_router(app))
    with TestClient(app) as c:  # startup wiring + shutdown hooks run
        body = c.get("/api/v1/health").json()
        assert body["status"] in ("ok", "degraded", "down")
        for name in ("browser", "desktop", "scheduler", "queue", "voice", "storage", "errors", "leaky"):
            assert body["components"][name]["status"] in H.STATUSES
        assert SECRET not in json.dumps(body)
        assert c.get("/api/v1/health/storage").json()["databases"] == []
        assert c.get("/api/v1/health/nope").status_code == 404
        assert "voice" in c.get("/api/v1/health/components").json()["components"]
        assert c.get("/api/v1/health", params={"only": "voice"}).json()["summary"].keys() == {"voice"}
        assert runner_mod.default_runner().studio is app.state.studio  # routines runner bound at startup
    assert olog.current_log_dir() is None  # logging was shut down gracefully
    olog.clear_secret_providers()

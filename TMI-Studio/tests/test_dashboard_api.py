"""Read-only dashboard aggregation: /api/v1/dashboard/{summary,series,attention,activity,ledger}."""

import pytest
from fastapi.testclient import TestClient

from tmi.studio import Studio
from tmi.web import server

SECRET = "sk-test-DASHBOARDSECRET-0123456789abcdef"


@pytest.fixture
def app(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("TMI_DATA_DIR", str(data))
    monkeypatch.delenv("TMI_ENV_FILE", raising=False)
    studio = Studio.open(project=tmp_path, data_path=data, use_process_env=False, start_workers=False)
    yield server.create_app(studio)
    studio.close()


def _session(c: TestClient, app) -> None:
    """Start a local session the way the desktop window does (bootstrap GET /)."""
    r = c.get(f"/?tmi_bootstrap={app.state.bootstrap_token}", follow_redirects=False)
    assert r.status_code == 303


def _seed(studio):
    db = studio.db
    row = db.request_approval(kind="spend", provider="openai", operation="image", amount_usd=0.04,
                              episode_id="", stage="", note="One image")
    db.add_ledger(episode_id="", provider="openai", operation="chat", estimated_usd=0.02, actual_usd=0.015,
                  mock=False, approval_id=row["id"], note="chat turn")
    db.add_ledger(episode_id="", provider="ollama", operation="chat", estimated_usd=0.0, actual_usd=0.0,
                  mock=False, approval_id="", note="local turn")
    db.add_ledger(episode_id="", provider="openai", operation="image", estimated_usd=0.04, actual_usd=None,
                  mock=True, approval_id="", note="mock render")
    return row


def test_dashboard_requires_session(app):
    with TestClient(app) as c:
        for path in ("summary", "series", "attention", "activity", "ledger"):
            assert c.get(f"/api/v1/dashboard/{path}").status_code == 401


def test_summary_series_attention_activity(app):
    studio = app.state.studio
    pending = _seed(studio)
    with TestClient(app) as c:
        _session(c, app)
        s = c.get("/api/v1/dashboard/summary")
        assert s.status_code == 200
        body = s.json()
        assert body["mode"] in ("mock", "live")
        assert body["spend"]["today_usd"] == pytest.approx(0.015)
        assert body["spend"]["month_usd"] == pytest.approx(0.015)
        assert len(body["spend"]["spark"]) == 14
        assert body["models"] == {"local": 1, "cloud": 1, "mock": 1, "local_share": 50.0}
        assert body["approvals"]["pending"] >= 1 and body["approvals"]["spend"] >= 1
        assert {"completed_7d", "failed_7d", "active", "success_rate_7d"} <= set(body["tasks"])

        sp = c.get("/api/v1/dashboard/series", params={"metric": "spend", "range": "7d"}).json()
        assert len(sp["points"]) == 7
        assert sum(p["value"] for p in sp["points"]) == pytest.approx(0.015)
        assert {p["name"] for p in sp["by_provider"]} >= {"openai", "ollama", "mock"}
        tk = c.get("/api/v1/dashboard/series", params={"metric": "tasks", "range": "30d"}).json()
        assert len(tk["points"]) == 30 and "by_agent" in tk
        assert c.get("/api/v1/dashboard/series", params={"metric": "nope"}).status_code == 400
        assert c.get("/api/v1/dashboard/series", params={"range": "1y"}).status_code == 400

        att = c.get("/api/v1/dashboard/attention").json()
        assert any(i["kind"] == "approval" and i["id"] == pending["id"] for i in att["items"])

        act = c.get("/api/v1/dashboard/activity", params={"limit": 10}).json()
        assert any(i["kind"] == "spend" for i in act["items"])

        led = c.get("/api/v1/dashboard/ledger").json()
        assert [r["status"] for r in led["rows"]] == ["mock", "settled", "settled"]
        assert led["rows"][2]["approval_status"] == "pending"
        assert len(c.get("/api/v1/dashboard/ledger", params={"provider": "ollama"}).json()["rows"]) == 1


def test_dashboard_is_read_only_and_redacts(app, monkeypatch):
    studio = app.state.studio
    studio.db.add_ledger(episode_id="", provider="openai", operation="chat", estimated_usd=0.01, actual_usd=0.01,
                         mock=False, approval_id="", note=f"leaked {SECRET}")
    monkeypatch.setattr(studio.settings, "secret_values", lambda: [SECRET])
    before = studio.db.ledger()
    with TestClient(app) as c:
        _session(c, app)
        for path in ("summary", "attention", "activity", "ledger"):
            r = c.get(f"/api/v1/dashboard/{path}")
            assert r.status_code == 200
            assert SECRET not in r.text
            assert app.state.local_session not in r.text
        assert c.post("/api/v1/dashboard/summary").status_code == 405
    assert studio.db.ledger() == before

"""Orchestrator HTTP API + SSE through the real app (mock provider mode, fake LLM injected)."""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from tmi.llm.types import ChatResponse, Usage
from tmi.studio import Studio
from tmi.web import server
from web_auth import authorize

P = "/api/v1/orchestrator"
PLAN = json.dumps({"summary": "two step", "subtasks": [
    {"id": "a", "title": "research", "agent": "research", "inputs": "find facts", "depends_on": []},
    {"id": "b", "title": "write", "agent": "document", "inputs": "write it up", "depends_on": ["a"]}]})


def fake_factory(*, task, subtask, agent, purpose):
    class LLM:
        def complete(self, request, **kw):
            text = PLAN if purpose == "plan" else f"output for {subtask['id'] if subtask else purpose} " * 4
            return ChatResponse(text, [], Usage(12, 6), "stop", "fake", "fake-1", cost_usd=0.0)
    return LLM()


@pytest.fixture
def client(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("TMI_DATA_DIR", str(data))
    studio = Studio.open(project=tmp_path, data_path=data, use_process_env=False)
    app = server.create_app(studio)
    app.state.orchestrator.llm_factory = fake_factory
    with TestClient(app) as c:
        authorize(c)
        yield c
    studio.close()


def wait_status(c, tid, statuses, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        t = c.get(f"{P}/tasks/{tid}").json()
        if t["status"] in statuses:
            return t
        time.sleep(0.05)
    raise AssertionError(f"task stuck in {t['status']}")


def test_requires_session(tmp_path):
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "d", use_process_env=False)
    with TestClient(server.create_app(studio)) as c:
        assert c.get(f"{P}/agents").status_code == 401
    studio.close()


def test_agents_crud(client):
    agents = client.get(f"{P}/agents").json()["agents"]
    ids = [a["id"] for a in agents]
    assert ids[:2] == ["chief_of_staff", "research"] and "security_qa" in ids and len(ids) == 15
    tools = {t["name"] for t in client.get(f"{P}/tools").json()["tools"]}
    assert "web_research" in tools and "recall" in tools
    r = client.post(f"{P}/agents", json={"name": "Thumbnail bot", "tools": ["generate_image"], "model": "local"})
    assert r.status_code == 201
    aid = r.json()["id"]
    assert client.patch(f"{P}/agents/{aid}", json={"description": "makes thumbs"}).json()["description"] == "makes thumbs"
    assert client.post(f"{P}/agents", json={"name": "x", "tools": ["not_a_tool"]}).status_code == 400
    assert client.patch(f"{P}/agents/research", json={"name": "Hacked"}).status_code == 403
    assert client.delete(f"{P}/agents/security_qa").status_code == 403
    assert client.delete(f"{P}/agents/{aid}").json() == {"deleted": True}
    assert client.get(f"{P}/agents/{aid}").status_code == 404


def test_task_lifecycle_and_sse(client):
    r = client.post(f"{P}/tasks", json={"request": "research the topic then write a report with a team of agents",
                                        "mode": "orchestrate"})
    assert r.status_code == 201
    tid = r.json()["id"]
    t = wait_status(client, tid, {"completed", "failed"})
    assert t["status"] == "completed", t
    assert [s["status"] for s in t["plan"]["subtasks"]] == ["completed", "completed"]
    assert t["plan"]["subtasks"][0]["provider"] == "fake" and t["usage"]["input_tokens"] > 0
    with client.stream("GET", f"{P}/tasks/{tid}/events") as resp:
        assert resp.headers["content-type"].startswith("text/event-stream")
        body = "".join(resp.iter_text())
    events = [line[7:] for line in body.splitlines() if line.startswith("event: ")]
    for name in ("task.status", "task.plan", "subtask.status", "agent.activity", "tokens", "deliverable",
                 "qa.result", "done"):
        assert name in events, name
    assert "id: 1\n" in body
    log = client.get(f"{P}/tasks/{tid}/events/log", params={"after": 3}).json()["events"]
    assert log and log[0]["seq"] == 4
    assert len(client.get(f"{P}/tasks/{tid}/deliverables").json()["deliverables"]) == 2
    assert client.get(f"{P}/deliverables").json()["deliverables"]
    assert any(x["id"] == tid for x in client.get(f"{P}/tasks").json()["tasks"])
    assert client.post(f"{P}/tasks/{tid}/pause").status_code == 409
    assert client.get("/api/tasks/" + tid).json()["kind"] == "orchestrator"  # unified task records


def test_plan_approval_cancel_and_route(client):
    tid = client.post(f"{P}/tasks", json={"request": "research then write with agents", "mode": "orchestrate",
                                          "require_plan_approval": True}).json()["id"]
    t = wait_status(client, tid, {"awaiting_approval"})
    assert client.get(f"{P}/tasks/{tid}/approvals").json()["approvals"][0]["kind"] == "plan"
    assert client.post(f"{P}/tasks/{tid}/plan/approve", json={"decision": "maybe"}).status_code == 400
    client.post(f"{P}/tasks/{tid}/plan/approve", json={"decision": "approve"})
    assert wait_status(client, tid, {"completed"})["status"] == "completed"

    tid2 = client.post(f"{P}/tasks", json={"request": "x then y with agents", "mode": "orchestrate",
                                           "require_plan_approval": True}).json()["id"]
    wait_status(client, tid2, {"awaiting_approval"})
    assert client.post(f"{P}/tasks/{tid2}/cancel").json()["status"] == "cancelled"
    assert client.post(f"{P}/tasks/{tid2}/retry").status_code == 200
    assert client.get(f"{P}/tasks/nope").status_code == 404
    assert client.post(f"{P}/tasks", json={"request": "x", "mode": "bogus"}).status_code == 400

    assert client.post(f"{P}/route", json={"text": "hello"}).json()["mode"] == "single"
    out = client.post(f"{P}/route", json={"text": "1. research rivals\n2. write a report\n3. make slides",
                                          "create": True}).json()
    assert out["mode"] == "orchestrator" and out["task"]["id"].startswith("ot_")


@pytest.mark.parametrize("secret", ["true", "1000"])
def test_full_mock_mode_task_through_api(tmp_path, monkeypatch, secret):
    """Regression: no injected LLM (real MockLLM path), and a secret value that collides with JSON
    literals/numbers used to corrupt stored rows (JSONDecodeError on events/log and failed tasks)."""
    data = tmp_path / "data"
    monkeypatch.setenv("TMI_DATA_DIR", str(data))
    studio = Studio.open(project=tmp_path, data_path=data, use_process_env=False,
                         environ={"OPENAI_API_KEY": secret})
    assert secret in studio.settings.secret_values() and studio.settings.provider_mode != "live"
    with TestClient(server.create_app(studio)) as c:
        authorize(c)
        for mode, text in (("orchestrate", "research the market then write a report then make slides"),
                           ("auto", "hello")):
            r = c.post(f"{P}/tasks", json={"request": text, "mode": mode,
                                           "limits": {"max_tokens": 1000 if secret == "1000" else 200000}})
            assert r.status_code == 201, r.text
            t = wait_status(c, r.json()["id"], {"completed", "failed"})
            assert t["status"] == "completed", (t["errors"], t["notice"])
            assert t["resumable"] is False and t["outputs"]["final"]
            log = c.get(f"{P}/tasks/{t['id']}/events/log")
            assert log.status_code == 200
            assert not any(e.get("unreadable") for e in log.json()["events"])
            with c.stream("GET", f"{P}/tasks/{t['id']}/events") as resp:
                body = "".join(resp.iter_text())
            for line in body.splitlines():
                if line.startswith("data: "):
                    json.loads(line[6:])
            assert c.get(f"{P}/tasks").status_code == 200
            assert c.get(f"{P}/tasks/{t['id']}/deliverables").status_code == 200
    studio.close()


def test_store_reads_survive_corrupt_rows(tmp_path):
    from tmi.orchestrator.store import OrchestratorStore

    st = OrchestratorStore(tmp_path / "o.db", lambda: ["true"])
    ev = st.add_event("t1", "task.status", {"resumable": True, "note": "it is true"})
    assert ev["resumable"] is True and ev["note"] == "it is ****"
    with st._conn() as conn:
        conn.execute("INSERT INTO orch_events (task_id, seq, ts, type, data) VALUES ('t1', 2, 0, 'x', '{\"a\": ****true}')")
    evs = st.events("t1")
    assert evs[0]["resumable"] is True and evs[1]["unreadable"] is True

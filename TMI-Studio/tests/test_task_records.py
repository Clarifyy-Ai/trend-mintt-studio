"""Unified task records: transitions, evidence-based final status, redaction, endpoints, auto mapping."""

from web_auth import authorize
import base64
import json

import pytest

from tmi import task_records as tr

KEY = "sk-fake-secret-key-123456"


def test_valid_and_invalid_transitions(tmp_path):
    st = tr.TaskStore(tmp_path)
    st.create("t1", request="hi")
    for s in (tr.ANALYZING, tr.PLANNING, tr.VALIDATING, tr.EXECUTING, tr.VERIFYING, tr.DELIVERING, tr.COMPLETED):
        st.transition("t1", s)
    assert st.get("t1")["status"] == tr.COMPLETED
    with pytest.raises(tr.InvalidTransition):
        st.transition("t1", tr.EXECUTING)  # terminal
    st.create("t2", request="x")
    with pytest.raises(tr.InvalidTransition):
        st.transition("t2", tr.COMPLETED)  # cannot skip straight to success
    with pytest.raises(tr.InvalidTransition):
        st.transition("t2", "BOGUS")
    st.transition("t2", tr.CANCELLED)
    assert [e["state"] for e in st.get("t2")["events"] if "state" in e] == [tr.RECEIVED, tr.CANCELLED]


def test_redaction_and_input_names_only(tmp_path):
    st = tr.TaskStore(tmp_path, secrets=[KEY])
    st.create("t", request=f"use {KEY} please", inputs=[str(tmp_path / "secret" / "a.png")])
    st.update("t", errors={"error": f"bad key {KEY}"})
    raw = b"".join(p.read_bytes() for p in (st.path, st.path.with_name(st.path.name + "-wal")) if p.exists())
    assert KEY.encode() not in raw
    rec = st.get("t")
    assert rec["inputs"] == ["a.png"] and KEY not in json.dumps(rec)


def test_evidence_failure_is_not_completed(tmp_path):
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"\x89PNG\r\n\x1a\nnot really")
    checks = tr.verify_tool_result("generate_image", {"paths": [str(bad)]})
    assert any(c["passed"] is False for c in checks)
    assert tr.final_status(checks) == tr.FAILED
    from PIL import Image
    good = tmp_path / "good.png"
    Image.new("RGB", (8, 6)).save(good)
    ok = tr.verify_tool_result("generate_image", {"paths": [str(good)]})
    assert all(c["passed"] for c in ok) and any(c["detail"] == "8x6" for c in ok)
    assert tr.final_status(ok + checks) == tr.PARTIALLY_COMPLETED
    assert tr.final_status(ok) == tr.COMPLETED
    assert tr.verify_research({"answer": "trust me", "sources": []})[0]["passed"] is False
    assert tr.verify_research({"sources": [{"url": "https://e.com"}]})[0]["passed"] is True
    assert tr.verify_terminal({"exit_code": 2})[0]["passed"] is False
    assert tr.verify_tests({"passed": False})[0]["passed"] is False
    assert tr.verify_tool_result("generate_video", {"path": str(tmp_path / "missing.mp4")})[0]["passed"] is False


def test_auto_run_maps_states_and_fake_image_fails_evidence(tmp_path):
    from tmi import auto_agent
    from tmi.http_client import HttpResponse
    from tmi.studio import Studio

    png = base64.b64encode(b"\x89PNG\r\n\x1a\nfakeimage").decode()
    replies = [{"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {
        "name": "generate_image", "arguments": json.dumps({"prompt": "temple"})}}]},
        {"role": "assistant", "content": "Here is your perfect image!"}]

    def fake(method, url, headers, body, timeout):
        if url.endswith("/chat/completions"):
            return HttpResponse(200, {}, json.dumps({"choices": [{"message": replies.pop(0)}],
                                                     "usage": {"prompt_tokens": 5, "completion_tokens": 5}}).encode())
        return HttpResponse(200, {}, json.dumps({"data": [{"b64_json": png}]}).encode())

    env = {"TMI_PROVIDER_MODE": "live", "OPENAI_API_KEY": KEY, "TMI_OLLAMA_FALLBACK": "0"}
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False, environ=env,
                         transport=fake)
    try:
        agent = studio.active_agent()
        row = studio.gate.request_spend(provider="openai", operation="chat", amount_usd=0.5)
        studio.gate.grant(row["id"])
        conv = studio.db.active_conversation_id(agent["id"])
        run = auto_agent.start_run(studio, agent, conv, "make an image of a temple", row["id"])
        v = auto_agent.advance(studio, run["id"])
        assert v["status"] == "awaiting_approval"
        st = tr.store_for(studio.settings.data_dir)
        assert st.get(run["id"])["status"] == tr.WAITING_FOR_APPROVAL
        auto_agent.resolve(studio, run["id"], "approve")
        v = auto_agent.advance(studio, run["id"])
        assert v["status"] == "done"
        rec = st.get(run["id"])
        assert rec["status"] == tr.FAILED  # model said "perfect", but the PNG does not open
        assert "generate_image" in rec["tools_used"] and rec["approvals"]
        states = [e["state"] for e in rec["events"] if "state" in e]
        assert states[:3] == [tr.RECEIVED, tr.ANALYZING, tr.PLANNING] and tr.VERIFYING in states
        assert KEY not in json.dumps(rec)

        from fastapi.testclient import TestClient
        from tmi.web.server import create_app
        c = TestClient(create_app(studio))
        assert authorize(c).status_code == 200  # local session cookie
        assert any(t["id"] == run["id"] for t in c.get("/api/tasks").json()["tasks"])
        assert c.get(f"/api/tasks/{run['id']}").json()["status"] == tr.FAILED
        assert c.get("/api/tasks/nope").status_code == 404
    finally:
        studio.close()

"""Web API smoke tests: temp data dir, mock mode, no network."""

from web_auth import authorize
import base64
import json

import pytest
from fastapi.testclient import TestClient

from tmi.studio import Studio
from tmi.http_client import HttpResponse
from tmi.web import server


@pytest.fixture
def client(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.setenv("TMI_DATA_DIR", str(data))
    monkeypatch.delenv("TMI_ENV_FILE", raising=False)
    studio = Studio.open(project=tmp_path, data_path=data, use_process_env=False, start_workers=True)
    app = server.create_app(studio)
    with TestClient(app) as c:
        authorize(c)  # Establish the local desktop session cookie.
        c.studio = studio
        yield c
    studio.close()


def test_index_and_health(client):
    assert "Trend Mintt" in client.get("/").text
    assert client.get("/static/app.js").status_code == 200
    body = client.get("/api/health").json()
    assert body["ok"] and body["mode"] == "mock"


def test_local_session_rejects_untrusted_requests(client):
    token = client.app.state.local_session
    good = {"Authorization": f"Bearer {token}"}
    with TestClient(client.app) as fresh:
        # Missing or invalid token -> 401.
        assert fresh.get("/api/settings").status_code == 401
        assert fresh.post("/api/settings", json={"settings": {}}).status_code == 401
        assert fresh.get("/api/settings", headers={"Authorization": "Bearer wrong"}).status_code == 401
        # An anonymous shell page never leaks the token or grants a session.
        assert fresh.get("/").status_code == 200
        assert fresh.get("/api/settings").status_code == 401
        # Untrusted host / origin / cross-site -> 403, even with a valid token.
        assert fresh.get("/", headers={"Host": "evil.example"}).status_code == 403
        assert fresh.get("/api/settings", headers={"Host": "evil.example", **good}).status_code == 403
        assert fresh.get("/api/settings", headers={"Origin": "https://evil.example", **good}).status_code == 403
        assert fresh.get("/api/settings", headers={"Sec-Fetch-Site": "cross-site", **good}).status_code == 403
        assert fresh.get("/api/settings", headers=good).status_code == 200


def test_conversation_crud(client):
    created = client.post("/api/conversations", json={"title": "First"}).json()
    cid = created["id"]
    assert any(c["id"] == cid for c in client.get("/api/conversations").json()["conversations"])
    assert client.patch(f"/api/conversations/{cid}", json={"title": "Renamed"}).json()["title"] == "Renamed"
    assert client.get("/api/conversations", params={"q": "Renamed"}).json()["conversations"][0]["id"] == cid
    assert client.post(f"/api/conversations/{cid}/select").status_code == 200
    assert client.delete(f"/api/conversations/{cid}").status_code == 200
    assert all(c["id"] != cid for c in client.get("/api/conversations").json()["conversations"])
    assert client.patch("/api/conversations/nope", json={"title": "x"}).status_code == 404


def test_send_message_mock_reply_via_job(client):
    cid = client.post("/api/conversations", json={}).json()["id"]
    r = client.post(f"/api/conversations/{cid}/messages", json={"text": "Hello"})
    assert r.status_code == 202 and r.json()["status"] == "queued"
    job = client.studio.jobs.wait(r.json()["job_id"], timeout=20)
    assert job["status"] == "done"
    assert client.get(f"/api/jobs/{job['id']}").json()["status"] == "done"
    roles = [m["role"] for m in client.get(f"/api/conversations/{cid}/messages").json()["messages"]]
    assert roles[:2] == ["user", "assistant"]
    assert client.post(f"/api/conversations/{cid}/messages", json={"text": "  "}).status_code == 400
    assert any(j["id"] == job["id"] for j in client.get("/api/jobs").json()["jobs"])


def test_approvals_wired_to_gate(client):
    row = client.studio.gate.request_spend(provider="openai", operation="chat", amount_usd=0.2)
    pending = client.get("/api/approvals").json()
    assert pending["approvals"][0]["id"] == row["id"] and pending["approvals"][0]["amount_inr"] > 0
    assert client.post(f"/api/approvals/{row['id']}/approve").json()["status"] == "granted"
    row2 = client.studio.gate.request_spend(provider="gemini", operation="chat", amount_usd=0.1)
    assert client.post(f"/api/approvals/{row2['id']}/deny").json()["status"] == "denied"
    assert client.post("/api/approvals/missing/approve").status_code == 404


def test_settings_never_return_key_values(client, tmp_path):
    secret = "sk-test-SECRETVALUE1234567890"
    r = client.post("/api/settings", json={"keys": {"OPENAI_API_KEY": secret}})
    assert r.status_code == 200
    assert secret not in r.text
    s = client.get("/api/settings")
    assert secret not in s.text and s.json()["keys"]["OPENAI_API_KEY"]["set"]
    assert secret not in (tmp_path / ".env").read_text(encoding="utf-8")  # key lives in the vault
    assert secret not in client.get("/api/providers").text
    assert client.post("/api/settings", json={"keys": {"BOGUS": "x"}}).status_code == 400


def test_openai_image_model_check_and_save(client, tmp_path):
    client.post("/api/settings", json={"keys": {"OPENAI_API_KEY": "sk-local-test"}})

    def transport(method, url, headers, body, timeout):
        assert method == "GET" and body is None and url.endswith("/v1/models")
        return HttpResponse(200, {}, json.dumps({"data": [
            {"id": "gpt-image-1"}, {"id": "gpt-image-2.5-flare"},
            {"id": "gpt-image-2.6-sunburst"}, {"id": "gpt-6-luna"}]}).encode())

    client.studio.transport = transport
    models = client.post("/api/settings/openai-image-models").json()
    assert models["connected"] and not models["generation_verified"]
    assert models["models"] == ["gpt-image-2.5-flare", "gpt-image-2.6-sunburst"]
    saved = client.post("/api/settings", json={"settings": {"TMI_OPENAI_IMAGE_MODEL": "gpt-image-2.6-sunburst"}})
    assert saved.status_code == 200 and saved.json()["models"]["openai_image"] == "gpt-image-2.6-sunburst"
    assert "TMI_OPENAI_IMAGE_MODEL=gpt-image-2.6-sunburst" in (tmp_path / ".env").read_text(encoding="utf-8")
    assert client.post("/api/settings", json={"settings": {"TMI_OPENAI_IMAGE_MODEL": "gpt-image-1"}}).status_code == 400


def test_image_mode_approval_to_viewable_media(client):
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
    calls = []

    def transport(method, url, headers, body, timeout):
        calls.append((method, url, json.loads(body)))
        return HttpResponse(200, {}, json.dumps({"data": [{"b64_json": base64.b64encode(png).decode()}]}).encode())

    client.post("/api/settings", json={"keys": {"OPENAI_API_KEY": "sk-local-test"},
                                       "settings": {"TMI_PROVIDER_MODE": "live"}})
    client.studio.transport = transport
    first = client.post("/api/modes/image", json={"prompt": "a temple"}).json()
    assert first["status"] == "approval_required"
    assert calls == []
    approval_id = first["approval"]["id"]
    client.post(f"/api/approvals/{approval_id}/approve")
    second = client.post("/api/modes/image", json={"prompt": "a temple", "approval_id": approval_id}).json()
    assert second["urls"] and second["urls"][0].startswith("/media/media/images/")
    assert client.get(second["urls"][0]).content == png
    assert calls[0][0] == "POST" and calls[0][2]["model"] == "gpt-image-2.5-flare"


def test_media_restricted_to_data_dir(client, tmp_path):
    data = client.studio.settings.data_dir
    img = data / "episodes" / "ep1" / "out.png"
    img.parent.mkdir(parents=True)
    img.write_bytes(b"\x89PNG\r\n\x1a\n")
    (tmp_path / "outside.png").write_bytes(b"x")
    media = client.get("/api/media").json()["media"]
    assert media[0]["path"] == "episodes/ep1/out.png"
    assert client.get("/media/episodes/ep1/out.png").status_code == 200
    assert client.get("/media/../outside.png").status_code == 404
    assert client.get("/media/%2e%2e/outside.png").status_code == 404
    assert client.get("/media/studio.db").status_code == 404
    private = data / "terminal" / "audit.json"
    private.parent.mkdir(parents=True)
    private.write_text('{"private":true}', encoding="utf-8")
    assert client.get("/media/terminal/audit.json").status_code == 404
    assert client.get("/media/episodes/ep1/episode.json").status_code == 404
    assert client.get("/api/projects").json()["projects"][0]["id"] == "ep1"


def test_tool_registry_dispatch(client, monkeypatch):
    assert client.post("/api/tools/nothing").status_code == 404
    monkeypatch.setitem(server.TOOL_REGISTRY, "echo", lambda studio, payload: {"text": payload.get("prompt")})
    assert "echo" in client.get("/api/tools").json()["tools"]
    assert client.post("/api/tools/echo", json={"prompt": "hi"}).json() == {"text": "hi"}

    def boom(studio, payload):
        raise RuntimeError("bad")
    monkeypatch.setitem(server.TOOL_REGISTRY, "boom", boom)
    assert client.post("/api/tools/boom", json={}).status_code == 400


def test_attachment_upload(client):
    cid = client.post("/api/conversations", json={}).json()["id"]
    r = client.post(f"/api/conversations/{cid}/attachments", files={"file": ("notes.txt", b"hello notes", "text/plain")})
    assert r.status_code == 200, r.text
    bad = client.post(f"/api/conversations/{cid}/attachments", files={"file": ("x.exe", b"MZ", "application/octet-stream")})
    assert bad.status_code == 400


def test_all_tools_registered(client):
    tools = client.get("/api/tools").json()["tools"]
    for name in ("image_generate", "video_text_to_video", "web_answer", "code_propose_fix", "browser_open",
                 "browser_login_assist", "code_register_workspace"):
        assert name in tools


def test_paid_modes_refuse_in_mock_mode(client):
    for mode in ("image", "video", "research"):
        r = client.post(f"/api/modes/{mode}", json={"prompt": "a temple at sunset"})
        assert r.status_code == 200 and r.json()["ok"] is False and "live" in r.json()["text"]


def test_code_mode_workspace_and_test_allowlist(client, tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    assert client.post("/api/modes/code", json={"prompt": f"/workspace {ws}"}).status_code == 200
    r = client.post("/api/modes/code", json={"prompt": "/test rm -rf /"})
    assert r.status_code == 400


def test_browser_mode_blocks_file_urls_and_handoff_empty(client):
    r = client.post("/api/modes/browser", json={"prompt": "open file:///C:/Windows/win.ini"})
    assert r.status_code == 400 or r.json().get("ok") is False
    assert client.get("/api/handoff").json()["requests"] == []
    assert client.post("/api/handoff/nope", json={"value": "x"}).status_code == 404


def test_browser_mode_task_queues_job_in_live_mode(tmp_path, monkeypatch):
    import json as _json

    from tmi.http_client import HttpResponse

    calls = []

    def transport(method, url, headers, body, timeout):
        calls.append(body)
        msg = {"role": "assistant", "content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {
            "name": "finish", "arguments": _json.dumps({"summary": "nothing to do", "result": "ok"})}}]}
        return HttpResponse(200, {}, _json.dumps({"choices": [{"message": msg}]}).encode())

    class FakeSession:
        def detect(self):
            return {"captcha": False}

        def snapshot(self, max_text=0):
            return {"url": "about:blank", "title": "", "elements": [], "text": ""}

        def screenshot(self, full_page=False):
            from tmi.tools.browser_control import BrowserError
            raise BrowserError("no page")

    from tmi.tools import browser_control
    monkeypatch.setattr(browser_control, "get_session", lambda: FakeSession())
    data = tmp_path / "data"
    monkeypatch.delenv("TMI_ENV_FILE", raising=False)
    studio = Studio.open(project=tmp_path, data_path=data, use_process_env=False, start_workers=True,
                         environ={"TMI_PROVIDER_MODE": "live", "OPENAI_API_KEY": "sk-test-abcdefgh12345"},
                         transport=transport)
    app = server.create_app(studio)
    try:
        with TestClient(app) as c:
            authorize(c)
            r = c.post("/api/modes/browser", json={"prompt": "search youtube for telugu documentaries and list the top 5"})
            body = r.json()
            assert body["status"] == "approval_required" and calls == []
            appr = body["approval"]["id"]
            assert c.post(f"/api/approvals/{appr}/approve").status_code == 200
            r = c.post("/api/modes/browser", json={"prompt": "search youtube for telugu documentaries and list the top 5",
                                                    "approval_id": appr})
            job_id = r.json()["job_id"]
            assert r.json()["status"] == "queued"
            job = studio.jobs.wait(job_id, timeout=20)
            assert job["status"] == "done", job
            result = _json.loads(job["result"]) if isinstance(job["result"], str) else job["result"]
            assert "nothing to do" in result["text"] and len(calls) == 1
            assert c.get(f"/api/jobs/{job_id}/steps").json()["steps"][0]["action"] == "finish"
            # the parent approval cannot be reused
            r = c.post("/api/modes/browser", json={"prompt": "do it again please", "approval_id": appr})
            assert r.status_code == 400
    finally:
        studio.close()


def test_terminal_mode_propose_approve_run_and_block(client):
    r = client.post("/api/modes/terminal", json={"prompt": "python --version"}).json()
    t = r["terminal"]
    assert t["status"] in ("pending", "approved")
    if t["status"] == "pending":
        assert client.post("/api/tools/terminal_approve", json={"id": t["id"]}).json()["ok"]
    out = client.post("/api/tools/terminal_run", json={"id": t["id"]}).json()
    res = out["result"]
    assert out["ok"] and "Python" in (res.get("stdout", "") + res.get("stderr", ""))
    blocked = client.post("/api/modes/terminal", json={"prompt": "format C:"}).json()["terminal"]
    assert blocked["status"] == "blocked"
    assert client.post("/api/tools/terminal_run", json={"id": blocked["id"]}).json()["ok"] is False


def test_missing_key_gives_clear_message(client, monkeypatch):
    monkeypatch.setattr(client.studio.settings, "provider_mode", "live", raising=False)
    r = client.post("/api/modes/image", json={"prompt": "a temple"}).json()
    assert r["ok"] is False and "API_KEY" in r["text"]


def test_modes_select_connected_providers_without_spending(tmp_path):
    from tmi.tools import web_research

    calls = []
    def unexpected(*args):
        calls.append(args)
        raise AssertionError("Provider call before approval")

    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
                         environ={"TMI_PROVIDER_MODE": "live", "GEMINI_API_KEY": "fake-gemini",
                                  "SERPER_API_KEY": "fake-serper", "KLING_API_KEY": "fake-kling",
                                  "TMI_OLLAMA_FALLBACK": "0"}, transport=unexpected)
    try:
        with TestClient(server.create_app(studio)) as c:
            authorize(c)
            assert web_research._wr().transport is unexpected
            assert web_research._wr().search_provider == "serper"
            assert web_research._wr().llm_provider == "gemini"
            image = c.post("/api/modes/image", json={"prompt": "a temple"}).json()
            video = c.post("/api/modes/video", json={"prompt": "a temple"}).json()
            research = c.post("/api/modes/research", json={"prompt": "temple history"}).json()
            assert image["approval"]["provider"] == "gemini"
            assert video["approval"]["provider"] == "kling"
            assert research["approval"]["provider"] == "research"
            assert calls == []
    finally:
        studio.close()

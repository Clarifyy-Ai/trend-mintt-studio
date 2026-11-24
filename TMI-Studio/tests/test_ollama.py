"""Ollama local fallback: fake transports only (no real Ollama or cloud calls)."""

import json
import re
import urllib.error

import pytest

from tmi import providers
from tmi.agent_runtime import run_live_agent
from tmi.errors import ProviderError
from tmi.http_client import HttpResponse
from tmi.studio import Studio
from tmi.tools import capabilities
from tmi.tools.code_assist import CodeAssist


def _studio(tmp_path, **env):
    base = {"TMI_PROVIDER_MODE": "live", "TMI_ALLOW_LIVE_RUN": "1"}
    base.update(env)
    return Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False, environ=base)


class Fake:
    """Routes by URL: Ollama /api/chat gets scripted messages; cloud returns a status or text."""

    def __init__(self, ollama=None, cloud_status=200, cloud_exc=None):
        self.ollama = list(ollama or [{"role": "assistant", "content": "local answer"}])
        self.cloud_status, self.cloud_exc = cloud_status, cloud_exc
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, method, url, headers, body, timeout):
        data = json.loads(body) if body else {}
        self.calls.append((url, data))
        if "/api/chat" in url:
            msg = self.ollama.pop(0) if self.ollama else {"role": "assistant", "content": "done"}
            return HttpResponse(200, {}, json.dumps({"model": data["model"], "message": msg}).encode())
        if self.cloud_exc:
            raise self.cloud_exc
        if self.cloud_status != 200:
            return HttpResponse(self.cloud_status, {}, b'{"error": "nope"}')
        return HttpResponse(200, {}, json.dumps({"choices": [{"message": {"content": "cloud answer"}}],
                                                 "usage": {"prompt_tokens": 10, "completion_tokens": 5}}).encode())

    def ollama_calls(self):
        return [c for c in self.calls if "/api/chat" in c[0]]


def _grant(studio, provider="openai", amount=1.0):
    row = studio.gate.request_spend(provider=provider, operation="chat", amount_usd=amount)
    studio.gate.grant(row["id"])
    return row["id"]


def _ledger(studio):
    return [dict(r) for r in studio.db.ledger()]


def test_ollama_chat_text_and_tool_call_parsing(tmp_path):
    s = _studio(tmp_path)
    fake = Fake([{"role": "assistant", "content": "", "tool_calls": [
        {"function": {"name": "list_projects", "arguments": {"limit": 2}}},
        {"function": {"name": "open_project", "arguments": '{"project_id": "p1"}'}}]}])
    tools = [{"type": "function", "function": {"name": "list_projects", "parameters": {"type": "object"}}}]
    out = providers.ollama_chat(s.settings, fake, messages=[{"role": "user", "content": "hi"}], tools=tools,
                                gate=s.gate)
    url, body = fake.calls[0]
    assert url == "http://127.0.0.1:11434/api/chat"
    assert body["stream"] is False and body["model"] == "qwen2.5:7b" and body["tools"] == tools
    assert out["calls"] == [{"id": "0", "name": "list_projects", "arguments": {"limit": 2}},
                            {"id": "1", "name": "open_project", "arguments": {"project_id": "p1"}}]
    rows = _ledger(s)
    assert rows[-1]["provider"] == "ollama" and rows[-1]["actual_usd"] == 0 and rows[-1]["approval_id"] == ""
    assert s.db.approvals() == [] and s.db.spent_usd() == 0
    s.close()


def test_non_localhost_url_rejected_unless_allowed(tmp_path):
    s = _studio(tmp_path, TMI_OLLAMA_URL="http://evil.example.com:11434")
    fake = Fake()
    with pytest.raises(ProviderError, match="localhost"):
        providers.ollama_chat(s.settings, fake, messages=[{"role": "user", "content": "x"}])
    assert fake.calls == []
    assert providers.ollama_status(s.settings)["running"] is False
    s.close()
    s2 = _studio(tmp_path / "b", TMI_OLLAMA_URL="http://gpu-box:11434", TMI_OLLAMA_ALLOW_REMOTE="1")
    assert providers.ollama_base_url(s2.settings) == "http://gpu-box:11434"
    s2.close()


def test_cloud_success_does_not_call_ollama(tmp_path):
    s = _studio(tmp_path, OPENAI_API_KEY="sk-test-123456")
    fake = Fake()
    out = providers.llm_text(s.settings, s.gate, fake, provider="openai", prompt="q", model="", approval_id=_grant(s))
    assert out["text"] == "cloud answer" and not out.get("fallback_notice")
    assert fake.ollama_calls() == []
    s.close()


@pytest.mark.parametrize("status,exc,reason", [
    (429, None, "quota"), (401, None, "bad key"), (503, None, "server error"),
    (200, urllib.error.URLError(TimeoutError("timed out")), "timeout"),
    (200, ConnectionRefusedError("refused"), "network error"),
])
def test_cloud_failure_falls_back_to_ollama_with_notice(tmp_path, status, exc, reason):
    s = _studio(tmp_path, OPENAI_API_KEY="sk-test-123456")
    fake = Fake(cloud_status=status, cloud_exc=exc)
    out = providers.llm_text(s.settings, s.gate, fake, provider="openai", prompt="q", approval_id=_grant(s))
    assert out["text"] == "local answer" and out["provider"] == "ollama"
    assert reason in out["fallback_notice"] and "OpenAI failed" in out["fallback_notice"]
    assert len(fake.ollama_calls()) == 1
    assert _ledger(s)[-1]["provider"] == "ollama" and _ledger(s)[-1]["actual_usd"] == 0
    s.close()


def test_cloud_400_is_surfaced_not_retried(tmp_path):
    s = _studio(tmp_path, OPENAI_API_KEY="sk-test-123456")
    fake = Fake(cloud_status=400)
    with pytest.raises(ProviderError, match="HTTP 400"):
        providers.llm_text(s.settings, s.gate, fake, provider="openai", prompt="q", approval_id=_grant(s))
    assert fake.ollama_calls() == []
    s.close()


def test_no_keys_uses_ollama_directly_without_approval(tmp_path):
    s = _studio(tmp_path)
    fake = Fake()
    out = providers.llm_text(s.settings, s.gate, fake, provider="openai", prompt="q")
    assert out["text"] == "local answer" and "No OpenAI key" in out["fallback_notice"]
    assert [c for c in fake.calls if "openai.com" in c[0]] == []
    assert s.db.approvals() == []
    # code assist propose_fix also works with no key and no approval
    (tmp_path / "ws").mkdir()
    fake2 = Fake([{"role": "assistant", "content": "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n"}])
    ca = CodeAssist(tmp_path / "ws", settings=s.settings, gate=s.gate, transport=fake2)
    res = ca.propose_fix("fix it")
    assert res["diff"].startswith("--- a/x.py") and res["fallback_notice"]
    s.close()


def test_fallback_toggle_off_surfaces_error(tmp_path):
    s = _studio(tmp_path, OPENAI_API_KEY="sk-test-123456", TMI_OLLAMA_FALLBACK="0")
    fake = Fake(cloud_status=429)
    with pytest.raises(ProviderError, match="429"):
        providers.llm_text(s.settings, s.gate, fake, provider="openai", prompt="q", approval_id=_grant(s))
    assert fake.ollama_calls() == []
    s.close()
    s2 = _studio(tmp_path / "b", TMI_OLLAMA_FALLBACK="0")
    with pytest.raises(Exception):
        providers.llm_text(s2.settings, s2.gate, Fake(), provider="openai", prompt="q")
    s2.close()


def test_agent_chat_tool_loop_with_ollama_no_keys(tmp_path):
    s = _studio(tmp_path)
    fake = Fake([
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "list_projects", "arguments": {}}}]},
        {"role": "assistant", "content": "You have no projects yet."},
    ])
    s.transport = fake
    agent = s.active_agent()
    reply = run_live_agent(s, agent, "list my projects", "ollama")
    assert "You have no projects yet." in reply and "local Ollama" in reply
    assert "found 0 projects" in reply
    second = fake.calls[1][1]["messages"]
    assert second[-1]["role"] == "tool" and second[-1]["tool_name"] == "list_projects"
    assert s.db.approvals() == [] and s.db.spent_usd() == 0
    s.close()


def test_agent_chat_cloud_429_falls_back(tmp_path):
    s = _studio(tmp_path, OPENAI_API_KEY="sk-test-123456", GEMINI_API_KEY="AIzaTEST123")
    fake = Fake([{"role": "assistant", "content": "local hello"}], cloud_status=429)
    s.transport = fake
    agent = s.active_agent() | {"provider": "openai", "model": "gpt-test"}
    reply = run_live_agent(s, agent, "hello", _grant(s, amount=1.0))
    assert reply.startswith("(OpenAI failed (quota/rate limit)") and "local hello" in reply
    s.close()


def test_capabilities_satisfied_by_ollama(monkeypatch, tmp_path):
    s = _studio(tmp_path)
    assert capabilities.check("explain this", settings=s.settings, has_ollama=True)["ok"]
    out = capabilities.check("explain this", settings=s.settings, has_ollama=False)
    assert not out["ok"] and "No AI brain connected" in out["message"] and "ollama pull qwen2.5:7b" in out["message"]
    monkeypatch.setattr(capabilities, "ollama_ready", lambda settings: True)
    assert capabilities.check("fix the bug in my code", settings=s.settings)["ok"]
    s.close()


def test_ollama_status_cached_and_models(tmp_path):
    s = _studio(tmp_path, TMI_OLLAMA_MODEL="llama3.2:3b")
    hits = []

    def tags(method, url, headers, body, timeout):
        hits.append(url)
        assert timeout <= 1.0
        return HttpResponse(200, {}, b'{"models":[{"name":"llama3.2:3b"},{"name":"qwen2.5:7b"}]}')

    st = providers.ollama_status(s.settings, tags, refresh=True)
    assert st["running"] and st["model_installed"] and st["models"] == ["llama3.2:3b", "qwen2.5:7b"]
    providers.ollama_status(s.settings, tags)
    assert len(hits) == 1
    s.close()


# ---- browser agent with ollama (needs playwright/chromium) ----------------------------
def _chromium_ok():
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch(headless=True).close()
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _chromium_ok(), reason="playwright/chromium not installed")
def test_browser_agent_runs_with_ollama_without_approval(tmp_path, monkeypatch):
    import http.server
    import threading

    from tmi.tools import browser_agent as ba
    from tmi.tools import browser_control as bc

    pages = {"/": b"<html><head><title>Fake Home</title></head><body><a href='/videos'>Videos</a></body></html>",
             "/videos": b"<html><head><title>Videos</title></head><body><ol><li>Telugu Doc One</li></ol></body></html>"}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(pages.get(self.path, b"<html><title>404</title></html>"))

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{srv.server_address[1]}"
    monkeypatch.setenv("TMI_BROWSER_HEADLESS", "1")
    s = _studio(tmp_path)
    session = bc.BrowserSession(profile_dir=s.settings.data_dir / "profile", headless=True,
                                screenshot_dir=s.settings.data_dir / "media" / "screenshots", handoff=bc.HandoffQueue(),
                                allow_loopback=True)

    def ref(user, label):
        for line in user.splitlines():
            m = re.match(r"(e\d+) ", line)
            if m and label.lower() in line.lower():
                return m.group(1)
        raise AssertionError(user)

    script = [lambda u: ("browser_open", {"url": site + "/"}),
              lambda u: ("browser_click", {"ref": ref(u, "link 'Videos")}),
              lambda u: ("finish", {"summary": "done", "result": "Telugu Doc One" if "Telugu Doc One" in u else "?"})]
    bodies = []

    def transport(method, url, headers, body, timeout):
        assert "/api/chat" in url
        data = json.loads(body)
        bodies.append(data)
        name, args = script.pop(0)(data["messages"][1]["content"])
        return HttpResponse(200, {}, json.dumps({"message": {"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": name, "arguments": args}}]}}).encode())

    try:
        out = ba.run_task(s, "list top videos", "", max_steps=5, transport=transport, session=session,
                          confirm_timeout=5)
        assert out["stopped"] == "finished" and out["result"] == "Telugu Doc One"
        assert "local Ollama" in out["fallback_notice"] and out["estimated_usd"] == 0
        assert s.db.approvals() == [] and s.db.spent_usd() == 0
        assert len(bodies) == 3 and bodies[0]["tools"]
    finally:
        session.shutdown()
        s.close()
        srv.shutdown()


def test_recover_text_tool_calls_from_qwen_json_content():
    from tmi.providers import recover_text_tool_calls as rec

    names = ["memory_add", "run_terminal_command"]
    out = rec({"text": '```json\n{"name": "memory_add", "arguments": {"text": "x"}}\n```', "calls": []}, names)
    assert out["calls"] == [{"id": "0", "name": "memory_add", "arguments": {"text": "x"}}] and out["text"] == ""
    out = rec({"text": '<tool_call>\n{"name": "run_terminal_command", "arguments": "{\\"command\\": \\"dir\\"}"}\n'
                       '</tool_call>', "calls": []}, names)
    assert out["calls"][0]["arguments"] == {"command": "dir"}
    plain = {"text": 'Use {"name": "memory_add"} like this', "calls": []}
    assert rec(plain, names) is plain  # prose is never turned into a call
    unknown = {"text": '{"name": "rm_rf", "arguments": {}}', "calls": []}
    assert rec(unknown, names)["calls"] == []  # only offered tools
    structured = {"text": "", "calls": [{"id": "0", "name": "memory_add", "arguments": {}}]}
    assert rec(structured, names) is structured

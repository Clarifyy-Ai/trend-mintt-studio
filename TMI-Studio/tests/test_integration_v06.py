"""v0.6 integration: memory, Telugu replies, voice endpoints, vision attachments, scheduler, desktop."""

from web_auth import authorize
import json
import threading
import time
from pathlib import Path

import pytest
from PIL import Image

from tmi import auto_agent
from tmi.http_client import HttpResponse
from tmi.studio import Studio

KEY = "sk-fake-secret-key-123456"


def _call(name, args, cid="call_1"):
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


def _say(text):
    return {"role": "assistant", "content": text}


class Fake:
    """Scripted OpenAI chat + audio replies; records request bodies and URLs."""

    def __init__(self, replies=()):
        self.replies = list(replies)
        self.chat_bodies, self.other = [], []

    def __call__(self, method, url, headers, body, timeout):
        if url.endswith("/chat/completions"):
            self.chat_bodies.append(body.decode() if isinstance(body, bytes) else str(body))
            return HttpResponse(200, {}, json.dumps({"choices": [{"message": self.replies.pop(0)}],
                                                      "usage": {"prompt_tokens": 50, "completion_tokens": 10}}).encode())
        self.other.append(url)
        if url.endswith("/audio/transcriptions"):
            return HttpResponse(200, {}, json.dumps({"text": "hello from openai", "language": "english"}).encode())
        if url.endswith("/audio/speech"):
            return HttpResponse(200, {}, b"ID3fake-mp3")
        raise AssertionError(f"unexpected request {url}")

    def system_prompt(self, i=0):
        return json.loads(self.chat_bodies[i])["messages"][0]["content"]

    def tool_names(self, i=0):
        return [t["function"]["name"] for t in json.loads(self.chat_bodies[i]).get("tools", [])]


@pytest.fixture
def make(tmp_path):
    made = []

    def _make(replies=(), extra=None):
        fake = Fake(replies)
        env = {"TMI_PROVIDER_MODE": "live", "OPENAI_API_KEY": KEY, "TMI_OLLAMA_FALLBACK": "0", **(extra or {})}
        studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
                             environ=env, transport=fake)
        made.append(studio)
        agent = studio.db.get_agent(studio.active_agent()["id"])
        row = studio.gate.request_spend(provider="openai", operation="chat", amount_usd=0.5)
        studio.gate.grant(row["id"])
        conv = studio.db.active_conversation_id(agent["id"])
        return studio, fake, agent, conv, row["id"]

    yield _make
    for studio in made:
        studio.close()


# ---------------------------------------------------------------- memory + language
def test_memory_context_injected_and_candidate_saved(make):
    studio, fake, agent, conv, chat = make([_say("Noted!"), _say("Sure.")])
    store = auto_agent.memory_store_for(studio)
    store.add("User's YouTube channel is Trend Mintt Telugu", "project")
    run = auto_agent.start_run(studio, agent, conv, "Remember that I prefer dark thumbnails for my channel", chat)
    v = auto_agent.advance(studio, run["id"])
    system = fake.system_prompt(0)
    assert system.startswith("Known about the user:") and "Trend Mintt Telugu" in system
    texts = [m["text"] for m in store.list()]
    assert any("dark thumbnails" in t for t in texts)
    assert "Saved to memory" in v["final"]
    # off switch: nothing injected, nothing saved
    auto_agent.set_memory_enabled(studio, False)
    run = auto_agent.start_run(studio, agent, conv, "remember that my channel color is lime", chat)
    assert "Known about the user" not in run["transcript"][0]["content"]
    assert not any("lime" in m["text"] for m in store.list())


def test_secret_is_never_auto_saved(make):
    studio, fake, agent, conv, chat = make()
    auto_agent.start_run(studio, agent, conv, "remember my password is hunter22", chat)
    assert auto_agent.memory_store_for(studio).count() == 0


def test_telugu_instruction_added_only_for_telugu(make):
    studio, fake, agent, conv, chat = make()
    run = auto_agent.start_run(studio, agent, conv, "నమస్కారం, ఈ రోజు ఏమి చేద్దాం?", chat)
    assert "Reply in Telugu script" in run["transcript"][0]["content"]
    run = auto_agent.start_run(studio, agent, conv, "hello there", chat)
    assert "Telugu script" not in run["transcript"][0]["content"]


# ---------------------------------------------------------------- vision
def _attach_image(studio, agent, tmp_path, name="photo.png"):
    from tmi.chat_files import attach_chat_file

    src = tmp_path / name
    Image.new("RGB", (8, 8), "red").save(src)
    return attach_chat_file(studio, agent["id"], src)


def test_vision_tool_gets_attachment_paths_only(make, tmp_path, monkeypatch):
    from tmi.tools import vision

    studio, fake, agent, conv, chat = make(
        [_call("vision_analyze", {"question": "what colour?", "approval_id": "x"}, "c0"),
         _call("vision_analyze", {"question": "what colour?"}), _say("It is red.")])
    # Ollama-only vision (no cloud key for vision path) keeps this free and unpaused.
    monkeypatch.setattr(auto_agent, "_vision_cloud", lambda s: None)
    item = _attach_image(studio, agent, tmp_path)
    seen = {}

    def fake_analyze(settings, gate, transport=None, **kw):
        seen.update(kw)
        vision.validate_paths(settings, kw["image_paths"], kw["allowed_paths"])
        return {"text": "red", "provider": "ollama", "fallback_notice": ""}

    monkeypatch.setattr(vision, "analyze_image", fake_analyze)
    run = auto_agent.start_run(studio, agent, conv, "what colour is my picture?", chat)
    assert run["allowed_paths"] == [item["path"]]
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "done" and "red" in v["final"]
    assert v["steps"][0]["status"] == "error"  # model-supplied approval_id is rejected as an unknown arg
    assert seen["allowed_paths"] == [item["path"]] and seen["image_paths"] == [item["path"]]
    assert seen["provider"] == "ollama" and seen["approval_id"] == ""


def test_vision_rejects_paths_outside_attachments(make, tmp_path, monkeypatch):
    studio, fake, agent, conv, chat = make()
    monkeypatch.setattr(auto_agent, "_vision_cloud", lambda s: None)
    outside = tmp_path / "outside.png"
    Image.new("RGB", (4, 4)).save(outside)
    run = auto_agent.start_run(studio, agent, conv, "look", chat)
    tool = next(t for t in auto_agent.EXTRA_TOOLS if t.name == "vision_analyze")
    res = tool.handler(studio, run, {"question": "q", "image_paths": [str(outside)]})
    assert "outside the allowed folders" in res["error"]


def test_vision_with_cloud_key_pauses_for_spend(make, tmp_path):
    studio, fake, agent, conv, chat = make()
    _attach_image(studio, agent, tmp_path)
    run = auto_agent.start_run(studio, agent, conv, "describe", chat)
    tool = next(t for t in auto_agent.EXTRA_TOOLS if t.name == "vision_analyze")
    res = tool.handler(studio, run, {"question": "describe"})
    assert res["__pause__"]["kind"] == "spend" and res["__pause__"]["action"]["provider"] == "openai"


# ---------------------------------------------------------------- voice endpoints
@pytest.fixture
def client(make):
    from fastapi.testclient import TestClient
    from tmi.web.server import create_app

    def _client(extra=None):
        studio, fake, agent, conv, _ = make(extra=extra)
        app = create_app(studio)
        app.state.voice_transport = fake
        c = TestClient(app)
        assert authorize(c).status_code == 200
        return c, app, studio, fake

    return _client


def test_transcribe_paid_needs_approval_then_runs(client):
    c, app, studio, fake = client()
    c.post("/api/voice/privacy", json={"prefer_local": False})  # cloud path even if faster-whisper is installed
    r = c.post("/api/voice/transcribe", files={"file": ("speech.webm", b"\x1aE\xdf\xa3audio", "audio/webm")}).json()
    assert r["status"] == "approval_required" and r["approval"]["operation"] == "transcribe" and not fake.other
    approval = r["approval"]["id"]
    assert c.post(f"/api/approvals/{approval}/approve").status_code == 200
    r2 = c.post(f"/api/voice/transcribe?upload_id={r['upload_id']}&approval_id={approval}").json()
    assert r2["text"] == "hello from openai" and r2["provider"] == "openai"
    assert fake.other == ["https://api.openai.com/v1/audio/transcriptions"]


def test_transcribe_free_fallback_without_key(client):
    c, app, studio, fake = client({"OPENAI_API_KEY": ""})
    app.state.voice_options = {"local_runner": lambda path, lang, model: {"text": "నమస్తే", "language": "te"}}
    r = c.post("/api/voice/transcribe", files={"file": ("speech.webm", b"audio", "audio/webm")}).json()
    assert r == {"status": "ok", "text": "నమస్తే", "language": "te", "provider": "local"}
    assert not fake.other
    assert c.post("/api/voice/transcribe", files={"file": ("x.exe", b"MZ", "application/octet-stream")}).status_code == 400


def test_speak_gated_then_served_via_media(client):
    c, app, studio, fake = client()
    r = c.post("/api/voice/speak", json={"text": "Hello there"}).json()
    assert r["status"] == "approval_required" and not fake.other
    c.post(f"/api/approvals/{r['approval']['id']}/approve")
    r2 = c.post("/api/voice/speak", json={"text": "Hello there", "approval_id": r["approval"]["id"]}).json()
    assert r2["url"].startswith("/media/media/voice/") and r2["provider"] == "openai"
    assert c.get(r2["url"]).content == b"ID3fake-mp3"


def test_speak_free_sapi_without_key(client):
    c, app, studio, fake = client({"OPENAI_API_KEY": ""})
    app.state.voice_options = {"sapi_check": lambda: True,
                               "sapi_runner": lambda text, dest, voice: Path(dest).write_bytes(b"RIFFwav")}
    r = c.post("/api/voice/speak", json={"text": "Hello"}).json()
    assert r["provider"] == "sapi" and r["url"].endswith(".wav")
    bad = c.post("/api/voice/speak", json={"text": "నమస్తే"})
    assert bad.status_code == 400 and "English only" in bad.json()["detail"]


def test_voice_approval_is_bound_to_exact_input(client):
    c, app, studio, fake = client()
    c.post("/api/voice/privacy", json={"prefer_local": False})  # cloud path even if faster-whisper is installed
    first = c.post("/api/voice/speak", json={"text": "First reply"}).json()["approval"]
    c.post(f"/api/approvals/{first['id']}/approve")
    changed = c.post("/api/voice/speak", json={"text": "Second reply", "approval_id": first["id"]})
    assert changed.status_code == 400 and not fake.other

    audio = c.post("/api/voice/transcribe", files={"file": ("one.webm", b"first audio", "audio/webm")}).json()
    c.post(f"/api/approvals/{audio['approval']['id']}/approve")
    other = c.post("/api/voice/transcribe", files={"file": ("two.webm", b"other audio", "audio/webm")}).json()
    changed = c.post(f"/api/voice/transcribe?upload_id={other['upload_id']}&approval_id={audio['approval']['id']}")
    assert changed.status_code == 400 and not fake.other


def test_voice_upload_limit_and_vision_conversation_scope(client, make, tmp_path, monkeypatch):
    from tmi.tools import voice
    from tmi.chat_files import attach_chat_file

    c, app, studio, fake = client({"OPENAI_API_KEY": ""})
    monkeypatch.setattr(voice, "MAX_AUDIO_BYTES", 4)
    too_large = c.post("/api/voice/transcribe", files={"file": ("speech.webm", b"12345", "audio/webm")})
    assert too_large.status_code == 413
    assert not list((studio.settings.data_dir / "media" / "voice" / "uploads").glob("*.webm"))

    agent = studio.active_agent()
    src = tmp_path / "scope.png"
    Image.new("RGB", (8, 8), "lime").save(src)
    item = attach_chat_file(studio, agent["id"], src)
    other = c.post("/api/conversations", json={}).json()["id"]
    blocked = c.post("/api/vision", json={"path": item["path"], "conversation_id": other,
                                           "question": "What color?"})
    assert blocked.status_code == 400 and not fake.other


def test_vision_approval_is_bound_to_image_and_question(client, tmp_path, monkeypatch):
    from tmi.chat_files import attach_chat_file
    from tmi.tools import vision

    c, app, studio, fake = client()
    agent = studio.active_agent()
    conv = studio.db.active_conversation_id(agent["id"])
    src = tmp_path / "approved.png"
    Image.new("RGB", (8, 8), "red").save(src)
    item = attach_chat_file(studio, agent["id"], src)
    calls = []
    monkeypatch.setattr(vision, "analyze_image", lambda *args, **kwargs: calls.append(kwargs) or
                        {"text": "red", "provider": "openai", "fallback_notice": ""})
    request = {"path": item["path"], "conversation_id": conv, "question": "What colour?"}
    approval = c.post("/api/vision", json=request).json()["approval"]
    c.post(f"/api/approvals/{approval['id']}/approve")
    changed = c.post("/api/vision", json={**request, "question": "Read the text", "approval_id": approval["id"]})
    assert changed.status_code == 400 and calls == []
    approved = c.post("/api/vision", json={**request, "approval_id": approval["id"]})
    assert approved.status_code == 200 and approved.json()["text"] == "red" and len(calls) == 1


# ---------------------------------------------------------------- scheduler
def test_scheduler_callback_starts_capped_auto_run(make):
    from tmi.scheduler import Scheduler

    studio, fake, agent, conv, _ = make([_say("Morning brief ready.")])
    sched = Scheduler(studio.settings.data_dir, lambda s: auto_agent.run_scheduled(studio, s), threaded_runs=False)
    s = sched.store.create("Brief", "Give me a morning brief", "daily 08:00", max_cost_usd=0.25)
    assert sched.run_now(s["id"])
    rec = sched.store.get(s["id"])
    assert rec["last_result"].startswith("ok: (run ") and "Morning brief ready." in rec["last_result"]
    run_id = rec["last_result"].split("(run ")[1].split(")")[0]
    run = auto_agent.RUNS[run_id]
    approval = studio.db.get_approval(run["chat_approval"])
    assert approval["amount_usd"] == pytest.approx(0.25) and approval["status"] == "consumed"
    titles = {c["title"]: c["id"] for c in studio.db.conversations(agent["id"])}
    assert run["conv_id"] == titles["Scheduled"]


def test_scheduler_free_only_skips_without_free_ai(make, monkeypatch):
    from tmi import providers as prov
    from tmi.scheduler import Scheduler

    studio, fake, agent, conv, _ = make()
    monkeypatch.setattr(prov, "ollama_status", lambda *a, **k: {"model_installed": False})
    sched = Scheduler(studio.settings.data_dir, lambda s: auto_agent.run_scheduled(studio, s), threaded_runs=False)
    s = sched.store.create("Free", "hi", "every 30 minutes", max_cost_usd=0)
    sched.run_now(s["id"])
    hist = sched.store.get(s["id"])["history"][-1]
    assert hist["status"] == "skipped" and hist["summary"] == "skipped: no free AI"
    assert not fake.chat_bodies


def test_agent_schedule_with_cost_needs_owner_confirm(make):
    studio, fake, agent, conv, chat = make()
    run = auto_agent.start_run(studio, agent, conv, "schedule", chat)
    tool = next(t for t in auto_agent.EXTRA_TOOLS if t.name == "schedule_create")
    res = tool.handler(studio, run, {"prompt": "p", "schedule": "daily 09:00", "max_cost_usd": 1})
    assert res["__pause__"]["kind"] == "confirm"
    free = tool.handler(studio, run, {"prompt": "p", "schedule": "daily 09:00"})
    assert free["ok"] and free["schedule"]["max_cost_usd"] == 0


def test_schedule_endpoints(client):
    c, app, studio, fake = client()
    s = c.post("/api/schedules", json={"name": "n", "prompt": "p", "schedule": "every day at 8am"}).json()
    assert s["schedule"] == "daily 08:00"
    assert c.patch(f"/api/schedules/{s['id']}", json={"enabled": False}).json()["enabled"] is False
    assert len(c.get("/api/schedules").json()["schedules"]) == 1
    assert c.post("/api/schedules", json={"prompt": "p", "schedule": "whenever"}).status_code == 400
    assert c.delete(f"/api/schedules/{s['id']}").json()["ok"]


# ---------------------------------------------------------------- desktop
class _Backend:
    def __init__(self):
        self.calls = []
        self.win = type("W", (), {})()

    def windows(self): return [self.win]
    def info(self, e): return {"name": "Untitled - Notepad", "control_type": "Window", "automation_id": "",
                               "handle": 1, "pid": 1, "process": "notepad.exe", "is_password": False}
    def children(self, e): return []
    def focus(self, e): self.calls.append("focus")


def test_desktop_tool_pauses_for_confirm(make, tmp_path, monkeypatch):
    from tmi.tools import desktop_control as dc
    from tmi.tools.browser_control import HandoffQueue

    studio, fake, agent, conv, chat = make()
    q = HandoffQueue()
    ctl = dc.DesktopController(_Backend(), handoff=q, screenshot_dir=tmp_path, confirm_timeout=5)
    monkeypatch.setattr(dc, "_CTRL", ctl)
    run = auto_agent.start_run(studio, agent, conv, "focus notepad", chat)
    tool = next(t for t in auto_agent.DESKTOP_TOOLS if t.name == "desktop_focus")
    out = {}
    th = threading.Thread(target=lambda: out.update(tool.handler(studio, run, {"window": "notepad"})))
    th.start()
    for _ in range(100):
        if q.pending():
            break
        time.sleep(0.02)
    pending = q.pending()
    assert pending and pending[0]["kind"] == "confirm" and ctl.backend.calls == []  # waiting on the owner
    q.submit(pending[0]["request_id"], "yes")
    th.join(5)
    assert out["ok"] and ctl.backend.calls == ["focus"]


def test_allow_session_is_not_an_agent_tool(make, client, monkeypatch):
    from tmi.tools import desktop_control as dc

    monkeypatch.setattr(auto_agent, "desktop_available", lambda: True)
    studio, fake, agent, conv, chat = make()
    names = {t.name for t in auto_agent.tools_for(agent, None, studio)}
    assert "desktop_click" not in names  # S5: desktop tools need an explicit per-agent grant
    agent = studio.db.update_agent(agent["id"], {"enabled_tools": agent["enabled_tools"] + ",desktop"})
    names = {t.name for t in auto_agent.tools_for(agent, None, studio)}
    assert "desktop_click" in names and "memory_add" in names and "vision_analyze" in names
    assert not any("allow" in n or "approve_path" in n for n in names)
    assert not {"set_allow_session", "approve_path"} & {s["name"] for s in dc.TOOLS}
    c, app, studio2, _ = client()
    assert not any("allow" in n for n in c.get("/api/tools").json()["tools"])
    monkeypatch.setattr(dc, "_CTRL", dc.DesktopController(_Backend(), screenshot_dir=Path(studio2.settings.data_dir)))
    assert c.get("/api/desktop/session").json()["allow"] is False
    assert c.post("/api/desktop/session", json={"allow": "false"}).status_code == 400
    assert c.get("/api/desktop/session").json()["allow"] is False
    assert c.post("/api/desktop/session", json={"allow": True}).json()["allow"] is True


def test_memory_endpoints(client):
    c, app, studio, fake = client()
    m = c.post("/api/memory", json={"text": "I prefer lime accents", "category": "preference"}).json()
    assert c.patch(f"/api/memory/{m['id']}", json={"pinned": True}).json()["pinned"]
    assert c.get("/api/memory?q=lime").json()["memories"][0]["id"] == m["id"]
    assert c.post("/api/memory", json={"text": "my api key is sk-abcdefghijkl"}).status_code == 400
    assert c.post("/api/memory/settings", json={"enabled": False}).json()["enabled"] is False
    assert c.delete(f"/api/memory/{m['id']}").json()["ok"]

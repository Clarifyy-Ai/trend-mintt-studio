"""Bring-your-own-key checks, edit plans, ElevenLabs reads, and optional Supabase. No live keys."""

import json

from tmi.chat_brain import validate_key
from tmi.connections import check_integration, list_integrations, rest_request
from tmi.eleven_api import conversation_url, list_agents
from tmi.media_plan import aspect, export_preset, trim
from tmi.remote_store import RemoteStore
from tmi.tools.desk_actions import plan_for, run_plan


class Resp:
    def __init__(self, status, body):
        self.status = status
        self.body = body if isinstance(body, bytes) else json.dumps(body).encode()


class Settings:
    def __init__(self, **keys):
        self.keys = keys
        self.models = {"openai_chat": "gpt-5-nano", "gemini_chat": "gemini-3.8-flash"}
        self.provider_mode = "mock"
        self.supabase_url = keys.get("url", "")
        self.supabase_mode = keys.get("mode", "off")
        self.data_dir = keys.get("data_dir", ".")

    def key(self, name):
        return self.keys.get(name, "")

    def key_set(self, name):
        return bool(self.key(name))


def test_openai_probe_does_not_echo_the_key():
    seen = {}

    def transport(method, url, headers, body, timeout):
        seen["auth"] = headers.get("Authorization", "")
        return Resp(401, {"error": {"message": "bad key sk-secret-value-should-not-leak"}})

    result = validate_key("openai", "gpt-5-nano", "sk-secret-value-should-not-leak", transport)
    assert result["ok"] is False and "HTTP 401" in result["detail"]
    assert "sk-secret" not in result["detail"]
    assert seen["auth"].endswith("sk-secret-value-should-not-leak")


def test_gemini_probe_accepts_a_fake_200():
    def transport(method, url, headers, body, timeout):
        assert "gemini-3.8-flash:generateContent" in url
        assert headers["x-goog-api-key"] == "gemini-key-123456"
        return Resp(200, {"candidates": []})

    result = validate_key("gemini", "gemini-3.8-flash", "gemini-key-123456", transport)
    assert result["ok"] is True


def test_edit_plans_cover_the_requested_operations(tmp_path):
    src, dst = str(tmp_path / "in.mp4"), str(tmp_path / "out.mp4")
    assert "-ss" in trim(src, dst, 1, 4)
    assert "crop=1080:1920" in " ".join(aspect(src, dst, "9:16"))
    assert "libx264" in export_preset(src, dst, "web")
    argv = plan_for("text", src, dst, text="Hello")
    assert "drawtext" in " ".join(argv)


def test_render_can_be_cancelled():
    class Proc:
        def __init__(self):
            self.returncode = None
            self.stderr = b""
            self.killed = False

        def poll(self):
            return None

        def kill(self):
            self.killed = True
            self.returncode = -9

    result = run_plan(["ffmpeg"], lambda: True, popen=lambda argv: Proc())
    assert result["cancelled"] is True


def test_elevenlabs_signed_url_must_be_wss():
    settings = Settings(ELEVENLABS_API_KEY="eleven-key-123456")

    def transport(method, url, headers, body, timeout):
        assert headers["xi-api-key"] == "eleven-key-123456"
        return Resp(200, {"signed_url": "wss://api.elevenlabs.io/v1/convai/conversation?token=1"})

    result = conversation_url(settings, transport, "agent_1")
    assert result["ok"] and result["signed_url"].startswith("wss://")
    assert list_agents(settings, lambda *a: Resp(200, {"agents": [{"agent_id": "a", "name": "Desk"}]}))["agents"][0]["name"] == "Desk"


def test_supabase_stays_local_until_configured(tmp_path):
    settings = Settings(mode="off")
    assert RemoteStore(settings).push("app_records", {"key": "a"})["stored"] == "local"
    settings = Settings(mode="sync", url="https://example.supabase.co", SUPABASE_KEY="sb-key-123456")
    seen = {}

    def transport(method, url, headers, body, timeout):
        seen["url"] = url
        assert "sb-key" not in (body or b"").decode()
        return Resp(201, {})

    result = RemoteStore(settings, transport).push("app_records", {"key": "note", "value": {"text": "hi"}})
    assert result["stored"] == "local+supabase" and seen["url"].endswith("/app_records")


def test_registry_lists_the_four_services_and_rest():
    settings = Settings()
    ids = {row["id"] for row in list_integrations(settings)}
    assert {"openai", "gemini", "elevenlabs", "supabase", "rest"} <= ids
    blocked = rest_request(settings, lambda *a: Resp(200, "ok"), "GET", "http://evil")
    assert blocked["ok"] is False
    assert check_integration("nope", settings, lambda *a: None)["ok"] is False

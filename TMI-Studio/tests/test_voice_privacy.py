from web_auth import authorize
import json
import os
import time

from fastapi.testclient import TestClient

from tmi.http_client import HttpResponse
from tmi.paths import project_root
from tmi.studio import Studio
from tmi.tools import voice
from tmi.web.server import create_app


class Fake:
    def __init__(self):
        self.urls = []

    def __call__(self, method, url, headers, body, timeout):
        self.urls.append(url)
        return HttpResponse(200, {"content-type": "application/json"},
                            json.dumps({"text": "hello", "language": "en"}).encode())


def _client(tmp_path, live=True, local=False):
    env = {"TMI_PROVIDER_MODE": "live" if live else "mock", "TMI_BUDGET_USD": "10",
           "OPENAI_API_KEY": "sk-fake-secret-key-123456" if live else ""}
    desk = Studio.open(project_root(), data_path=tmp_path, env_file=tmp_path / "missing.env",
                       environ=env, use_process_env=False)
    app = create_app(desk)
    fake = Fake()
    app.state.voice_transport = fake
    if local:
        app.state.voice_options = {"local_runner": lambda p, lang, m: {"text": "local words", "language": "en"}}
    client = TestClient(app)
    authorize(client)
    return client, desk, fake


def _uploads(desk):
    return list(voice.uploads_dir(desk.settings).glob("*"))


def test_recording_deleted_after_local_transcribe(tmp_path):
    c, desk, fake = _client(tmp_path, live=False, local=True)
    r = c.post("/api/voice/transcribe", files={"file": ("s.webm", b"audio", "audio/webm")}).json()
    assert r["text"] == "local words" and not _uploads(desk) and not fake.urls


def test_keep_recordings_setting_and_retention_cleanup(tmp_path):
    c, desk, fake = _client(tmp_path, live=False, local=True)
    assert c.post("/api/voice/privacy", json={"keep_recordings_days": 2}).json()["keep_recordings_days"] == 2
    c.post("/api/voice/transcribe", files={"file": ("s.webm", b"audio", "audio/webm")})
    kept = _uploads(desk)
    assert len(kept) == 1
    old = time.time() - 3 * 86400
    os.utime(kept[0], (old, old))
    create_app(desk)  # startup cleanup
    assert not _uploads(desk)


def test_cloud_consent_required_and_prefer_local(tmp_path):
    c, desk, fake = _client(tmp_path, live=True, local=True)
    r = c.post("/api/voice/transcribe", files={"file": ("s.webm", b"audio", "audio/webm")}).json()
    assert r["provider"] == "local" and not fake.urls
    c.post("/api/voice/privacy", json={"prefer_local": False})
    r = c.post("/api/voice/transcribe", files={"file": ("s.webm", b"audio", "audio/webm")}).json()
    assert r["needs_cloud_consent"] == "openai" and r["status"] == "approval_required" and not fake.urls
    r2 = c.post("/api/voice/transcribe?cloud_consent=openai",
                files={"file": ("s.webm", b"audio2", "audio/webm")}).json()
    assert "needs_cloud_consent" not in r2
    c.post(f"/api/approvals/{r2['approval']['id']}/approve")
    out = c.post(f"/api/voice/transcribe?upload_id={r2['upload_id']}&approval_id={r2['approval']['id']}"
                 "&cloud_consent=openai").json()
    assert out["text"] == "hello" and fake.urls == [voice.OPENAI_STT_URL]
    assert not list(voice.uploads_dir(desk.settings).glob(f"{r2['upload_id']}.*"))


def test_voice_metadata_redacts_text():
    meta = voice.log_safe({"text": "secret words", "provider": "sapi"})
    assert meta["text"] == "[redacted 12 chars]" and meta["provider"] == "sapi"

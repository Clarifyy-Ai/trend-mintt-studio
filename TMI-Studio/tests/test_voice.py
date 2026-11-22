import json
from pathlib import Path

import pytest

from tmi.config import load_settings
from tmi.db import Database
from tmi.errors import ApprovalRequired, ProviderError
from tmi.gate import Gate
from tmi.http_client import HttpResponse
from tmi.tools import voice

KEY = "sk-testsecretkey123456"
ELEVEN = "elevenSecretKey987654"


def _make(tmp_path, **extra):
    environ = {"TMI_PROVIDER_MODE": "live", "OPENAI_API_KEY": KEY, "GEMINI_API_KEY": "AIzaFakeGeminiKey123",
               "ELEVENLABS_API_KEY": ELEVEN, "TMI_BUDGET_USD": "5", **extra}
    settings = load_settings(tmp_path, use_process_env=False, data_path=tmp_path / "data", environ=environ)
    db = Database(tmp_path / "state.db")
    return settings, db, Gate(settings, db)


@pytest.fixture
def env(tmp_path):
    settings, db, gate = _make(tmp_path)
    yield settings, db, gate
    db.close()


@pytest.fixture
def audio(tmp_path):
    path = tmp_path / "data" / "clip.wav"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"RIFFfakeaudio")
    return path


def test_transcribe_refuses_unregistered_audio_before_any_call(env, tmp_path):
    settings, _, gate = env
    outside = tmp_path / "private" / "clip.wav"
    outside.parent.mkdir()
    outside.write_bytes(b"RIFFfakeaudio")
    fake = Fake()
    with pytest.raises(ValueError, match="outside the registered"):
        voice.transcribe(settings, gate, fake, audio_path=str(outside), provider="openai",
                         approval_id=_granted(gate, "openai", operation="transcribe"))
    assert fake.calls == []
    assert voice.validate_audio_path(settings, str(outside), [outside]) == outside.resolve()


def _granted(gate, provider="openai", amount=1.0, operation="tts"):
    row = gate.request_spend(provider=provider, operation=operation, amount_usd=amount)
    gate.grant(row["id"])
    return row["id"]


class Fake:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": headers, "body": body})
        return self.responses.pop(0)


def _json(data, status=200):
    return HttpResponse(status, {}, json.dumps(data).encode())


def test_detect_language_and_instruction():
    assert voice.detect_language("నమస్తే అందరికీ") == "te"
    assert voice.detect_language("hello there") == "en"
    assert "Telugu" in voice.reply_language_instruction("te")
    assert voice.reply_language_instruction("en") == "Reply in English."
    tool = next(t for t in voice.TOOLS if t["name"] == "voice_detect_language")
    assert tool["handler"]({}, {"text": "ఇది"})["language"] == "te"


def test_tools_shape():
    assert {t["name"] for t in voice.TOOLS} == {"voice_transcribe", "voice_speak", "voice_detect_language"}
    for tool in voice.TOOLS:
        assert callable(tool["handler"]) and tool["parameters"]["type"] == "object" and tool["description"]


def test_openai_multipart_shape_and_telugu(env, audio):
    settings, db, gate = env
    fake = Fake(_json({"text": "నమస్తే", "language": "telugu"}))
    result = voice.transcribe(settings, gate, fake, audio_path=str(audio), language="te",
                              approval_id=_granted(gate, "openai", operation="transcribe"))
    call = fake.calls[0]
    assert call["url"] == voice.OPENAI_STT_URL
    assert call["headers"]["Content-Type"].startswith("multipart/form-data; boundary=")
    body = call["body"]
    assert b'name="model"\r\n\r\nwhisper-1' in body
    assert b'name="language"\r\n\r\nte' in body
    assert b'name="file"; filename="clip.wav"' in body and b"RIFFfakeaudio" in body
    assert result == {**result, "text": "నమస్తే", "language": "te", "provider": "openai"}
    assert db.spent_usd() > 0


def test_transcribe_model_configurable(tmp_path, audio):
    settings, db, gate = _make(tmp_path, TMI_OPENAI_STT_MODEL="gpt-4o-transcribe")
    import os
    os.environ["TMI_OPENAI_STT_MODEL"] = "gpt-4o-transcribe"
    try:
        fake = Fake(_json({"text": "hi"}))
        r = voice.transcribe(settings, gate, fake, audio_path=str(audio), approval_id=_granted(gate, operation="transcribe"))
    finally:
        del os.environ["TMI_OPENAI_STT_MODEL"]
        db.close()
    assert b"gpt-4o-transcribe" in fake.calls[0]["body"] and r["language"] == "en"


def test_gemini_inline_audio(env, audio):
    settings, _, gate = env
    reply = {"candidates": [{"content": {"parts": [{"text": json.dumps({"text": "తెలుగు", "language": "te"})}]}}]}
    fake = Fake(_json(reply))
    r = voice.transcribe(settings, gate, fake, audio_path=str(audio), provider="gemini",
                         approval_id=_granted(gate, "gemini", operation="transcribe"))
    body = json.loads(fake.calls[0]["body"])
    assert "generateContent" in fake.calls[0]["url"]
    assert body["contents"][0]["parts"][1]["inlineData"]["mimeType"] == "audio/wav"
    assert r["language"] == "te" and r["provider"] == "gemini"


def test_no_request_without_approval(env, audio):
    settings, _, gate = env
    fake = Fake()
    with pytest.raises(ApprovalRequired):
        voice.transcribe(settings, gate, fake, audio_path=str(audio), provider="openai")
    pending = gate.request_spend(provider="openai", operation="tts", amount_usd=1)["id"]
    with pytest.raises(ApprovalRequired):
        voice.speak(settings, gate, fake, text="hello", provider="openai", approval_id=pending)
    # auto mode without approval skips paid providers entirely
    with pytest.raises(ProviderError):
        voice.speak(settings, gate, fake, text="నమస్తే")
    assert fake.calls == []


def test_transcribe_fallback_order(env, audio):
    settings, _, gate = env
    fake = Fake(_json({"error": "boom"}, status=500))
    seen = []

    def local(path, language, model):
        seen.append(model)
        return {"text": "local text", "language": "te"}

    r = voice.transcribe(settings, gate, fake, audio_path=str(audio), approval_id=_granted(gate, operation="transcribe"),
                         local_runner=local)
    assert [c["url"] for c in fake.calls] == [voice.OPENAI_STT_URL]  # gemini refused: approval consumed
    assert r["provider"] == "local" and r["language"] == "te" and seen


def test_speak_eleven_telugu(env):
    settings, _, gate = env
    fake = Fake(HttpResponse(200, {}, b"ID3mp3bytes"))
    r = voice.speak(settings, gate, fake, text="నమస్తే", approval_id=_granted(gate, "elevenlabs"))
    body = json.loads(fake.calls[0]["body"])
    assert body["language_code"] == "te" and body["model_id"] == voice.ELEVEN_MODEL_DEFAULT
    assert fake.calls[0]["headers"]["xi-api-key"] == ELEVEN
    path = Path(r["path"])
    assert path.read_bytes() == b"ID3mp3bytes" and "voice" in path.parts and path.suffix == ".mp3"


def test_speak_openai_tts(tmp_path):
    settings, db, gate = _make(tmp_path, ELEVENLABS_API_KEY="")
    fake = Fake(HttpResponse(200, {}, b"mp3"))
    r = voice.speak(settings, gate, fake, text="hello", voice="nova", approval_id=_granted(gate))
    db.close()
    assert fake.calls[0]["url"] == voice.OPENAI_TTS_URL
    assert json.loads(fake.calls[0]["body"])["voice"] == "nova" and r["provider"] == "openai"


def test_speak_sapi_mocked(env):
    settings, db, gate = env
    calls = []

    def runner(text, dest, v):
        calls.append(text)
        dest.write_bytes(b"RIFF")

    r = voice.speak(settings, gate, Fake(), text="hello world", sapi_runner=runner, sapi_check=lambda: True)
    assert r["provider"] == "sapi" and Path(r["path"]).suffix == ".wav" and calls == ["hello world"]
    with pytest.raises(ProviderError, match="only English"):
        voice.speak(settings, gate, Fake(), text="నమస్తే", sapi_runner=runner, sapi_check=lambda: True)


def test_secrets_redacted_in_errors(env, audio):
    settings, _, gate = env
    fake = Fake(HttpResponse(401, {}, f"bad key {KEY} xi-api-key: {ELEVEN}".encode()))
    with pytest.raises(ProviderError) as info:
        voice.transcribe(settings, gate, fake, audio_path=str(audio), approval_id=_granted(gate, operation="transcribe"))
    assert KEY not in str(info.value) and ELEVEN not in str(info.value)
    fake = Fake(HttpResponse(500, {}, f"oops {ELEVEN}".encode()))
    with pytest.raises(ProviderError) as info:
        voice.speak(settings, gate, fake, text="hello", provider="elevenlabs",
                    approval_id=_granted(gate, "elevenlabs"))
    assert ELEVEN not in str(info.value)

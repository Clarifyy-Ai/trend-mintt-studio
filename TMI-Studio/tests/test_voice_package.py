import base64

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.voice import MockVoiceProvider, VoiceService, create_router


class Paid(MockVoiceProvider):
    name, paid = "paid", True


def test_memo_and_call():
    v = VoiceService()
    memo = v.record_memo(b"abc", "Note")
    assert memo["transcript"].startswith("[mock transcript") and memo["provider"] == "mock"
    call = v.start_call()
    assert v.call_turn(call["id"], b"hello")["assistant"].startswith("I heard")
    v.end_call(call["id"])
    with pytest.raises(RuntimeError):
        v.call_turn(call["id"], b"x")


def test_paid_provider_blocked_by_default():
    with pytest.raises(PermissionError):
        VoiceService(Paid())
    assert VoiceService(Paid(), allow_paid=True).provider.name == "paid"


def test_router():
    app = FastAPI()
    app.include_router(create_router())
    c = TestClient(app)
    b64 = base64.b64encode(b"audio").decode()
    assert c.post("/api/voice/memos", json={"audio_b64": b64}).status_code == 200
    assert c.post("/api/voice/memos", json={"audio_b64": "!!"}).status_code == 422
    out = c.post("/api/voice/tts", json={"text": "hi"}).json()["audio_b64"]
    assert base64.b64decode(out).startswith(b"MOCKWAV")

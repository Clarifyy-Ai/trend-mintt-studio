"""Voice: memos (record -> transcribe), text-to-speech and live call sessions.

Providers are mock by default (no audio leaves the machine, no paid API is called). A real STT/TTS
provider implements VoiceProvider and reads its key from tmi.vault by name. Episode voice-over
drafting stays in tmi.live_voice; this package covers the assistant's conversational voice.
"""

from __future__ import annotations

import hashlib
import time
import uuid
from typing import Protocol

from pydantic import BaseModel


class AudioIn(BaseModel):
    audio_b64: str = ""
    title: str = ""


class SpeakIn(BaseModel):
    text: str = ""
    voice: str = "default"


class VoiceProvider(Protocol):
    name: str
    paid: bool

    def transcribe(self, audio: bytes, language: str = "en") -> str: ...
    def synthesize(self, text: str, voice: str = "default") -> bytes: ...


class MockVoiceProvider:
    name, paid = "mock", False

    def transcribe(self, audio: bytes, language: str = "en") -> str:
        if not audio:
            return ""
        return f"[mock transcript {hashlib.sha256(audio).hexdigest()[:8]}, {len(audio)} bytes]"

    def synthesize(self, text: str, voice: str = "default") -> bytes:
        return b"MOCKWAV" + text.encode("utf-8")[:2000]


class VoiceService:
    def __init__(self, provider: VoiceProvider | None = None, *, allow_paid: bool = False) -> None:
        provider = provider or MockVoiceProvider()
        if getattr(provider, "paid", False) and not allow_paid:
            raise PermissionError("paid voice provider requires allow_paid=True")
        self.provider = provider
        self.memos: dict[str, dict] = {}
        self.calls: dict[str, dict] = {}

    def record_memo(self, audio: bytes, title: str = "", language: str = "en") -> dict:
        mid = "vm_" + uuid.uuid4().hex[:10]
        memo = {"id": mid, "title": title or "Voice memo", "size": len(audio), "created_at": time.time(),
                "transcript": self.provider.transcribe(audio, language), "provider": self.provider.name}
        self.memos[mid] = memo
        return memo

    def delete_memo(self, mid: str) -> None:
        self.memos.pop(mid)

    def speak(self, text: str, voice: str = "default") -> bytes:
        return self.provider.synthesize(text, voice)

    def start_call(self, purpose: str = "") -> dict:
        cid = "vc_" + uuid.uuid4().hex[:10]
        self.calls[cid] = {"id": cid, "purpose": purpose, "status": "live", "turns": []}
        return self.calls[cid]

    def call_turn(self, cid: str, audio: bytes, reply_fn=None) -> dict:
        call = self.calls[cid]
        if call["status"] != "live":
            raise RuntimeError("call ended")
        heard = self.provider.transcribe(audio)
        reply = (reply_fn or (lambda t: f"I heard: {t}"))(heard)
        turn = {"user": heard, "assistant": reply, "audio_bytes": len(self.speak(reply))}
        call["turns"].append(turn)
        return turn

    def end_call(self, cid: str) -> dict:
        self.calls[cid]["status"] = "ended"
        return self.calls[cid]


def create_router(service: VoiceService | None = None, prefix: str = "/api/voice"):
    import base64

    from fastapi import APIRouter, HTTPException

    service = service or VoiceService()
    r = APIRouter(prefix=prefix, tags=["voice"])

    def _audio(body: AudioIn) -> bytes:
        try:
            return base64.b64decode(body.audio_b64, validate=True)
        except Exception:
            raise HTTPException(422, "audio_b64 must be base64")

    @r.post("/memos")
    def memo(body: AudioIn):
        return service.record_memo(_audio(body), body.title)

    @r.get("/memos")
    def memos():
        return {"memos": list(service.memos.values())}

    @r.delete("/memos/{mid}")
    def delete_memo(mid: str):
        if mid not in service.memos:
            raise HTTPException(404, "memo not found")
        service.delete_memo(mid)
        return {"deleted": True}

    @r.post("/tts")
    def tts(body: SpeakIn):
        return {"audio_b64": base64.b64encode(service.speak(body.text, body.voice)).decode(),
                "provider": service.provider.name}

    @r.post("/calls")
    def call(body: dict | None = None):
        return service.start_call((body or {}).get("purpose", ""))

    @r.post("/calls/{cid}/turn")
    def turn(cid: str, body: AudioIn):
        if cid not in service.calls:
            raise HTTPException(404, "call not found")
        try:
            return service.call_turn(cid, _audio(body))
        except RuntimeError as ex:
            raise HTTPException(409, str(ex))

    @r.post("/calls/{cid}/end")
    def end(cid: str):
        if cid not in service.calls:
            raise HTTPException(404, "call not found")
        return service.end_call(cid)

    return r

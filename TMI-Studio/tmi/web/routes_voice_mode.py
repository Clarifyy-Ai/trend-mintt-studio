"""Hands-free voice mode endpoints (free + local only).

/api/voice/mode/status     local STT install/model status, free TTS availability
/api/voice/mode/prepare    download + cache the faster-whisper model (progress via status)
/api/voice/mode/interpret  spoken approval/stop command -> action (strict: amount phrase, no secrets)
/api/voice/mode/card       text to read an approval card aloud
/api/voice/mode/speak      free Windows SAPI speech for English; never calls a paid provider
Transcription itself uses the existing /api/voice/transcribe (local-first when installed).
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Body, HTTPException


def build_router(app, studio) -> APIRouter:
    from tmi.tools import voice, voice_mode
    from tmi.tools.image_gen import setting_value

    voice_mode.set_root(studio.settings.data_dir)
    router = APIRouter()

    def _model_name() -> str:
        return setting_value(studio.settings, "local_whisper", "TMI_LOCAL_WHISPER_MODEL",
                             voice.LOCAL_WHISPER_MODEL_DEFAULT)

    @router.get("/api/voice/mode/status")
    def mode_status():
        opts = app.state.voice_options or {}
        st = voice_mode.status(_model_name())
        if opts.get("local_runner"):
            st.update(installed=True, ready=True, progress=1.0)
        sapi = opts["sapi_check"]() if opts.get("sapi_check") else voice.sapi_available()
        return {"stt": st, "sapi": bool(sapi), "prefer_local": voice.privacy_settings(studio.settings)["prefer_local"],
                "eleven_available": studio.settings.provider_mode == "live" and studio.settings.key_set("ELEVENLABS_API_KEY")}

    @router.post("/api/voice/mode/prepare")
    def mode_prepare():
        st = voice_mode.status(_model_name())
        if not st["installed"]:
            raise HTTPException(400, "faster-whisper is not installed (pip install faster-whisper)")
        return voice_mode.prepare(_model_name(), downloader=(app.state.voice_options or {}).get("downloader"))

    @router.post("/api/voice/mode/interpret")
    def mode_interpret(body: dict = Body(...)):
        pending = body.get("pending") if isinstance(body.get("pending"), dict) else None
        return voice_mode.interpret(str(body.get("text") or ""), pending, bool(body.get("card_read")))

    @router.post("/api/voice/mode/card")
    def mode_card(body: dict = Body(...)):
        pending = body.get("pending") if isinstance(body.get("pending"), dict) else {}
        return {"say": voice_mode.card_speech(pending)}

    @router.post("/api/voice/mode/speak")
    def mode_speak(body: dict = Body(...)):
        text = voice_mode.speech_text(str(body.get("text") or ""))
        if not text:
            raise HTTPException(400, "Nothing to speak")
        lang = voice.normalize_language(body.get("language")) or voice.detect_language(text)
        if lang != "en":
            return {"status": "unsupported", "language": lang,
                    "say": "I wrote the answer on screen. Telugu speech needs ElevenLabs, which is a paid voice."}
        opts = app.state.voice_options or {}
        try:
            res = voice.speak(studio.settings, studio.gate, None, text=text, language="en", provider="sapi",
                              **{k: v for k, v in opts.items() if k in ("sapi_runner", "sapi_check")})
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(400, f"Free Windows voice failed: {str(exc)[:200]}")
        root = studio.settings.data_dir.resolve()
        p = Path(res["path"]).resolve()
        if not p.is_relative_to(root):
            raise HTTPException(500, "Audio was saved outside the media folder")
        return {"status": "ok", "url": "/media/" + p.relative_to(root).as_posix(), "provider": "sapi"}

    return router

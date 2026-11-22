"""Budget levels (spec 18.3) and voice privacy (spec 15.4) endpoints.

``build_router`` is included before the server's own routes, so its
/api/voice/transcribe takes precedence and adds: local-first STT, cloud-upload
consent, and deletion of recordings after transcription. Transcripts are returned
to the caller only; nothing here writes to memory.
"""

from __future__ import annotations

import hashlib
import secrets
from pathlib import Path

from fastapi import APIRouter, Body, File, HTTPException, UploadFile

from tmi import budgets


def build_router(app, studio) -> APIRouter:
    from tmi.tools import voice
    from tmi.web.server import _clean

    router = APIRouter()

    def _startup_cleanup():
        try:
            voice.cleanup_recordings(studio.settings)
        except Exception:  # noqa: BLE001
            pass

    _startup_cleanup()
    app.router.on_startup.append(_startup_cleanup)

    # ---- budgets ----------------------------------------------------------
    @router.get("/api/budgets")
    def budgets_get():
        return _clean(studio, budgets.summary(studio.settings, studio.db))

    @router.post("/api/budgets")
    def budgets_set(body: dict = Body(...)):
        try:
            budgets.save(studio.settings, body)
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        return _clean(studio, budgets.summary(studio.settings, studio.db))

    # ---- voice privacy ----------------------------------------------------
    @router.get("/api/voice/privacy")
    def privacy_get():
        return dict(voice.privacy_settings(studio.settings), local_available=_local_available())

    @router.post("/api/voice/privacy")
    def privacy_set(body: dict = Body(...)):
        try:
            data = voice.save_privacy_settings(studio.settings, body)
        except (TypeError, ValueError) as exc:
            raise HTTPException(400, str(exc))
        voice.cleanup_recordings(studio.settings) if data["keep_recordings_days"] > 0 else None
        return dict(data, local_available=_local_available())

    def _local_available() -> bool:
        return bool((app.state.voice_options or {}).get("local_runner")) or voice.faster_whisper_available()

    def _cloud_provider() -> str | None:
        s = studio.settings
        if s.provider_mode != "live":
            return None
        if voice.privacy_settings(s)["prefer_local"] and _local_available():
            return None
        for name, key in (("openai", "OPENAI_API_KEY"), ("gemini", "GEMINI_API_KEY")):
            if s.key_set(key):
                return name
        return None

    def _tag(*parts: str) -> str:
        return "[input:" + hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest() + "]"

    def _view(row: dict) -> dict:
        out = dict(row)
        out["amount_inr"] = round(float(row.get("amount_usd") or 0) * studio.settings.inr_per_usd, 2)
        return out

    @router.post("/api/voice/transcribe")
    async def voice_transcribe(file: UploadFile | None = File(default=None), upload_id: str = "",
                               approval_id: str = "", language: str = "", cloud_consent: str = ""):
        updir = voice.uploads_dir(studio.settings)
        updir.mkdir(parents=True, exist_ok=True)
        if file is not None:
            suffix = Path(file.filename or "speech.webm").suffix.lower()
            if suffix not in voice.AUDIO_MIME:
                raise HTTPException(400, "Unsupported audio type")
            upload_id = secrets.token_hex(8)
            dest = updir / f"{upload_id}{suffix}"
            try:
                with dest.open("wb") as handle:
                    copied = 0
                    while chunk := await file.read(1024 * 1024):
                        copied += len(chunk)
                        if copied > voice.MAX_AUDIO_BYTES:
                            raise HTTPException(413, "Audio exceeds the 100 MB limit")
                        handle.write(chunk)
            except Exception:
                dest.unlink(missing_ok=True)
                raise
        if not upload_id.isalnum():
            raise HTTPException(400, "Upload audio first")
        found = list(updir.glob(f"{upload_id}.*"))
        if not found:
            raise HTTPException(404, "Unknown upload")
        provider = _cloud_provider()
        with found[0].open("rb") as handle:
            audio_hash = hashlib.file_digest(handle, "sha256").hexdigest()
        tag = _tag("transcribe", provider or "local", audio_hash, language)
        consented = bool(provider) and cloud_consent.strip().lower() == provider
        if provider and not approval_id:
            est = voice.estimate_cost(studio.settings, "transcribe", provider)
            row = studio.gate.request_spend(
                provider=provider, operation="transcribe", amount_usd=est,
                note=f"Upload a voice recording to {provider} for transcription {tag}")
            out = {"status": "approval_required", "approval": _view(row), "upload_id": upload_id}
            if not consented:
                out["needs_cloud_consent"] = provider
            return _clean(studio, out)
        if approval_id:
            if not provider:
                raise HTTPException(400, "No paid transcription provider is configured")
            row = studio.db.get_approval(approval_id)
            if (not row or row["status"] != "granted" or row["kind"] != "spend" or row["provider"] != provider
                    or row["operation"] != "transcribe" or not str(row.get("note") or "").endswith(tag)):
                raise HTTPException(400, "Approval does not match this request; request a new approval")
            # Consent: the explicit flag naming the provider, or a granted approval whose
            # text names the upload destination (the owner saw the provider name).
            if not consented and f"to {provider} for transcription" not in str(row.get("note") or ""):
                return {"needs_cloud_consent": provider, "upload_id": upload_id}
        try:
            res = voice.transcribe(studio.settings, studio.gate, app.state.voice_transport,
                                   audio_path=str(found[0]), language=language or None,
                                   provider=provider if (provider and approval_id) else "local",
                                   approval_id=approval_id,
                                   **{k: v for k, v in (app.state.voice_options or {}).items()
                                      if k == "local_runner"})
        except Exception as exc:  # noqa: BLE001
            msg = str(exc)
            if "faster-whisper" in msg or "not installed" in msg:
                msg = "No free speech-to-text installed (pip install faster-whisper) and no paid key set."
            voice.after_transcription(studio.settings, found[0])
            raise HTTPException(400, _clean(studio, msg))
        voice.after_transcription(studio.settings, found[0])
        return _clean(studio, {"status": "ok", "text": res.get("text", ""), "language": res.get("language"),
                               "provider": res.get("provider")})

    return router

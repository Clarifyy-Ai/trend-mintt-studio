"""Voice tools: speech-to-text, text-to-speech and language detection (Telugu + English).

Paid calls (OpenAI, Gemini, ElevenLabs) run inside Gate.run_paid, so nothing is
sent without live mode, a granted spend approval and budget headroom. Free local
fallbacks (faster-whisper for STT, Windows SAPI for English TTS) are detected,
never installed, and run through Gate.run_free.

Fallback order:
  transcribe: openai -> gemini -> local (faster-whisper)
  speak:      elevenlabs -> openai -> sapi (English only)
A paid provider is tried only when live mode is on, its key is set and an
approval_id was supplied. If a provider fails, the next one is tried; because
the gate consumes an approval after a failed call, later paid providers will be
refused and the free fallback is used.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from tmi.errors import ProviderError
from tmi.http_client import decode_json, urllib_transport
from tmi.redact import redact
from tmi.tools.image_gen import (ctx_parts, encode_multipart, estimate, fail_on_http_error, media_dir,
                                 new_stem, setting_value, write_metadata)

OPENAI_STT_URL = "https://api.openai.com/v1/audio/transcriptions"
OPENAI_TTS_URL = "https://api.openai.com/v1/audio/speech"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
ELEVEN_TTS_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice}"

OPENAI_STT_MODEL_DEFAULT = "whisper-1"  # or gpt-4o-transcribe
OPENAI_TTS_MODEL_DEFAULT = "gpt-4o-mini-tts"
OPENAI_TTS_VOICE_DEFAULT = "alloy"
GEMINI_STT_MODEL_DEFAULT = "gemini-2.5-flash"
ELEVEN_MODEL_DEFAULT = "eleven_v4"
ELEVEN_VOICE_DEFAULT = "RoLT1qx7XJRXxWSIG5hS"  # same default voice as tmi.live_voice
LOCAL_WHISPER_MODEL_DEFAULT = "small"

# Local safety caps (not invoices). Override via settings.estimates or TMI_ESTIMATE_<NAME>_USD.
ESTIMATE_DEFAULTS = {"openai_stt": 0.05, "gemini_stt": 0.05, "eleven_voice_tts": 0.30, "openai_tts": 0.05}

TELUGU_RE = re.compile(r"[ఀ-౿]")
LANGUAGE_NAMES = {"te": "Telugu", "en": "English", "hi": "Hindi", "ta": "Tamil", "kn": "Kannada"}
_NAME_TO_CODE = {v.lower(): k for k, v in LANGUAGE_NAMES.items()}
AUDIO_MIME = {".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".ogg": "audio/ogg",
              ".webm": "audio/webm", ".flac": "audio/flac", ".mp4": "audio/mp4"}
MAX_AUDIO_BYTES = 100 * 1024 * 1024


# ---- privacy (spec 15.4) ------------------------------------------------------------
PRIVACY_DEFAULTS = {"keep_recordings_days": 0, "prefer_local": True}


def privacy_path(settings) -> Path:
    return Path(settings.data_dir) / "voice_privacy.json"


def privacy_settings(settings) -> dict:
    data = dict(PRIVACY_DEFAULTS)
    try:
        raw = json.loads(privacy_path(settings).read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            data.update({k: raw[k] for k in PRIVACY_DEFAULTS if k in raw})
    except (OSError, ValueError):
        pass
    return data


def save_privacy_settings(settings, update: dict) -> dict:
    data = privacy_settings(settings)
    if "keep_recordings_days" in update:
        days = int(update["keep_recordings_days"])
        if days < 0 or days > 3650:
            raise ValueError("keep_recordings_days must be between 0 and 3650")
        data["keep_recordings_days"] = days
    if "prefer_local" in update:
        if not isinstance(update["prefer_local"], bool):
            raise ValueError("prefer_local must be true or false")
        data["prefer_local"] = update["prefer_local"]
    p = privacy_path(settings)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


def uploads_dir(settings) -> Path:
    return Path(settings.data_dir) / "media" / "voice" / "uploads"


def cleanup_recordings(settings, now: float | None = None) -> int:
    """Delete uploaded recordings older than the retention window (0 days = all). Returns count."""
    import time
    days = int(privacy_settings(settings)["keep_recordings_days"])
    cutoff = (now if now is not None else time.time()) - days * 86400
    removed = 0
    d = uploads_dir(settings)
    if not d.is_dir():
        return 0
    for f in d.iterdir():
        try:
            if f.is_file() and f.stat().st_mtime <= cutoff:
                f.unlink()
                removed += 1
        except OSError:
            pass
    return removed


def after_transcription(settings, path) -> bool:
    """Delete the recording unless the owner chose to keep recordings. True if deleted."""
    if int(privacy_settings(settings)["keep_recordings_days"]) > 0:
        return False
    try:
        Path(path).unlink(missing_ok=True)
        return True
    except OSError:
        return False


def log_safe(meta: dict) -> dict:
    """Voice logs/metadata never store spoken or transcribed text."""
    out = dict(meta)
    for key in ("text", "transcript"):
        if key in out and out[key]:
            out[key] = f"[redacted {len(str(out[key]))} chars]"
    return out


# ---- language ---------------------------------------------------------------------
def detect_language(text: str) -> str:
    """Free heuristic: any Telugu-block character -> 'te', otherwise 'en'."""
    return "te" if TELUGU_RE.search(text or "") else "en"


def reply_language_instruction(lang: str) -> str:
    lang = normalize_language(lang) or "en"
    if lang == "te":
        return "Reply in Telugu script (తెలుగు). Keep technical terms in English if needed."
    if lang == "en":
        return "Reply in English."
    return f"Reply in {LANGUAGE_NAMES.get(lang, lang)}."


def normalize_language(lang: str | None) -> str | None:
    if not lang or str(lang).lower() == "auto":
        return None
    value = str(lang).strip().lower()
    return _NAME_TO_CODE.get(value, value.split("-")[0][:3])


# ---- availability -------------------------------------------------------------------
def faster_whisper_available() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def sapi_available() -> bool:
    return sys.platform == "win32" and bool(shutil.which("powershell") or shutil.which("pwsh"))


def _paid_ready(settings, key_name: str, approval_id: str) -> bool:
    return settings.provider_mode == "live" and bool(settings.key(key_name)) and bool(approval_id)


def _voice_dir(settings) -> Path:
    return media_dir(settings, "voice")


def validate_audio_path(settings, audio_path: str, allowed_paths=None) -> Path:
    """Only transcribe registered local audio, never a model-chosen arbitrary file."""
    path = Path(audio_path).resolve()
    data_root = Path(settings.data_dir).resolve()
    allowed = {Path(item).resolve() for item in (allowed_paths or [])}
    if path.suffix.lower() not in AUDIO_MIME:
        raise ValueError("Unsupported audio type")
    if not (path.is_relative_to(data_root) or path in allowed):
        raise ValueError("Audio is outside the registered data or attachment paths")
    if not path.is_file():
        raise ValueError(f"audio file not found: {path.name}")
    if path.stat().st_size > MAX_AUDIO_BYTES:
        raise ValueError("Audio exceeds the 100 MB transcription limit")
    return path


# ---- transcribe ---------------------------------------------------------------------
def _openai_transcribe(settings, gate, transport, path: Path, language, approval_id, episode_id):
    model = setting_value(settings, "openai_stt", "TMI_OPENAI_STT_MODEL", OPENAI_STT_MODEL_DEFAULT)
    fields = [("model", model), ("response_format", "json" if "gpt-4o" in model else "verbose_json")]
    if language:
        fields.append(("language", language))
    payload, ctype = encode_multipart(fields, [("file", path.name, path.read_bytes(),
                                                AUDIO_MIME.get(path.suffix.lower(), "application/octet-stream"))])
    cost = round(estimate(settings, "openai_stt", ESTIMATE_DEFAULTS["openai_stt"]), 6)

    def call():
        headers = {"Authorization": "Bearer " + settings.key("OPENAI_API_KEY"), "Content-Type": ctype}
        response = transport("POST", OPENAI_STT_URL, headers, payload, 300)
        fail_on_http_error(settings, response, "OpenAI transcription")
        data = decode_json(response)
        text = (data.get("text") or "").strip()
        detected = normalize_language(data.get("language")) or language or detect_language(text)
        return {"text": text, "language": detected, "provider": "openai", "model": model,
                "estimated_usd": cost, "actual_usd": None}

    return gate.run_paid(provider="openai", operation="transcribe", estimate_usd=cost,
                         approval_id=approval_id, episode_id=episode_id, call=call)


def _gemini_transcribe(settings, gate, transport, path: Path, language, approval_id, episode_id):
    model = setting_value(settings, "gemini_stt", "TMI_GEMINI_STT_MODEL", GEMINI_STT_MODEL_DEFAULT)
    hint = f" The audio is in {LANGUAGE_NAMES.get(language, language)}." if language else ""
    prompt = ("Transcribe this audio verbatim in its original script." + hint +
              ' Respond only with JSON: {"text": "...", "language": "<ISO 639-1 code>"}')
    body = {"contents": [{"role": "user", "parts": [
        {"text": prompt},
        {"inlineData": {"mimeType": AUDIO_MIME.get(path.suffix.lower(), "audio/wav"),
                        "data": base64.b64encode(path.read_bytes()).decode()}}]}],
            "generationConfig": {"responseMimeType": "application/json"}}
    cost = round(estimate(settings, "gemini_stt", ESTIMATE_DEFAULTS["gemini_stt"]), 6)
    url = GEMINI_URL.format(model=model)

    def call():
        headers = {"x-goog-api-key": settings.key("GEMINI_API_KEY"), "Content-Type": "application/json"}
        response = transport("POST", url, headers, json.dumps(body).encode(), 300)
        fail_on_http_error(settings, response, "Gemini transcription")
        data = decode_json(response)
        raw = "".join(part.get("text", "") for cand in data.get("candidates") or []
                      for part in (cand.get("content") or {}).get("parts") or [])
        try:
            parsed = json.loads(raw)
            text, lang = str(parsed.get("text", "")).strip(), parsed.get("language")
        except (ValueError, AttributeError):
            text, lang = raw.strip(), None
        if not text:
            raise ProviderError("Gemini returned no transcript. No text was invented.")
        detected = normalize_language(lang) or language or detect_language(text)
        return {"text": text, "language": detected, "provider": "gemini", "model": model,
                "estimated_usd": cost, "actual_usd": None}

    return gate.run_paid(provider="gemini", operation="transcribe", estimate_usd=cost,
                         approval_id=approval_id, episode_id=episode_id, call=call)


def _local_whisper(path: Path, language, model_name: str) -> dict:  # pragma: no cover - needs package
    from tmi.tools import voice_mode

    # Cached CPU int8 model under <data>/models/whisper; auto language limited to en/te.
    try:
        return voice_mode.transcribe_local(path, language, model_name)
    except ValueError as exc:  # e.g. av.InvalidDataError: unreadable audio is a provider failure, not bad input
        raise ProviderError(f"local transcription failed: {str(exc)[:200]}") from exc


def transcribe(settings, gate, transport=None, *, audio_path: str, language: str | None = None,
               provider: str = "auto", approval_id: str = "", episode_id: str = "",
               local_runner=None, allowed_paths=None) -> dict:
    """Return {"text", "language", "provider", ...}. language: ISO code hint (e.g. "te") or None/"auto"."""
    transport = transport or urllib_transport
    path = validate_audio_path(settings, audio_path, allowed_paths)
    language = normalize_language(language)
    provider = (provider or "auto").lower()
    order = ["openai", "gemini", "local"] if provider == "auto" else [provider]
    errors = []
    for name in order:
        try:
            if name == "openai":
                if provider == "auto" and not _paid_ready(settings, "OPENAI_API_KEY", approval_id):
                    continue
                return _openai_transcribe(settings, gate, transport, path, language, approval_id, episode_id)
            if name == "gemini":
                if provider == "auto" and not _paid_ready(settings, "GEMINI_API_KEY", approval_id):
                    continue
                return _gemini_transcribe(settings, gate, transport, path, language, approval_id, episode_id)
            if name == "local":
                runner = local_runner
                if runner is None:
                    if not faster_whisper_available():
                        errors.append("local: faster-whisper is not installed")
                        continue
                    runner = _local_whisper
                model_name = setting_value(settings, "local_whisper", "TMI_LOCAL_WHISPER_MODEL",
                                           LOCAL_WHISPER_MODEL_DEFAULT)
                result = gate.run_free(provider="faster_whisper", operation="transcribe", episode_id=episode_id,
                                       call=lambda: runner(path, language, model_name))
                return {"text": result["text"], "language": normalize_language(result.get("language")) or "en",
                        "provider": "local", "model": model_name, "estimated_usd": 0.0}
            raise ValueError("provider must be auto, openai, gemini or local")
        except ValueError:
            raise
        except Exception as exc:
            if provider != "auto":
                raise
            errors.append(f"{name}: {redact(str(exc), settings.secret_values())}")
    raise ProviderError("No transcription provider succeeded. " + "; ".join(errors or ["no provider available"]))


# ---- speak ---------------------------------------------------------------------------
def _write_audio(settings, blob: bytes, ext: str, meta: dict) -> dict:
    if not blob:
        raise ProviderError(f"{meta['provider']} returned no audio. No file was invented.")
    path = _voice_dir(settings) / f"{new_stem(meta['provider'])}.{ext}"
    path.write_bytes(blob)
    meta = dict(meta, path=str(path), bytes=len(blob))
    write_metadata(path, log_safe(meta))
    return meta


def _eleven_speak(settings, gate, transport, text, lang, voice, approval_id, episode_id):
    model = setting_value(settings, "eleven_voice_tts", "TMI_ELEVEN_VOICE_MODEL", ELEVEN_MODEL_DEFAULT)
    voice = voice or settings.key("ELEVENLABS_VOICE_ID") or ELEVEN_VOICE_DEFAULT
    body = {"text": text, "model_id": model}
    if lang:
        body["language_code"] = lang
    cost = round(estimate(settings, "eleven_voice_tts", ESTIMATE_DEFAULTS["eleven_voice_tts"])
                 * max(1, -(-len(text) // 1000)), 6)
    url = ELEVEN_TTS_URL.format(voice=voice) + "?output_format=mp3_44100_128"

    def call():
        headers = {"xi-api-key": settings.key("ELEVENLABS_API_KEY"), "Content-Type": "application/json",
                   "Accept": "audio/mpeg"}
        response = transport("POST", url, headers, json.dumps(body).encode(), 180)
        fail_on_http_error(settings, response, "ElevenLabs TTS")
        meta = {"provider": "elevenlabs", "model": model, "voice": voice, "language": lang or "auto",
                "estimated_usd": cost, "text": text}
        return dict(_write_audio(settings, response.body, "mp3", meta), actual_usd=None)

    return gate.run_paid(provider="elevenlabs", operation="tts", estimate_usd=cost,
                         approval_id=approval_id, episode_id=episode_id, call=call)


def _openai_speak(settings, gate, transport, text, lang, voice, approval_id, episode_id):
    model = setting_value(settings, "openai_tts", "TMI_OPENAI_TTS_MODEL", OPENAI_TTS_MODEL_DEFAULT)
    voice = voice or setting_value(settings, "openai_tts_voice", "TMI_OPENAI_TTS_VOICE", OPENAI_TTS_VOICE_DEFAULT)
    body = {"model": model, "voice": voice, "input": text, "response_format": "mp3"}
    if lang and "gpt-4o" in model:
        body["instructions"] = f"Speak in {LANGUAGE_NAMES.get(lang, lang)}."
    cost = round(estimate(settings, "openai_tts", ESTIMATE_DEFAULTS["openai_tts"]), 6)

    def call():
        headers = {"Authorization": "Bearer " + settings.key("OPENAI_API_KEY"), "Content-Type": "application/json"}
        response = transport("POST", OPENAI_TTS_URL, headers, json.dumps(body).encode(), 180)
        fail_on_http_error(settings, response, "OpenAI TTS")
        meta = {"provider": "openai", "model": model, "voice": voice, "language": lang or "auto",
                "estimated_usd": cost, "text": text}
        return dict(_write_audio(settings, response.body, "mp3", meta), actual_usd=None)

    return gate.run_paid(provider="openai", operation="tts", estimate_usd=cost,
                         approval_id=approval_id, episode_id=episode_id, call=call)


_SAPI_SCRIPT = (
    "Add-Type -AssemblyName System.Speech; "
    "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
    "{voice}"
    "$s.SetOutputToWaveFile($env:TMI_SAPI_OUT); "
    "$s.Speak([Console]::In.ReadToEnd()); $s.Dispose()"
)


def _sapi_run(text: str, dest: Path, voice: str | None) -> None:
    shell = shutil.which("powershell") or shutil.which("pwsh")
    select = ""
    if voice and re.fullmatch(r"[A-Za-z0-9 ._-]+", voice):
        select = f"$s.SelectVoice('{voice}'); "
    import os
    env = dict(os.environ, TMI_SAPI_OUT=str(dest))
    proc = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", _SAPI_SCRIPT.format(voice=select)],
                          input=text, text=True, capture_output=True, timeout=300, env=env)
    if proc.returncode != 0 or not dest.is_file():
        raise ProviderError(f"Windows SAPI failed: {(proc.stderr or '').strip()[:300]}")


def speak(settings, gate, transport=None, *, text: str, language: str = "auto", voice: str | None = None,
          provider: str = "auto", approval_id: str = "", episode_id: str = "", sapi_runner=None,
          sapi_check=None) -> dict:
    """Synthesize speech; returns {"path", "provider", "language", ...}. Files go under data/media/voice/<date>/."""
    transport = transport or urllib_transport
    if not text or not text.strip():
        raise ValueError("text is empty")
    lang = normalize_language(language) or detect_language(text)
    provider = (provider or "auto").lower()
    order = ["elevenlabs", "openai", "sapi"] if provider == "auto" else [provider]
    errors = []
    for name in order:
        try:
            if name == "elevenlabs":
                if provider == "auto" and not _paid_ready(settings, "ELEVENLABS_API_KEY", approval_id):
                    continue
                return _eleven_speak(settings, gate, transport, text, lang, voice, approval_id, episode_id)
            if name == "openai":
                if provider == "auto" and not _paid_ready(settings, "OPENAI_API_KEY", approval_id):
                    continue
                return _openai_speak(settings, gate, transport, text, lang, voice, approval_id, episode_id)
            if name == "sapi":
                if lang != "en":
                    errors.append(f"sapi: only English is supported (got {lang})")
                    continue
                if not (sapi_check() if sapi_check else sapi_available()):
                    errors.append("sapi: Windows SAPI is not available")
                    continue
                runner = sapi_runner or _sapi_run
                dest = _voice_dir(settings) / f"{new_stem('sapi')}.wav"
                gate.run_free(provider="windows_sapi", operation="tts", episode_id=episode_id,
                              call=lambda: runner(text, dest, voice))
                meta = {"provider": "sapi", "model": "System.Speech", "voice": voice or "default",
                        "language": lang, "estimated_usd": 0.0, "text": text, "path": str(dest)}
                write_metadata(dest, log_safe(meta))
                return meta
            raise ValueError("provider must be auto, elevenlabs, openai or sapi")
        except ValueError:
            raise
        except Exception as exc:
            if provider != "auto":
                raise
            errors.append(f"{name}: {redact(str(exc), settings.secret_values())}")
    raise ProviderError("No speech provider succeeded. " + "; ".join(errors or ["no provider available"]))


def estimate_cost(settings, operation: str, provider: str, text: str = "") -> float:
    if operation == "transcribe":
        name = {"openai": "openai_stt", "gemini": "gemini_stt"}.get(provider)
        return round(estimate(settings, name, ESTIMATE_DEFAULTS[name]), 6) if name else 0.0
    if provider == "elevenlabs":
        return round(estimate(settings, "eleven_voice_tts", ESTIMATE_DEFAULTS["eleven_voice_tts"])
                     * max(1, -(-len(text) // 1000)), 6)
    if provider == "openai":
        return round(estimate(settings, "openai_tts", ESTIMATE_DEFAULTS["openai_tts"]), 6)
    return 0.0


# ---- tool registry ---------------------------------------------------------------------
def _handle_transcribe(ctx, args: dict) -> dict:
    settings, gate, transport = ctx_parts(ctx)
    allowed_paths = ctx.get("allowed_paths") if isinstance(ctx, dict) else getattr(ctx, "allowed_paths", None)
    return transcribe(settings, gate, transport, audio_path=args["audio_path"], language=args.get("language"),
                      provider=args.get("provider", "auto"), approval_id=args.get("approval_id", ""),
                      episode_id=args.get("episode_id", ""), allowed_paths=allowed_paths)


def _handle_speak(ctx, args: dict) -> dict:
    settings, gate, transport = ctx_parts(ctx)
    return speak(settings, gate, transport, text=args["text"], language=args.get("language", "auto"),
                 voice=args.get("voice"), provider=args.get("provider", "auto"),
                 approval_id=args.get("approval_id", ""), episode_id=args.get("episode_id", ""))


def _handle_detect(ctx, args: dict) -> dict:
    lang = detect_language(args.get("text", ""))
    return {"language": lang, "instruction": reply_language_instruction(lang)}


_APPROVAL = {"type": "string", "description": "Granted spend approval id (paid providers only; omit for free local fallback)."}

TOOLS = [
    {
        "name": "voice_transcribe",
        "description": "Transcribe an audio file to text (Telugu/English). Order: OpenAI, Gemini (paid, need approval), then local faster-whisper (free) if installed. Returns text and language code.",
        "parameters": {"type": "object", "properties": {
            "audio_path": {"type": "string"},
            "language": {"type": "string", "description": "ISO code hint such as 'te' or 'en'; omit for auto."},
            "provider": {"type": "string", "enum": ["auto", "openai", "gemini", "local"], "default": "auto"},
            "approval_id": _APPROVAL, "episode_id": {"type": "string"}},
            "required": ["audio_path"]},
        "handler": _handle_transcribe,
    },
    {
        "name": "voice_speak",
        "description": "Text to speech saved under data/media/voice/. Order: ElevenLabs multilingual (Telugu ok), OpenAI TTS (paid, need approval), then Windows SAPI (free, English only).",
        "parameters": {"type": "object", "properties": {
            "text": {"type": "string"},
            "language": {"type": "string", "default": "auto"},
            "voice": {"type": "string"},
            "provider": {"type": "string", "enum": ["auto", "elevenlabs", "openai", "sapi"], "default": "auto"},
            "approval_id": _APPROVAL, "episode_id": {"type": "string"}},
            "required": ["text"]},
        "handler": _handle_speak,
    },
    {
        "name": "voice_detect_language",
        "description": "Free: detect 'te' (Telugu script) or 'en' and return a reply-language instruction.",
        "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
        "handler": _handle_detect,
    },
]

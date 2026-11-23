"""Opt-in read-only provider checks. No generation or spend calls."""

from __future__ import annotations

from tmi.http_client import decode_json


PROVIDER_KEYS = {
    "openai": "OPENAI_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "elevenlabs": "ELEVENLABS_API_KEY",
    "tavily": "TAVILY_API_KEY",
    "serper": "SERPER_API_KEY",
    "kling": "KLING_API_KEY",
    "runway": "RUNWAY_API_KEY",
}


def check_provider(settings, transport, provider: str) -> dict:
    """Return a public connection result; never include a credential or raw API body."""
    if provider not in PROVIDER_KEYS:
        raise ValueError("Unknown provider")
    key = settings.key(PROVIDER_KEYS[provider])
    if not key:
        return {"provider": provider, "status": "not_configured", "connected": False,
                "detail": "Enter the API key in Settings."}
    if provider not in ("openai", "gemini", "elevenlabs"):
        return {"provider": provider, "status": "configured_unverified", "connected": False,
                "detail": "Key saved. A safe read-only connection check is not available here."}
    try:
        if provider == "openai":
            response = transport("GET", "https://api.openai.com/v1/models",
                                 {"Authorization": f"Bearer {key}"}, None, 15)
            if response.status != 200:
                return _failure(provider, response.status)
            body = decode_json(response)
            ids = {item.get("id") for item in body.get("data", []) if isinstance(item, dict)}
            selected = settings.models["openai_chat"]
            result = _success(provider, selected, selected in ids)
            result["available_models"] = sorted(model for model in ids if isinstance(model, str) and model)
            return result
        if provider == "gemini":
            response = transport("GET", "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000",
                                 {"x-goog-api-key": key}, None, 15)
            if response.status != 200:
                return _failure(provider, response.status)
            body = decode_json(response)
            ids = {item.get("name", "").removeprefix("models/") for item in body.get("models", []) if isinstance(item, dict)}
            selected = settings.models["gemini_chat"]
            result = _success(provider, selected, selected in ids)
            result["available_models"] = sorted(model for model in ids if isinstance(model, str) and model)
            return result
        response = transport("GET", "https://api.elevenlabs.io/v1/models",
                             {"xi-api-key": key}, None, 15)
        if response.status != 200:
            return _failure(provider, response.status)
        body = decode_json(response)
        if isinstance(body, list):
            items = body
        else:
            items = body.get("value", []) if isinstance(body.get("value"), list) else body.get("models", [])
        ids = {item.get("model_id") for item in items if isinstance(item, dict)}
        selected = settings.models["eleven_tts"]
        voice = settings.key("ELEVENLABS_VOICE_ID") or "RoLT1qx7XJRXxWSIG5hS"
        voice_response = transport("GET", f"https://api.elevenlabs.io/v1/voices/{voice}",
                                   {"xi-api-key": key}, None, 15)
        voice_ok = voice_response.status == 200
        result = _success(provider, selected, selected in ids)
        result["available_models"] = sorted(model for model in ids if isinstance(model, str) and model)
        result["voice_id"] = voice
        result["voice_available"] = voice_ok
        result["ready_for_preview"] = result["model_available"] and voice_ok
        result["detail"] = ("Model and voice listed; generation untested." if result["ready_for_preview"]
                            else "Connection works; selected model or voice is unavailable.")
        return result
    except Exception:
        return {"provider": provider, "status": "connection_error", "connected": False,
                "detail": "Connection check failed. Check network access and the local error log."}


def _failure(provider: str, status: int) -> dict:
    detail = "Key rejected or missing permissions." if status in (401, 403) else f"Provider returned HTTP {status}."
    return {"provider": provider, "status": "error", "connected": False, "http_status": status, "detail": detail}


def _success(provider: str, selected: str, available: bool) -> dict:
    return {"provider": provider, "status": "connected", "connected": True,
            "selected_model": selected, "model_available": available, "generation_verified": False,
            "detail": "Selected model listed; generation untested." if available
                      else "Connected; selected model was not in this account's model list."}

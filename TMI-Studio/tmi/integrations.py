"""Truthful integration catalog and local, credential-free health history.

Only providers with existing production adapters are marked supported. A saved
key is configuration, not proof of a working connection. No credential is put
in SQLite or returned by these public views.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass

from tmi.config import PROVIDER_KEY_NAMES, YOUTUBE_CREDENTIAL_NAMES, Settings, save_settings_values, write_env_file
from tmi.provider_diagnostics import check_provider


@dataclass(frozen=True)
class ProviderSpec:
    id: str
    name: str
    category: str
    capabilities: tuple[str, ...]
    supported: bool = False
    testable: bool = False


CATALOG = (
    ProviderSpec("openai", "OpenAI", "AI", ("chat", "script", "image_analysis"), True, True),
    ProviderSpec("gemini", "Google Gemini", "AI", ("chat", "script", "image", "video"), True, True),
    ProviderSpec("anthropic", "Anthropic Claude", "AI", ("chat",)),
    ProviderSpec("xai", "xAI Grok", "AI", ("chat",)),
    ProviderSpec("openrouter", "OpenRouter", "AI", ("chat",)),
    ProviderSpec("ollama", "Ollama (local, free fallback)", "AI", ("chat", "tool_calling"), True),
    ProviderSpec("lmstudio", "LM Studio", "AI", ("chat",)),
    ProviderSpec("elevenlabs", "ElevenLabs", "Audio", ("tts", "music", "sfx"), True, True),
    ProviderSpec("deepgram", "Deepgram", "Audio", ("transcription",)),
    ProviderSpec("tavily", "Tavily", "Research", ("search",), True),
    ProviderSpec("serper", "Serper", "Research", ("search", "image_search"), True),
    ProviderSpec("brave", "Brave Search", "Research", ("search",)),
    ProviderSpec("wikimedia", "Wikimedia Commons", "Research", ("image_search",), True),
    ProviderSpec("kling", "Kling", "Video", ("text_to_video",), True),
    ProviderSpec("runway", "Runway", "Video", ("text_to_video",), True),
    ProviderSpec("s3", "S3-compatible storage", "Storage", ("upload", "download")),
    ProviderSpec("google_drive", "Google Drive", "Storage", ("upload", "download")),
    ProviderSpec("youtube", "YouTube", "Publishing", ("private_upload",), True),
)
BY_ID = {provider.id: provider for provider in CATALOG}


def _fingerprint(db, key: str) -> str:
    if not key:
        return ""
    db._execute("INSERT OR IGNORE INTO app_state (key, value) VALUES ('integration_salt', ?)",
                (secrets.token_hex(32),), commit=True)
    salt = db._execute("SELECT value FROM app_state WHERE key='integration_salt'").fetchone()[0]
    return hashlib.sha256((salt + key).encode("utf-8")).hexdigest()


def _ollama_row(settings: Settings, db, provider: ProviderSpec) -> dict:
    from tmi.providers import ollama_status

    info = ollama_status(settings)
    return {
        "provider_id": provider.id, "name": provider.name, "category": provider.category,
        "capabilities": list(provider.capabilities), "supported": True, "testable": False,
        "authentication": "none", "configured": info["running"], "enabled": settings.ollama_fallback,
        "status": "connected" if info["running"] else "not_running", "connected": info["running"],
        "last_tested": None, "last_success": None,
        "detail": info["detail"] + ("" if info["running"] else
                                    " Install: winget install Ollama.Ollama, then ollama pull qwen2.5:7b."),
        "selected_model": info["model"], "model_available": info["model_installed"] if info["running"] else None,
        "available_models": info["models"], "usage": integration_usage(db, provider.id),
        "fallback_enabled": settings.ollama_fallback, "url": info["url"],
    }


def _row(settings: Settings, db, provider: ProviderSpec) -> dict:
    if provider.id == "ollama":
        return _ollama_row(settings, db, provider)
    key_name = PROVIDER_KEY_NAMES.get(provider.id)
    configured = bool(settings.keys.get(key_name, "")) if key_name else provider.id == "wikimedia"
    if provider.id == "youtube":
        configured = bool(settings.keys.get("YOUTUBE_ACCESS_TOKEN")) or all(
            settings.keys.get(name) for name in
            ("YOUTUBE_REFRESH_TOKEN", "YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET")
        )
    disabled = provider.id in settings.disabled_providers
    history = db.integration_health(provider.id)
    secret_material = "\0".join(settings.keys.get(name, "") for name in YOUTUBE_CREDENTIAL_NAMES) \
                      if provider.id == "youtube" else settings.keys.get(key_name, "") if key_name else ""
    fingerprint = _fingerprint(db, secret_material)
    current = bool(history and history["credential_fingerprint"] == fingerprint)
    if not provider.supported:
        status = "unavailable"
    elif disabled:
        status = "disabled"
    elif not configured:
        status = "not_configured"
    elif current:
        status = history["status"]
    else:
        status = "configured_unverified"
    connected = status == "connected"
    return {
        "provider_id": provider.id, "name": provider.name, "category": provider.category,
        "capabilities": list(provider.capabilities), "supported": provider.supported,
        "testable": provider.testable, "authentication": "api_key" if key_name else "none",
        "configured": configured, "enabled": not disabled, "status": status,
        "connected": connected, "last_tested": history["last_tested"] if current else None,
        "last_success": history["last_success"] if current else None,
        "detail": history["detail"] if current else (
            "Adapter unavailable in this build." if not provider.supported else
            "Public endpoint has not been checked." if provider.id == "wikimedia" else
            "Saved credentials have not been verified." if configured else "Add credentials to connect."
        ),
        "selected_model": history["selected_model"] if current else "",
        "model_available": None if not current or history["model_available"] is None
                           else bool(history["model_available"]),
        "available_models": json.loads(history["available_models"]) if current else [],
        "usage": integration_usage(db, provider.id),
    }


def integration_usage(db, provider_id: str) -> dict:
    """Local request ledger, never presented as a provider invoice."""
    records = [item for item in db.ledger() if item["provider"] == provider_id and not item["mock"]]
    unknown = [item for item in records if item["actual_usd"] is None]
    return {
        "recorded_requests": len(records),
        "unknown_charge_requests": len(unknown),
        "estimated_usd": round(sum(float(item["estimated_usd"] or 0) for item in records), 6),
        "calculated_or_reserved_usd": round(sum(float(item["actual_usd"] or item["estimated_usd"] or 0)
                                                for item in records), 6),
        "provider_confirmed_bill_usd": None,
        "last_usage": records[-1]["ts"] if records else None,
    }


def list_integrations(settings: Settings, db, *, category: str = "", status: str = "", search: str = "") -> list[dict]:
    rows = [_row(settings, db, provider) for provider in CATALOG]
    if category:
        rows = [row for row in rows if row["category"].casefold() == category.casefold()]
    if status:
        rows = [row for row in rows if row["status"] == status]
    if search:
        query = search.casefold()
        rows = [row for row in rows if query in " ".join((row["name"], row["category"],
                *row["capabilities"])).casefold()]
    return rows


def test_integration(settings: Settings, db, transport, provider_id: str) -> dict:
    provider = BY_ID.get(provider_id)
    if not provider:
        raise ValueError("Unknown integration")
    if not provider.supported:
        return _row(settings, db, provider)
    if provider_id in settings.disabled_providers:
        return _row(settings, db, provider)
    if not provider.testable:
        return _row(settings, db, provider)
    result = check_provider(settings, transport, provider_id)
    key_name = PROVIDER_KEY_NAMES[provider_id]
    db.save_integration_health(
        provider_id=provider_id,
        credential_fingerprint=_fingerprint(db, settings.keys.get(key_name, "")),
        status=result["status"], connected=bool(result["connected"]),
        detail=result.get("detail", ""), selected_model=result.get("selected_model", ""),
        model_available=result.get("model_available"),
        available_models=result.get("available_models", []),
    )
    return _row(settings, db, provider)


def set_integration_enabled(settings: Settings, db, provider_id: str, enabled: bool) -> dict:
    provider = BY_ID.get(provider_id)
    if not provider or not provider.supported or provider_id in ("wikimedia", "ollama"):
        raise ValueError("This integration cannot be toggled")
    if not settings.env_file:
        raise ValueError("No local settings file is configured")
    write_env_file(settings.env_file, {f"TMI_PROVIDER_{provider_id.upper()}_ENABLED": "1" if enabled else "0"})
    if enabled:
        settings.disabled_providers.discard(provider_id)
    else:
        settings.disabled_providers.add(provider_id)
    return _row(settings, db, provider)


def disconnect_integration(settings: Settings, db, provider_id: str) -> dict:
    """Remove the local credential and disable this provider.

    A process environment key cannot be removed from here, so fail rather than
    claiming a disconnect that would be undone on restart.
    """
    provider = BY_ID.get(provider_id)
    key_name = PROVIDER_KEY_NAMES.get(provider_id)
    if not provider or not provider.supported or not key_name:
        raise ValueError("This integration cannot be disconnected")
    if not settings.env_file:
        raise ValueError("No local settings file is configured")
    import os
    names = YOUTUBE_CREDENTIAL_NAMES if provider_id == "youtube" else (key_name,)
    if any(os.environ.get(name) for name in names):
        raise ValueError("Credential is set in the process environment; remove it there first")
    save_settings_values(settings.env_file, {**{name: "" for name in names},
                                             f"TMI_PROVIDER_{provider_id.upper()}_ENABLED": "0"}, settings.vault)
    for name in names:
        settings.keys[name] = ""
    settings.disabled_providers.add(provider_id)
    return _row(settings, db, provider)

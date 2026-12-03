"""The desktop agent's chosen brain: the owner's OpenAI or Gemini key and model.

The key is never returned, logged, or written into the guide. A validation call uses
the injected HTTP transport, so tests never contact a provider.
"""

from __future__ import annotations

import json
import re

MODEL_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
PROVIDERS = ("openai", "gemini")
KEY_FOR = {"openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY"}
MODEL_FOR = {"openai": "openai_chat", "gemini": "gemini_chat"}
# Ids this build already knows. The owner can type another id; validation asks the provider.
CATALOG = {
    "openai": ("gpt-6.2-astra", "gpt-5-nano", "gpt-4.1-nano"),
    "gemini": ("gemini-3.8-flash",),
}
_PROBE = "Reply with the single word ok."


def model_id_ok(model: str) -> bool:
    return bool(MODEL_ID.fullmatch((model or "").strip()))


def catalog() -> dict:
    return {name: list(models) for name, models in CATALOG.items()}


def active_provider(settings) -> str:
    chosen = getattr(settings, "chat_provider", "") or ""
    if chosen in PROVIDERS and settings.key_set(KEY_FOR[chosen]):
        return chosen
    if settings.key_set("OPENAI_API_KEY"):
        return "openai"
    if settings.key_set("GEMINI_API_KEY"):
        return "gemini"
    return chosen if chosen in PROVIDERS else "openai"


def active_model(settings, provider: str) -> str:
    slot = MODEL_FOR.get(provider, "openai_chat")
    return (settings.models.get(slot) or "").strip()


def public_choice(settings) -> dict:
    provider = active_provider(settings)
    return {
        "provider": provider,
        "model": active_model(settings, provider),
        "openai_set": settings.key_set("OPENAI_API_KEY"),
        "gemini_set": settings.key_set("GEMINI_API_KEY"),
        "models": catalog(),
        "mode": settings.provider_mode,
    }


def validate_key(provider: str, model: str, key: str, transport) -> dict:
    """One short completion. The key is not included in the result."""
    provider = (provider or "").strip().lower()
    model = (model or "").strip()
    key = (key or "").strip()
    if provider not in PROVIDERS:
        return {"ok": False, "provider": provider, "model": model,
                "detail": "Choose OpenAI or Google Gemini."}
    if not model_id_ok(model):
        return {"ok": False, "provider": provider, "model": model,
                "detail": "Enter a model id such as gpt-5-nano or gemini-3.8-flash."}
    if len(key) < 12:
        return {"ok": False, "provider": provider, "model": model,
                "detail": "Paste your own API key. It is not saved until the provider accepts it."}
    try:
        if provider == "openai":
            body = {"model": model, "messages": [{"role": "user", "content": _PROBE}],
                    "max_completion_tokens": 16}
            response = transport(
                "POST", "https://api.openai.com/v1/chat/completions",
                {"Authorization": "Bearer " + key, "Content-Type": "application/json"},
                json.dumps(body).encode("utf-8"), 20)
        else:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            body = {"contents": [{"parts": [{"text": _PROBE}]}]}
            response = transport(
                "POST", url, {"x-goog-api-key": key, "Content-Type": "application/json"},
                json.dumps(body).encode("utf-8"), 20)
    except Exception:
        return {"ok": False, "provider": provider, "model": model,
                "detail": "Could not reach the provider. Check the network. The key was not saved."}
    status = getattr(response, "status", 0)
    if status != 200:
        return {"ok": False, "provider": provider, "model": model,
                "detail": f"The provider rejected the key or the model (HTTP {status}). Nothing was saved."}
    return {"ok": True, "provider": provider, "model": model,
            "detail": "The key works. It is stored in the OS credential vault, not in a project file."}

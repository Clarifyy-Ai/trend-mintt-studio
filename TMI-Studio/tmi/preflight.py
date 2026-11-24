"""Preflight (spec 6.2): decide BEFORE any LLM/paid call whether an intent can run.

check(intent, settings, ...) -> {"ok": bool, "intent", "type", "blocker", "hint"}
Blocker types: missing_key, unreachable, capability, budget, mock_mode, unsupported.
Never makes a model call; the only network use is the Ollama /api/tags and /api/show probes.
"""

from __future__ import annotations

import re

SETTINGS_HINT = "Open Settings to fix this."
PAID = {"image", "video", "research", "voice", "youtube_upload"}
MIN_COST_USD = {"image": 0.02, "video": 0.25, "research": 0.02, "voice": 0.01}
VISION_RE = re.compile(r"\b(describe|what('?s| is) (in|on)|read|ocr|analy[sz]e|look at|identify|caption|"
                       r"extract (the )?text)\b.*\b(image|photo|picture|screenshot|pic|this|it|attached)\b"
                       r"|\b(image|photo|picture|screenshot)\b.*\b(say|show|contain)")


def _ok(intent: str) -> dict:
    return {"ok": True, "intent": intent, "type": "", "blocker": "", "hint": ""}


def _blocked(intent: str, kind: str, blocker: str) -> dict:
    return {"ok": False, "intent": intent, "type": kind, "blocker": blocker, "hint": SETTINGS_HINT}


def _name_supports_vision(model: str) -> bool:
    from tmi.tools.vision import OLLAMA_VISION_CANDIDATES

    name = (model or "").lower()
    base = name.split(":", 1)[0]
    return any(base == c or name == c for c in OLLAMA_VISION_CANDIDATES)


def model_supports_vision(model: str, settings=None, transport=None) -> bool:
    """Ask Ollama /api/show for the model's capabilities ("vision"); name matching only if unreported."""
    from tmi import providers as prov

    if settings is not None:
        caps = prov.ollama_model_capabilities(settings, model, transport)
        if caps is not None:
            return "vision" in caps
    return _name_supports_vision(model)


def _cloud_vision(settings) -> str | None:
    from tmi import providers as prov

    if getattr(settings, "provider_mode", "mock") != "live":
        return None
    for name in ("openai", "gemini"):
        if prov.cloud_key_set(settings, name):
            return name
    return None


def check_vision(settings, transport=None, *, ollama_models: list[str] | None = None) -> dict:
    if _cloud_vision(settings):
        return _ok("vision")
    if not getattr(settings, "ollama_fallback", True) and ollama_models is None:
        return _blocked("vision", "missing_key", "No vision-capable model: add OPENAI_API_KEY or GEMINI_API_KEY "
                                                 "(live mode) or enable Ollama with a vision model (e.g. llava).")
    tag_caps: dict = {}
    if ollama_models is None:
        from tmi import providers as prov
        try:
            info = prov.ollama_list_model_info(settings, transport)
            ollama_models = [i["name"] for i in info]
            tag_caps = {i["name"]: i["capabilities"] for i in info if i["capabilities"] is not None}
        except Exception as exc:  # noqa: BLE001
            return _blocked("vision", "unreachable",
                            f"Ollama is not reachable ({type(exc).__name__}) and no cloud vision key is set.")
    wanted = ((getattr(settings, "models", {}) or {}).get("ollama_vision") or "").strip()
    if wanted:
        if not model_supports_vision(wanted, settings, transport):
            return _blocked("vision", "capability", f"Configured Ollama model '{wanted}' is not verified as "
                                                    "vision-capable; pick llava or qwen2.5vl.")
        if not any(m == wanted or m.split(":")[0] == wanted.split(":")[0] for m in ollama_models):
            return _blocked("vision", "capability", f"Vision model '{wanted}' is not installed in Ollama.")
        return _ok("vision")
    if any(('vision' in tag_caps[m]) if m in tag_caps else model_supports_vision(m, settings, transport)
           for m in ollama_models):
        return _ok("vision")
    return _blocked("vision", "capability", "The installed Ollama model(s) are text-only and can't see images. "
                                            "Run `ollama pull llava` or add a cloud vision key.")


def check(intent: str, settings, *, remaining_usd: float | None = None, transport=None,
          ollama_models: list[str] | None = None, has_ollama: bool | None = None) -> dict:
    """Return ok or the exact first blocker for one intent/tool."""
    if intent == "vision":
        return check_vision(settings, transport, ollama_models=ollama_models)
    mode = (getattr(settings, "provider_mode", None) or "mock").lower()
    if intent in PAID and mode != "live":
        return _blocked(intent, "mock_mode", "Provider mode is mock, so paid tools only return samples — "
                                             "switch Settings > Provider mode to live.")
    from tmi.tools import capabilities

    cap = capabilities.check("", mode, settings, intents=[intent], has_ollama=has_ollama)
    if not cap["ok"]:
        item = cap["missing"][0]
        kind = {"api_key": "missing_key", "install": "unsupported", "plugin": "missing_key"}.get(item["type"],
                                                                                              "unsupported")
        if item["type"] == "api_key" and "Ollama" in item["how_to_fix"]:
            kind = "unreachable"
        return _blocked(intent, kind, item["how_to_fix"])
    if intent in MIN_COST_USD and remaining_usd is not None and remaining_usd < MIN_COST_USD[intent]:
        return _blocked(intent, "budget", f"Remaining budget ${max(remaining_usd, 0):.2f} is below the minimum "
                                          f"${MIN_COST_USD[intent]:.2f} needed to {intent}; raise it in Settings.")
    return _ok(intent)


def wants_vision(text: str) -> bool:
    return bool(VISION_RE.search((text or "").lower()))


def request_intents(text: str, *, has_images: bool = False) -> list[str]:
    from tmi.tools.capabilities import detect_intents

    found = [i for i in detect_intents(text) if i in PAID]
    if has_images and wants_vision(text):
        found = [i for i in found if i != "image"] + ["vision"]
    return found

"""Zero-token honesty layer: say plainly what the app can't do yet and how to fix it.

Keyword detection is deterministic (no LLM call). check() maps a request to
intents, then intents to requirements (API keys, installs, connectors, mode).
"""

from __future__ import annotations

import importlib.util
import os
import re
from pathlib import Path

LLM_KEYS = ("OPENAI_API_KEY", "GEMINI_API_KEY")
IMAGE_KEYS = ("OPENAI_API_KEY", "GEMINI_API_KEY", "IMAGE_API_KEY")
VIDEO_KEYS = ("RUNWAY_API_KEY", "KLING_API_KEY", "KLING_ACCESS_KEY", "VIDEO_API_KEY")
SEARCH_KEYS = ("TAVILY_API_KEY", "SERPER_API_KEY")
VOICE_KEYS = ("ELEVENLABS_API_KEY",)
YOUTUBE_KEYS = ("YOUTUBE_ACCESS_TOKEN", "YOUTUBE_REFRESH_TOKEN")
KEYS_HINT = "Settings > API keys"
PAID_INTENTS = {"image", "video", "research", "voice", "youtube_upload"}

# Order matters only for message order; every matching intent is reported.
INTENTS: list[tuple[str, str]] = [
    ("youtube_upload", r"\b(upload|publish|post)\b.*\byoutube\b|\byoutube\b.*\b(upload|publish)\b"),
    ("video", r"\b(video|clip|animate|animation|footage|reels?|shorts|(?:youtube|yt) short)\b"),
    ("image", r"\b(image|images|picture|photo|thumbnail|poster|logo|illustration|draw|render|artwork)\b"),
    ("voice", r"\b(voice|voiceover|voice-over|tts|text to speech|text-to-speech|narrat\w*|speak|read aloud)\b"),
    ("research", r"\b(research|search the web|web search|look up|google|latest news|find sources|fact[- ]check)\b"),
    ("browser", r"\b(browser|browse|website|web page|webpage|open (the )?site|scrape|click|navigate to)\b"),
    ("email", r"\b(e-?mail|gmail|inbox|outlook)\b"),
    ("whatsapp", r"\bwhats ?app\b"),
    ("calendar", r"\b(calendar|meeting invite|schedule a meeting|appointment)\b"),
    ("github", r"\b(github|pull request|repo issues?)\b"),
    ("drive", r"\b(google drive|gdrive|my drive)\b"),
    ("phone", r"\b(phone call|call (him|her|them|my|the)|make a call|dial|sms|text message)\b"),
    ("payments", r"\b(pay|payment|upi|invoice|refund|charge (the|my) card|send money|transfer money)\b"),
    ("code_fix", r"\b(fix|debug|refactor)\b.*\b(code|bug|error|script|function|test)\b|\bstack ?trace\b"),
    ("chat", r"\b(chat|explain|summari[sz]e|write|draft|plan|brainstorm|translate)\b"),
]

UNSUPPORTED = {
    "email": ("Email", "Can't send or read email yet — needs a mail connector (e.g. Gmail API OAuth client or an SMTP plugin)."),
    "whatsapp": ("WhatsApp", "Can't message on WhatsApp yet — needs a WhatsApp Business (Cloud) API connector."),
    "calendar": ("Calendar", "Can't manage calendars yet — needs a calendar connector (e.g. Google Calendar API OAuth)."),
    "phone": ("Phone calls/SMS", "Can't place calls or SMS yet — needs a telephony connector (e.g. Twilio API key)."),
    "payments": ("Payments", "Can't make payments yet — needs a payments connector (e.g. Razorpay or Stripe API); payments always need your approval."),
}

LABELS = {
    "image": "create images", "video": "create videos", "research": "research the web",
    "voice": "generate voice", "youtube_upload": "upload to YouTube", "browser": "control a browser",
    "code_fix": "fix code", "chat": "answer with a live model",
}


def _key_set(settings, name: str) -> bool:
    if settings is None:
        return bool(os.environ.get(name))
    if hasattr(settings, "key_set"):
        return bool(settings.key_set(name))
    keys = getattr(settings, "keys", None) or (settings if isinstance(settings, dict) else {})
    return bool(keys.get(name))


def detect_intents(text: str) -> list[str]:
    low = (text or "").lower()
    return [name for name, pattern in INTENTS if re.search(pattern, low)]


def playwright_installed() -> bool:
    return importlib.util.find_spec("playwright") is not None


def chromium_installed() -> bool:
    base = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    candidates = [Path(base)] if base and base != "0" else []
    local = os.environ.get("LOCALAPPDATA")
    if local:
        candidates.append(Path(local) / "ms-playwright")
    candidates += [Path.home() / ".cache" / "ms-playwright", Path.home() / "Library" / "Caches" / "ms-playwright"]
    for root in candidates:
        try:
            if root.is_dir() and any(p.name.startswith("chromium") for p in root.iterdir()):
                return True
        except OSError:
            continue
    return False


def _need_key(missing: list, label: str, names: tuple[str, ...], settings) -> None:
    if any(_key_set(settings, n) for n in names):
        return
    shown = " or ".join(names[:2])
    missing.append({
        "type": "api_key", "name": shown,
        "how_to_fix": f"Can't {label} yet — add {shown} in {KEYS_HINT}.",
    })


NO_BRAIN = ("No AI brain connected — install Ollama (winget install Ollama.Ollama, then `ollama pull qwen2.5:7b`) "
            "or add OPENAI_API_KEY / GEMINI_API_KEY in Settings.")


def ollama_ready(settings) -> bool:
    """Ollama fallback is on and reachable (1s probe, cached ~30s)."""
    if not getattr(settings, "ollama_fallback", True):
        return False
    try:
        from tmi.providers import ollama_status
        status = ollama_status(settings if hasattr(settings, "key_set") else None)
        return bool(status["running"] and status["models"])  # reachable with at least one model
    except Exception:  # noqa: BLE001
        return False


def _need_llm(missing: list, settings, has_ollama=None) -> None:
    if any(_key_set(settings, n) for n in LLM_KEYS):
        return
    if ollama_ready(settings) if has_ollama is None else has_ollama:
        return
    missing.append({"type": "api_key", "name": " or ".join(LLM_KEYS), "how_to_fix": NO_BRAIN})


CONNECTOR_INTENTS = ("email", "whatsapp", "calendar", "drive", "github")
CONNECTOR_TEXT = {
    "email": "Can't send or read email yet",
    "whatsapp": "Can't message on WhatsApp yet — needs a WhatsApp Business (Cloud) API or WhatsApp connector",
    "calendar": "Can't manage calendars yet",
    "drive": "Can't use Google Drive yet",
    "github": "Can't use GitHub yet",
}
CONNECTOR_HOWTO = ("Settings > Connectors > Add: pick stdio (command + args) or http (URL + token), "
                   "store secrets as MCP_* keys, Test, then enable.")


def _need_connector(missing: list, intent: str, settings) -> None:
    try:
        from tmi import mcp_client
        if mcp_client.has_capability(settings, intent):
            return
        label, server = mcp_client.SUGGESTIONS[intent]
    except Exception:  # noqa: BLE001
        return
    missing.append({"type": "unsupported", "connector": intent, "name": label,
                    "how_to_fix": f"{CONNECTOR_TEXT[intent]} — add a {label} MCP connector, e.g. {server}. {CONNECTOR_HOWTO}"})


def check(request_text: str, mode: str | None = None, settings=None, *, intents: list[str] | None = None,
          has_playwright=None, has_chromium=None, has_ollama=None) -> dict:
    mode = (mode or getattr(settings, "provider_mode", None) or "mock").lower()
    found = intents if intents is not None else detect_intents(request_text)
    if "youtube_upload" in found and "video" in found and not re.search(r"\b(make|create|generate)\b", (request_text or "").lower()):
        found = [i for i in found if i != "video"]
    missing: list[dict] = []
    for intent in found:
        label = LABELS.get(intent, intent)
        if intent in CONNECTOR_INTENTS:
            _need_connector(missing, intent, settings)
        elif intent in UNSUPPORTED:
            name, fix = UNSUPPORTED[intent]
            missing.append({"type": "unsupported", "name": name, "how_to_fix": fix})
        elif intent == "image":
            _need_key(missing, label, IMAGE_KEYS, settings)
        elif intent == "video":
            _need_key(missing, label, VIDEO_KEYS, settings)
        elif intent == "research":
            _need_key(missing, label, SEARCH_KEYS, settings)
            _need_llm(missing, settings, has_ollama)
        elif intent == "voice":
            _need_key(missing, label, VOICE_KEYS, settings)
        elif intent == "youtube_upload":
            if not any(_key_set(settings, n) for n in YOUTUBE_KEYS):
                missing.append({"type": "plugin", "name": "YouTube OAuth",
                                "how_to_fix": "Can't upload to YouTube yet — YouTube OAuth isn't configured; add YOUTUBE_CLIENT_ID/SECRET and connect in Settings > Integrations."})
        elif intent == "browser":
            pw = playwright_installed() if has_playwright is None else has_playwright
            cr = (chromium_installed() if pw else False) if has_chromium is None else has_chromium
            if not pw:
                missing.append({"type": "install", "name": "playwright",
                                "how_to_fix": "Can't control a browser yet — run: pip install playwright && python -m playwright install chromium"})
            elif not cr:
                missing.append({"type": "install", "name": "chromium",
                                "how_to_fix": "Can't control a browser yet — run: python -m playwright install chromium"})
            _need_llm(missing, settings, has_ollama)
        elif intent in ("code_fix", "chat"):
            _need_llm(missing, settings, has_ollama)
    # de-duplicate (e.g. several intents needing an LLM key)
    seen, unique = set(), []
    for item in missing:
        key = (item["type"], item["name"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    if mode != "live" and any(i in PAID_INTENTS for i in found):
        unique.append({"type": "unsupported", "name": "provider mode",
                       "how_to_fix": "Provider mode is mock, so paid tools return samples — switch Settings > Provider mode to live."})
    ok = not unique
    message = "Ready." if ok else " ".join(item["how_to_fix"] for item in unique)
    return {"ok": ok, "intents": found, "missing": unique, "message": message}


def _handle_check(ctx, args: dict) -> dict:
    settings = ctx.get("settings") if isinstance(ctx, dict) else getattr(ctx, "settings", None)
    return check((args or {}).get("request", ""), (args or {}).get("mode"), settings)


TOOLS = [
    {
        "name": "capabilities_check",
        "description": "Zero-cost check of whether the app can do a request right now (keys, installs, connectors, provider mode). Returns ok, missing items with one-line fixes, and a message.",
        "parameters": {
            "type": "object",
            "properties": {
                "request": {"type": "string", "description": "The user's request text."},
                "mode": {"type": "string", "enum": ["mock", "live"], "description": "Override provider mode."},
            },
            "required": ["request"],
        },
        "handler": _handle_check,
    },
]

"""Integration registry. Each entry names its keys, a connection test, and agent tools.

OpenAI, Gemini, ElevenLabs and Supabase have tests in this file. A generic REST
connector stores a base URL in the data folder and its key in the vault.
Adding another service means a new Integration row plus a tool handler. See INTEGRATIONS.md.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


@dataclass(frozen=True)
class Integration:
    id: str
    name: str
    keys: tuple[str, ...]
    tools: tuple[str, ...]
    status: str  # working | limited
    detail: str


REGISTRY = (
    Integration("openai", "OpenAI", ("OPENAI_API_KEY",), ("chat", "agent tools"), "working",
                "Key check is a short chat completion. The agent uses the model you pick."),
    Integration("gemini", "Google Gemini", ("GEMINI_API_KEY",), ("chat", "agent tools"), "working",
                "Key check is a short generateContent call. The agent uses the model you pick."),
    Integration("elevenlabs", "ElevenLabs", ("ELEVENLABS_API_KEY",),
                ("eleven_voices", "eleven_agents", "eleven_conversation_url", "speak"), "limited",
                "Voices and Conversational AI agents are listed over HTTPS. Speech spends budget after approval. "
                "The live microphone session is the signed WebSocket, not an in-app call."),
    Integration("supabase", "Supabase", ("SUPABASE_KEY",), ("sync_record",), "limited",
                "SQLite stays the database. Sync copies JSON records when a URL and key are set. "
                "Episode media is not uploaded."),
    Integration("rest", "Generic REST", ("REST_API_KEY",), ("rest_request",), "limited",
                "One HTTPS base URL plus a key. The agent may call it only after you approve the request."),
)


def list_integrations(settings) -> list[dict]:
    rows = []
    for item in REGISTRY:
        configured = all(settings.key_set(name) for name in item.keys if name != "SUPABASE_KEY" or settings.key_set(name))
        if item.id == "supabase":
            configured = bool(getattr(settings, "supabase_url", "")) and settings.key_set("SUPABASE_KEY")
        if item.id == "rest":
            configured = bool(_rest_config(settings).get("base_url")) and settings.key_set("REST_API_KEY")
        rows.append({
            "id": item.id, "name": item.name, "keys": list(item.keys), "tools": list(item.tools),
            "status": item.status, "detail": item.detail, "configured": configured,
        })
    return rows


def _rest_path(settings) -> Path:
    return Path(settings.data_dir) / "rest_connector.json"


def _rest_config(settings) -> dict:
    try:
        data = json.loads(_rest_path(settings).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_rest_config(settings, base_url: str, header: str = "Authorization") -> dict:
    url = (base_url or "").strip()
    if not url.startswith("https://") or len(url) > 200:
        raise ValueError("REST base URL must be https and shorter than 200 characters")
    header = (header or "Authorization").strip()
    if not header or len(header) > 40 or not header.replace("-", "").isalnum():
        raise ValueError("Header name must be a short token such as Authorization")
    payload = {"base_url": url.rstrip("/"), "header": header}
    path = _rest_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return payload


def check_integration(item_id: str, settings, transport) -> dict:
    item_id = (item_id or "").strip().lower()
    known = {item.id: item for item in REGISTRY}
    if item_id not in known:
        return {"ok": False, "detail": "Unknown integration."}
    if item_id in ("openai", "gemini"):
        from tmi.chat_brain import active_model, validate_key
        key_name = "OPENAI_API_KEY" if item_id == "openai" else "GEMINI_API_KEY"
        model = active_model(settings, item_id)
        result = validate_key(item_id, model, settings.key(key_name), transport)
        result["saved"] = False
        return result
    if item_id == "elevenlabs":
        from tmi.eleven_api import list_voices
        result = list_voices(settings, transport)
        result["saved"] = False
        return result
    if item_id == "supabase":
        url = (getattr(settings, "supabase_url", "") or "").strip()
        key = settings.key("SUPABASE_KEY")
        if not url.startswith("https://") or not key:
            return {"ok": False, "detail": "Set the Supabase URL and key first. Nothing was called."}
        try:
            response = transport("GET", url.rstrip("/") + "/rest/v1/", {"apikey": key, "Authorization": "Bearer " + key}, None, 15)
        except Exception:
            return {"ok": False, "detail": "Could not reach Supabase. Local SQLite is unchanged."}
        ok = getattr(response, "status", 0) in (200, 401, 404)
        return {"ok": ok, "detail": f"Supabase HTTP {getattr(response, 'status', 0)}. SQLite remains the local database."}
    config = _rest_config(settings)
    key = settings.key("REST_API_KEY")
    if not config.get("base_url") or not key:
        return {"ok": False, "detail": "Set the REST base URL and REST_API_KEY first."}
    header = config.get("header") or "Authorization"
    try:
        response = transport("GET", config["base_url"], {header: "Bearer " + key}, None, 15)
    except Exception:
        return {"ok": False, "detail": "Could not reach the REST base URL."}
    return {"ok": getattr(response, "status", 0) < 500,
            "detail": f"REST base URL returned HTTP {getattr(response, 'status', 0)}."}


def rest_request(settings, transport, method: str, path: str) -> dict:
    """Approved HTTPS call. The key is sent as a header and is not copied into the result."""
    method = (method or "GET").upper()
    if method not in ("GET", "POST"):
        return {"ok": False, "detail": "Only GET and POST are allowed."}
    config = _rest_config(settings)
    base = str(config.get("base_url") or "")
    if not base.startswith("https://"):
        return {"ok": False, "detail": "No HTTPS REST connector is configured."}
    path = (path or "").strip()
    if not path.startswith("/") or ".." in path or path.startswith("//"):
        return {"ok": False, "detail": "Path must start with / and stay on that host."}
    key = settings.key("REST_API_KEY")
    header = config.get("header") or "Authorization"
    try:
        response = transport(method, base + path, {header: "Bearer " + key} if key else {}, None, 20)
    except Exception:
        return {"ok": False, "detail": "The request failed before a response. The key was not logged."}
    body = getattr(response, "body", b"") or b""
    text = body.decode("utf-8", "replace")[:500]
    if key and key in text:
        text = text.replace(key, "[redacted]")
    return {"ok": getattr(response, "status", 0) < 400, "status": getattr(response, "status", 0), "body": text}

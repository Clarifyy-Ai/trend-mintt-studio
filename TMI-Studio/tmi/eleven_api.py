"""ElevenLabs reads the public HTTP API allows without opening a live microphone.

Speech synthesis still goes through the spend gate in tmi.providers.eleven_tts.
Conversational AI here lists agents and asks for a signed URL. The actual voice
session is a WebSocket the desktop does not host.
"""

from __future__ import annotations

import json

BASE = "https://api.elevenlabs.io/v1"


def _key(settings) -> str:
    return settings.key("ELEVENLABS_API_KEY") or ""


def _call(transport, key: str, method: str, path: str, body: dict | None = None):
    headers = {"xi-api-key": key, "Accept": "application/json"}
    payload = None if body is None else json.dumps(body).encode("utf-8")
    if payload is not None:
        headers["Content-Type"] = "application/json"
    return transport(method, BASE + path, headers, payload, 20)


def list_voices(settings, transport) -> dict:
    key = _key(settings)
    if not key:
        return {"ok": False, "detail": "Add ELEVENLABS_API_KEY in Settings. Nothing was called."}
    response = _call(transport, key, "GET", "/voices")
    if getattr(response, "status", 0) != 200:
        return {"ok": False, "detail": f"ElevenLabs voices returned HTTP {getattr(response, 'status', 0)}."}
    data = json.loads(response.body.decode("utf-8") or "{}")
    voices = []
    for item in data.get("voices") or []:
        if isinstance(item, dict):
            voices.append({"voice_id": item.get("voice_id", ""), "name": item.get("name", "")})
    return {"ok": True, "voices": voices[:40], "detail": f"{len(voices)} voices listed. Speech still needs an approval."}


def list_agents(settings, transport) -> dict:
    key = _key(settings)
    if not key:
        return {"ok": False, "detail": "Add ELEVENLABS_API_KEY in Settings before listing voice agents."}
    response = _call(transport, key, "GET", "/convai/agents")
    if getattr(response, "status", 0) != 200:
        return {"ok": False, "detail": f"Conversational AI agents returned HTTP {getattr(response, 'status', 0)}."}
    data = json.loads(response.body.decode("utf-8") or "{}")
    rows = data.get("agents") or data.get("items") or []
    agents = []
    for item in rows:
        if isinstance(item, dict):
            agents.append({"agent_id": item.get("agent_id") or item.get("id") or "",
                           "name": item.get("name") or ""})
    return {"ok": True, "agents": agents[:40],
            "detail": "Listed. Starting a live voice session needs the signed URL and a WebSocket client."}


def conversation_url(settings, transport, agent_id: str) -> dict:
    agent_id = (agent_id or "").strip()
    if not agent_id or "/" in agent_id or len(agent_id) > 80:
        return {"ok": False, "detail": "agent_id is missing or not a single id."}
    key = _key(settings)
    if not key:
        return {"ok": False, "detail": "Add ELEVENLABS_API_KEY in Settings."}
    response = _call(transport, key, "GET", f"/convai/conversation/get_signed_url?agent_id={agent_id}")
    if getattr(response, "status", 0) != 200:
        return {"ok": False, "detail": f"Signed URL returned HTTP {getattr(response, 'status', 0)}."}
    data = json.loads(response.body.decode("utf-8") or "{}")
    url = str(data.get("signed_url") or "")
    if not url.startswith("wss://"):
        return {"ok": False, "detail": "ElevenLabs did not return a wss signed URL."}
    return {"ok": True, "agent_id": agent_id, "signed_url": url,
            "detail": "Open this WebSocket to talk. This app does not stream the microphone itself."}

"""Live provider clients. Each paid call goes through Gate.run_paid before any socket."""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from urllib.parse import urlencode

from tmi.catalog import PROVIDERS, openai_estimate_usd, rough_tokens
from tmi.config import Settings
from tmi.errors import MissingCredential, ProviderError, ProviderModeError
from tmi.gate import Gate
from tmi.http_client import HttpResponse, decode_json
from tmi.redact import redact


def _require_live(settings: Settings) -> None:
    if settings.provider_mode != "live":
        raise ProviderModeError(
            f"Provider mode is '{settings.provider_mode}'. No request was sent."
        )


def _key(settings: Settings, name: str) -> str:
    value = settings.key(name)
    if not value:
        raise MissingCredential(f"{name} is empty. No request was sent.")
    return value


def _fail(settings: Settings, response: HttpResponse, label: str) -> None:
    if response.status < 400:
        return
    snippet = response.body[:400].decode("utf-8", errors="replace")
    raise ProviderError(redact(f"{label} HTTP {response.status}: {snippet}", settings.secret_values()))


def _estimate(settings: Settings, name: str) -> float:
    value = settings.estimates.get(name)
    if value is None:
        return 0.0
    return float(value)


def openai_chat(settings, gate: Gate, transport, *, messages: list[dict], model: str, approval_id: str,
                episode_id: str = "", operation: str = "chat", max_output_tokens: int | None = None,
                reasoning_effort: str | None = None) -> dict:
    _require_live(settings)
    _key(settings, "OPENAI_API_KEY")
    spec = PROVIDERS["openai_chat"]
    model = model or spec["model"]
    prompt = "\n".join(item.get("content", "") for item in messages)
    if max_output_tokens is not None and not 1 <= int(max_output_tokens) <= 4096:
        raise ValueError("max_output_tokens must be between 1 and 4096")
    output_cap = int(max_output_tokens) if max_output_tokens is not None else 400
    estimate = openai_estimate_usd(rough_tokens(prompt), output_cap, model)
    body = {"model": model, "messages": messages}
    if max_output_tokens is not None:
        body["max_completion_tokens"] = output_cap
    if reasoning_effort is not None:
        if reasoning_effort not in {"none", "low", "medium", "high"}:
            raise ValueError("Unsupported reasoning_effort")
        body["reasoning_effort"] = reasoning_effort

    def call():
        headers = {
            "Authorization": "Bearer " + settings.key("OPENAI_API_KEY"),
            "Content-Type": "application/json",
        }
        response = transport("POST", "https://api.openai.com/v1/chat/completions", headers, json.dumps(body).encode(), 120)
        _fail(settings, response, "OpenAI")
        data = decode_json(response)
        try:
            text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("OpenAI body had no choices[0].message.content. Nothing was filled in.") from exc
        usage = data.get("usage") or {}
        actual = None
        if "prompt_tokens" in usage and "completion_tokens" in usage:
            actual = openai_estimate_usd(int(usage["prompt_tokens"]), int(usage["completion_tokens"]), model)
        return {"text": text, "model": model, "actual_usd": actual, "usage": usage}

    return gate.run_paid(
        provider="openai",
        operation=operation,
        estimate_usd=estimate,
        approval_id=approval_id,
        episode_id=episode_id,
        call=call,
    )


def gemini_text(settings, gate: Gate, transport, *, prompt: str, model: str, approval_id: str,
                episode_id: str = "", operation: str = "chat") -> dict:
    _require_live(settings)
    _key(settings, "GEMINI_API_KEY")
    model = model or PROVIDERS["gemini_chat"]["model"]
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}

    def call():
        headers = {"x-goog-api-key": settings.key("GEMINI_API_KEY"), "Content-Type": "application/json"}
        response = transport("POST", url, headers, json.dumps(body).encode(), 120)
        _fail(settings, response, "Gemini")
        data = decode_json(response)
        texts = []
        for candidate in data.get("candidates") or []:
            content = candidate.get("content") or {}
            for part in content.get("parts") or []:
                if part.get("text"):
                    texts.append(part["text"])
        if not texts:
            raise ProviderError("Gemini returned no text parts. Nothing was filled in.")
        return {"text": "\n".join(texts), "model": model, "raw_keys": sorted(data.keys())}

    return gate.run_paid(
        provider="gemini",
        operation=operation,
        estimate_usd=_estimate(settings, "gemini_chat"),
        approval_id=approval_id,
        episode_id=episode_id,
        call=call,
    )


def gemini_image(settings, gate: Gate, transport, *, prompt: str, dest: Path, approval_id: str, episode_id: str = "") -> dict:
    _require_live(settings)
    _key(settings, "GEMINI_API_KEY")
    model = PROVIDERS["gemini_image"]["model"]
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}

    def call():
        headers = {"x-goog-api-key": settings.key("GEMINI_API_KEY"), "Content-Type": "application/json"}
        response = transport("POST", url, headers, json.dumps(body).encode(), 180)
        _fail(settings, response, "Gemini image")
        data = decode_json(response)
        blob = _first_inline(data)
        if not blob:
            raise ProviderError("Gemini image response had no inline image. No file was invented.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(base64.b64decode(blob))
        return {"path": str(dest), "model": model, "kind": "generated_illustration"}

    return gate.run_paid(
        provider="gemini",
        operation="image",
        estimate_usd=_estimate(settings, "gemini_image"),
        approval_id=approval_id,
        episode_id=episode_id,
        call=call,
    )


def gemini_video(settings, gate: Gate, transport, *, prompt: str, approval_id: str, episode_id: str = "") -> dict:
    _require_live(settings)
    _key(settings, "GEMINI_API_KEY")
    model = PROVIDERS["gemini_video"]["model"]
    body = {"model": model, "input": prompt}

    def call():
        headers = {"x-goog-api-key": settings.key("GEMINI_API_KEY"), "Content-Type": "application/json"}
        response = transport(
            "POST",
            "https://generativelanguage.googleapis.com/v1beta/interactions",
            headers,
            json.dumps(body).encode(),
            180,
        )
        _fail(settings, response, "Gemini video")
        data = decode_json(response)
        return {"model": model, "response": data, "file_written": False}

    return gate.run_paid(
        provider="gemini",
        operation="video",
        estimate_usd=_estimate(settings, "gemini_video"),
        approval_id=approval_id,
        episode_id=episode_id,
        call=call,
    )


def eleven_tts(settings, gate: Gate, transport, *, text: str, dest: Path, approval_id: str, episode_id: str = "", estimate_usd: float | None = None) -> dict:
    _require_live(settings)
    _key(settings, "ELEVENLABS_API_KEY")
    voice = settings.key("ELEVENLABS_VOICE_ID") or "RoLT1qx7XJRXxWSIG5hS"
    model = settings.models.get("eleven_tts", PROVIDERS["eleven_tts"]["model"])
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice}/with-timestamps"
    body = {"text": text, "model_id": model, "language_code": "te"}

    def call():
        headers = {"xi-api-key": settings.key("ELEVENLABS_API_KEY"), "Content-Type": "application/json"}
        response = transport("POST", url, headers, json.dumps(body).encode(), 180)
        _fail(settings, response, "ElevenLabs TTS")
        data = decode_json(response)
        audio_b64 = data.get("audio_base64")
        if not audio_b64:
            raise ProviderError("ElevenLabs TTS body had no audio_base64. No audio was invented.")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(base64.b64decode(audio_b64))
        alignment = data.get("alignment")
        return {
            "path": str(dest),
            "model": model,
            "alignment": alignment,
            "timestamps": "character_alignment_from_provider" if alignment else "missing_in_provider_body",
        }

    return gate.run_paid(
        provider="elevenlabs",
        operation="tts",
        estimate_usd=estimate_usd if estimate_usd is not None else _estimate(settings, "eleven_tts"),
        approval_id=approval_id,
        episode_id=episode_id,
        call=call,
    )


def eleven_music(settings, gate: Gate, transport, *, prompt: str, length_ms: int, dest: Path, approval_id: str, episode_id: str = "") -> dict:
    _require_live(settings)
    _key(settings, "ELEVENLABS_API_KEY")
    model = PROVIDERS["eleven_music"]["model"]
    length_ms = max(3000, min(600000, int(length_ms)))
    body = {
        "prompt": prompt,
        "model_id": model,
        "music_length_ms": length_ms,
        "force_instrumental": True,
    }

    def call():
        headers = {"xi-api-key": settings.key("ELEVENLABS_API_KEY"), "Content-Type": "application/json"}
        response = transport("POST", "https://api.elevenlabs.io/v1/music", headers, json.dumps(body).encode(), 180)
        _fail(settings, response, "ElevenLabs music")
        dest.parent.mkdir(parents=True, exist_ok=True)
        written = _write_audio_response(dest, response)
        return {"path": str(dest), "model": model, "bytes": written, "timestamps": None, "instrumental": True}

    return gate.run_paid(
        provider="elevenlabs",
        operation="music",
        estimate_usd=_estimate(settings, "eleven_music"),
        approval_id=approval_id,
        episode_id=episode_id,
        call=call,
    )


def eleven_sfx(settings, gate: Gate, transport, *, prompt: str, duration_s: float, dest: Path, approval_id: str, episode_id: str = "") -> dict:
    _require_live(settings)
    _key(settings, "ELEVENLABS_API_KEY")
    model = PROVIDERS["eleven_sfx"]["model"]
    duration_s = max(0.5, min(30.0, float(duration_s)))
    body = {"text": prompt, "model_id": model, "duration_seconds": duration_s}

    def call():
        headers = {"xi-api-key": settings.key("ELEVENLABS_API_KEY"), "Content-Type": "application/json"}
        response = transport(
            "POST",
            "https://api.elevenlabs.io/v1/sound-generation",
            headers,
            json.dumps(body).encode(),
            180,
        )
        _fail(settings, response, "ElevenLabs sfx")
        dest.parent.mkdir(parents=True, exist_ok=True)
        written = _write_audio_response(dest, response)
        return {"path": str(dest), "model": model, "bytes": written, "timestamps": None}

    return gate.run_paid(
        provider="elevenlabs",
        operation="sfx",
        estimate_usd=_estimate(settings, "eleven_sfx"),
        approval_id=approval_id,
        episode_id=episode_id,
        call=call,
    )


def tavily_search(settings, gate: Gate, transport, *, query: str, approval_id: str, episode_id: str = "") -> dict:
    _require_live(settings)
    _key(settings, "TAVILY_API_KEY")
    body = {"query": query, "search_depth": "basic", "max_results": 5}

    def call():
        headers = {
            "Authorization": "Bearer " + settings.key("TAVILY_API_KEY"),
            "Content-Type": "application/json",
        }
        response = transport("POST", "https://api.tavily.com/search", headers, json.dumps(body).encode(), 60)
        _fail(settings, response, "Tavily")
        data = decode_json(response)
        hits = []
        for item in data.get("results") or []:
            hits.append(
                {
                    "title": item.get("title"),
                    "url": item.get("url"),
                    "content": item.get("content"),
                    "retrieved": True,
                    "provider": "tavily",
                }
            )
        return {"provider": "tavily", "query": query, "results": hits, "retrieved": True}

    return gate.run_paid(
        provider="tavily",
        operation="search",
        estimate_usd=_estimate(settings, "tavily"),
        approval_id=approval_id,
        episode_id=episode_id,
        call=call,
    )


def serper_search(settings, gate: Gate, transport, *, query: str, images: bool, approval_id: str, episode_id: str = "") -> dict:
    _require_live(settings)
    _key(settings, "SERPER_API_KEY")
    route = "images" if images else "search"
    body = {"q": query, "gl": "in", "hl": "te"}

    def call():
        headers = {"X-API-KEY": settings.key("SERPER_API_KEY"), "Content-Type": "application/json"}
        response = transport(
            "POST",
            f"https://google.serper.dev/{route}",
            headers,
            json.dumps(body).encode(),
            60,
        )
        _fail(settings, response, "Serper")
        data = decode_json(response)
        return {"provider": "serper", "route": route, "query": query, "response": data, "retrieved": True}

    return gate.run_paid(
        provider="serper",
        operation=route,
        estimate_usd=_estimate(settings, "serper"),
        approval_id=approval_id,
        episode_id=episode_id,
        call=call,
    )


def wikimedia_search(settings, gate: Gate, transport, *, query: str, approval_id: str, episode_id: str = "") -> dict:
    _require_live(settings)
    params = {
        "action": "query",
        "format": "json",
        "generator": "search",
        "gsrsearch": query,
        "gsrnamespace": "6",
        "gsrlimit": "8",
        "prop": "imageinfo",
        "iiprop": "url|size|mime|extmetadata",
        "iiurlwidth": "1280",
    }
    url = "https://commons.wikimedia.org/w/api.php?" + urlencode(params)

    def call():
        headers = {
            "User-Agent": "TMIStudio/0.1 (local documentary desk; owner-operated)",
            "Accept": "application/json",
        }
        response = transport("GET", url, headers, None, 60)
        _fail(settings, response, "Wikimedia")
        data = decode_json(response)
        files = []
        pages = ((data.get("query") or {}).get("pages") or {})
        for page in pages.values():
            info = (page.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata") or {}
            licence = _meta_value(meta, "LicenseShortName") or _meta_value(meta, "License")
            files.append(
                {
                    "title": page.get("title"),
                    "url": info.get("url"),
                    "description_url": info.get("descriptionurl"),
                    "mime": info.get("mime"),
                    "licence": licence,
                    "retrieved": True,
                    "provider": "wikimedia",
                }
            )
        return {"provider": "wikimedia", "query": query, "results": files, "retrieved": True}

    return gate.run_paid(
        provider="wikimedia",
        operation="search",
        estimate_usd=0.0,
        approval_id=approval_id,
        episode_id=episode_id,
        call=call,
    )


def kling_text_to_video(settings, gate: Gate, transport, *, prompt: str, duration: int, aspect: str, approval_id: str, episode_id: str = "") -> dict:
    _require_live(settings)
    _key(settings, "KLING_API_KEY")
    duration = int(duration)
    if duration < 3 or duration > 30:
        raise ProviderError("Kling 4.0 duration must be an integer from 3 to 30. No request was sent.")
    body = {
        "prompt": prompt,
        "settings": {"duration": duration, "resolution": "1080p", "aspect_ratio": aspect},
        "options": {"watermark_info": {"enabled": False}},
    }

    def call():
        headers = {
            "Authorization": "Bearer " + settings.key("KLING_API_KEY"),
            "Content-Type": "application/json",
        }
        response = transport(
            "POST",
            "https://api-singapore.klingai.com/text-to-video/kling-4.0",
            headers,
            json.dumps(body).encode(),
            60,
        )
        _fail(settings, response, "Kling")
        data = decode_json(response)
        task = (data.get("data") or {}) if isinstance(data, dict) else {}
        if not task.get("id"):
            raise ProviderError("Kling response had no task id. No video was invented.")
        return {"task_id": task.get("id"), "status": task.get("status"), "response": data, "file_written": False}

    return gate.run_paid(
        provider="kling",
        operation="text_to_video",
        estimate_usd=_estimate(settings, "kling"),
        approval_id=approval_id,
        episode_id=episode_id,
        call=call,
    )


def runway_text_to_video(settings, gate: Gate, transport, *, prompt: str, ratio: str, duration: int, approval_id: str, episode_id: str = "") -> dict:
    _require_live(settings)
    _key(settings, "RUNWAY_API_KEY")
    if ratio not in ("1280:720", "720:1280"):
        raise ProviderError("Runway gen4.5 text-to-video ratio must be 1280:720 or 720:1280. No request was sent.")
    duration = int(duration)
    if duration < 2 or duration > 10:
        raise ProviderError("Runway gen4.5 duration must be an integer from 2 to 10. No request was sent.")
    body = {"model": "gen4.5", "promptText": prompt, "ratio": ratio, "duration": duration}

    def call():
        headers = {
            "Authorization": "Bearer " + settings.key("RUNWAY_API_KEY"),
            "Content-Type": "application/json",
            "X-Runway-Version": "2024-11-06",
        }
        response = transport(
            "POST",
            "https://api.dev.runwayml.com/v1/text_to_video",
            headers,
            json.dumps(body).encode(),
            60,
        )
        _fail(settings, response, "Runway")
        data = decode_json(response)
        if not data.get("id"):
            raise ProviderError("Runway response had no task id. No video was invented.")
        return {"task_id": data.get("id"), "response": data, "file_written": False}

    return gate.run_paid(
        provider="runway",
        operation="text_to_video",
        estimate_usd=_estimate(settings, "runway"),
        approval_id=approval_id,
        episode_id=episode_id,
        call=call,
    )


def _first_inline(data: dict) -> str | None:
    for candidate in data.get("candidates") or []:
        content = candidate.get("content") or {}
        for part in content.get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data") or {}
            blob = inline.get("data")
            if blob:
                return blob
    return None


def _meta_value(meta: dict, name: str) -> str | None:
    node = meta.get(name) or {}
    if isinstance(node, dict):
        value = node.get("value")
        return value or None
    return None


def _write_audio_response(dest: Path, response: HttpResponse) -> int:
    content_type = (response.headers.get("content-type") or "").lower()
    if "json" in content_type or response.body[:1] in (b"{", b"["):
        try:
            data = decode_json(response)
        except ValueError:
            data = {}
        audio_b64 = data.get("audio_base64") or data.get("audio")
        if isinstance(audio_b64, str):
            raw = base64.b64decode(audio_b64)
            dest.write_bytes(raw)
            return len(raw)
        raise ProviderError("Audio JSON had no audio payload. No file was invented.")
    if not response.body:
        raise ProviderError("Audio response was empty. No file was invented.")
    dest.write_bytes(response.body)
    return len(response.body)


# ---- Ollama (local, free, no API key): fallback brain ---------------------------------
import os as _os
import re as _re
import time as _time
from urllib.parse import urlparse as _urlparse

OLLAMA_DEFAULT_URL = "http://127.0.0.1:11434"
OLLAMA_DEFAULT_MODEL = "qwen2.5:7b"
OLLAMA = "ollama"
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
_STATUS_CACHE: dict[str, tuple[float, dict]] = {}
STATUS_TTL_S = 30.0
CLOUD_KEYS = {"openai": "OPENAI_API_KEY", "gemini": "GEMINI_API_KEY",
              # chat-only providers served by tmi.llm (tmi.llm.gateway) behind the same spend gate
              "anthropic": "ANTHROPIC_API_KEY", "xai": "XAI_API_KEY", "openrouter": "OPENROUTER_API_KEY"}


def ollama_base_url(settings=None) -> str:
    """Ollama base URL; loopback only unless TMI_OLLAMA_ALLOW_REMOTE=1 is explicitly set."""
    url = (getattr(settings, "ollama_url", "") or _os.environ.get("TMI_OLLAMA_URL") or OLLAMA_DEFAULT_URL).strip().rstrip("/")
    allow_remote = bool(getattr(settings, "ollama_allow_remote", False)) or \
        _os.environ.get("TMI_OLLAMA_ALLOW_REMOTE", "").strip().lower() in ("1", "true", "yes")
    parsed = _urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ProviderError(f"Ollama URL must be http(s)://host:port, got {url!r}. No request was sent.")
    if parsed.hostname.lower() not in _LOCAL_HOSTS and not allow_remote:
        raise ProviderError("Ollama URL must be localhost (127.0.0.1). Set TMI_OLLAMA_ALLOW_REMOTE=1 to use "
                            "another host. No request was sent.")
    return url


def ollama_model(settings=None, model: str = "") -> str:
    return model or getattr(settings, "ollama_model", "") or _os.environ.get("TMI_OLLAMA_MODEL") or OLLAMA_DEFAULT_MODEL


def _parse_ollama_calls(message: dict) -> list[dict]:
    calls = []
    for i, call in enumerate(message.get("tool_calls") or []):
        fn = call.get("function") or {}
        args = fn.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args or "{}")
            except json.JSONDecodeError:
                args = None
        elif args is None:
            args = {}
        calls.append({"id": call.get("id") or str(i), "name": fn.get("name", ""), "arguments": args})
    return calls


_TOOL_JSON_FENCE = re.compile(r"^\s*(?:```(?:json)?|<tool_call>)\s*|\s*(?:```|</tool_call>)\s*$", re.I)


def recover_text_tool_calls(result: dict, tool_names) -> dict:
    """Small local models (qwen2.5) sometimes print a tool call as JSON in the reply text
    instead of a structured tool_calls entry. Turn such a reply into real calls, but only
    when the whole reply is that JSON and every name is an offered tool."""
    if result.get("calls") or not (result.get("text") or "").strip():
        return result
    names = set(tool_names or ())
    body = result["text"].strip()
    chunks = [c for c in re.split(r"</tool_call>\s*<tool_call>", body)] if "<tool_call>" in body else [body]
    calls = []
    for chunk in chunks:
        chunk = _TOOL_JSON_FENCE.sub("", chunk.strip()).strip()
        try:
            data = json.loads(chunk)
        except (json.JSONDecodeError, ValueError):
            return result
        items = data if isinstance(data, list) else [data]
        for item in items:
            if not isinstance(item, dict):
                return result
            fn = item.get("function") if isinstance(item.get("function"), dict) else item
            name = fn.get("name")
            args = fn.get("arguments", fn.get("parameters", {}))
            if isinstance(args, str):
                try:
                    args = json.loads(args or "{}")
                except json.JSONDecodeError:
                    return result
            if name not in names or not isinstance(args, dict):
                return result
            calls.append({"id": str(len(calls)), "name": name, "arguments": args})
    if calls:
        result = dict(result, calls=calls, text="")
    return result


def ollama_chat(settings, transport, *, messages: list[dict], model: str = "", tools: list[dict] | None = None,
                gate: Gate | None = None, episode_id: str = "", operation: str = "chat", timeout: float = 300) -> dict:
    """POST /api/chat (stream false) with optional OpenAI-style tool schemas. Always $0, no approval."""
    url = ollama_base_url(settings) + "/api/chat"
    model = ollama_model(settings, model)
    body: dict = {"model": model, "messages": messages, "stream": False}
    if tools:
        body["tools"] = tools

    def call():
        response = transport("POST", url, {"Content-Type": "application/json"},
                             json.dumps(body, ensure_ascii=False).encode(), timeout)
        _fail(settings, response, "Ollama")
        data = decode_json(response)
        message = data.get("message")
        if not isinstance(message, dict):
            raise ProviderError("Ollama body had no message. Nothing was filled in.")
        return {"text": message.get("content") or "", "calls": _parse_ollama_calls(message),
                "raw_message": message, "model": data.get("model", model), "actual_usd": 0.0,
                "usage": {k: data[k] for k in ("prompt_eval_count", "eval_count") if k in data}}

    if gate is not None:
        return gate.run_free(provider=OLLAMA, operation=operation, episode_id=episode_id, call=call)
    return call()


def _probe_transport(method, url, headers, body, timeout):
    """Direct (proxy-free) loopback request for the status probe."""
    import urllib.error
    import urllib.request

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with opener.open(request, timeout=timeout) as response:
            return HttpResponse(response.status, {}, response.read())
    except urllib.error.HTTPError as exc:
        return HttpResponse(exc.code, {}, exc.read())


def ollama_list_model_info(settings=None, transport=None, timeout: float = 1.0) -> list[dict]:
    """[{name, capabilities (list or None)}] from /api/tags; newer Ollama reports capabilities here too."""
    response = (transport or _probe_transport)("GET", ollama_base_url(settings) + "/api/tags", {}, None, timeout)
    if response.status >= 400:
        raise ProviderError(f"Ollama /api/tags HTTP {response.status}")
    data = decode_json(response)
    out = []
    for item in data.get("models") or []:
        if isinstance(item, dict):
            caps = item.get("capabilities")
            out.append({"name": item.get("name") or item.get("model"),
                        "capabilities": [str(c).lower() for c in caps] if isinstance(caps, list) else None})
    return out


def ollama_list_models(settings=None, transport=None, timeout: float = 1.0) -> list[str]:
    return [item["name"] for item in ollama_list_model_info(settings, transport, timeout)]


_CAPS_CACHE: dict[tuple[str, str], list[str] | None] = {}


def ollama_model_capabilities(settings=None, model: str = "", transport=None, timeout: float = 2.0) -> list[str] | None:
    """Capabilities from POST /api/show (e.g. ["completion", "tools", "vision"]).

    Returns None when Ollama is unreachable, the model is unknown, or this Ollama
    version does not report capabilities, so callers can fall back to name matching.
    """
    name = ollama_model(settings, model)
    try:
        base = ollama_base_url(settings)
    except ProviderError:
        return None
    key = (base, name)
    if transport is None and key in _CAPS_CACHE:
        return _CAPS_CACHE[key]
    caps = None
    try:
        response = (transport or _probe_transport)("POST", base + "/api/show", {"Content-Type": "application/json"},
                                                   json.dumps({"model": name}).encode(), timeout)
        if response.status < 400:
            raw = decode_json(response).get("capabilities")
            if isinstance(raw, list):
                caps = [str(c).lower() for c in raw]
    except Exception:  # noqa: BLE001 - probe only
        return None
    if transport is None and caps is not None:
        _CAPS_CACHE[key] = caps
    return caps


def ollama_status(settings=None, transport=None, *, refresh: bool = False) -> dict:
    """{running, models, url, model, model_installed, detail}; cached ~30s, 1s timeout."""
    model = ollama_model(settings)
    try:
        url = ollama_base_url(settings)
    except ProviderError as exc:
        return {"running": False, "models": [], "url": "", "model": model, "model_installed": False,
                "detail": str(exc)}
    cache_key = url + "|" + (str(id(transport)) if transport else "")
    now = _time.monotonic()
    cached = _STATUS_CACHE.get(cache_key)
    if cached and not refresh and now - cached[0] < STATUS_TTL_S:
        status = dict(cached[1])
    else:
        try:
            models = ollama_list_models(settings, transport)
            status = {"running": True, "models": models, "detail": f"Ollama is running with {len(models)} model(s)."}
        except Exception as exc:  # noqa: BLE001 - any failure means "not reachable"
            status = {"running": False, "models": [],
                      "detail": f"Ollama is not reachable at {url} ({type(exc).__name__})."}
        _STATUS_CACHE[cache_key] = (now, dict(status))
    status.update(url=url, model=model, model_installed=any(
        m == model or m == model + ":latest" for m in status["models"]))
    return status


def ollama_available(settings=None, transport=None) -> bool:
    return bool(ollama_status(settings, transport)["running"])


def cloud_key_set(settings, provider: str) -> bool:
    name = CLOUD_KEYS.get(provider)
    return bool(name and settings is not None and settings.key_set(name))


def any_cloud_key(settings) -> bool:
    return any(cloud_key_set(settings, p) for p in CLOUD_KEYS)


def fallback_enabled(settings) -> bool:
    return bool(getattr(settings, "ollama_fallback", True))


def use_ollama_directly(settings, provider: str) -> bool:
    """No cloud key for this provider (nor any other) and fallback is on."""
    return provider == OLLAMA or (fallback_enabled(settings) and not cloud_key_set(settings, provider))


def fallback_reason(exc: BaseException) -> str | None:
    """Why a failed cloud call may fall back to Ollama, or None (e.g. HTTP 400 from our own request)."""
    if isinstance(exc, MissingCredential):
        return "no key"
    if isinstance(exc, (TimeoutError,)) or "timed out" in str(exc).lower():
        return "timeout"
    if isinstance(exc, ProviderError):
        match = _re.search(r"HTTP (\d{3})", str(exc))
        if match:
            code = int(match.group(1))
            if code in (401, 403):
                return "bad key"
            if code == 429:
                return "quota/rate limit"
            if code >= 500:
                return f"server error {code}"
        return None
    if isinstance(exc, OSError):  # URLError, ConnectionError, socket errors
        return "network error"
    return None


def fallback_notice(provider: str, reason: str) -> str:
    name = {"openai": "OpenAI", "gemini": "Gemini", "anthropic": "Anthropic", "xai": "xAI",
            "openrouter": "OpenRouter"}.get(provider, provider)
    if reason == "no key":
        return f"No {name} key configured — answered with local Ollama."
    return f"{name} failed ({reason}) — answered with local Ollama."


def llm_text(settings, gate: Gate, transport, *, provider: str, prompt: str, model: str = "",
             approval_id: str = "", episode_id: str = "", operation: str = "chat") -> dict:
    """Cloud first (normal gate), Ollama fallback ($0) on missing key / 401 / 403 / 429 / 5xx / network."""
    if provider != OLLAMA and not (fallback_enabled(settings) and not cloud_key_set(settings, provider)):
        try:
            if provider == "gemini":
                return gemini_text(settings, gate, transport, prompt=prompt, model=model,
                                   approval_id=approval_id, episode_id=episode_id, operation=operation)
            return openai_chat(settings, gate, transport, messages=[{"role": "user", "content": prompt}],
                               model=model, approval_id=approval_id, episode_id=episode_id,
                               operation=operation)
        except Exception as exc:  # noqa: BLE001
            reason = fallback_reason(exc)
            if not reason or not fallback_enabled(settings):
                raise
            notice = fallback_notice(provider, reason)
    else:
        notice = "" if provider == OLLAMA else fallback_notice(provider, "no key")
    result = ollama_chat(settings, transport, messages=[{"role": "user", "content": prompt}],
                         gate=gate, episode_id=episode_id, operation=operation)
    result["fallback_notice"] = notice
    result["provider"] = OLLAMA
    return result


# ---- Streaming variants (token callbacks). Non-stream functions above stay unchanged. ----

def _stream_transport(transport):
    from tmi.streaming import urllib_stream_transport
    return transport or urllib_stream_transport


def openai_chat_stream(settings, gate: Gate, stream_transport, *, messages: list[dict], model: str,
                       approval_id: str, on_token, episode_id: str = "", operation: str = "chat") -> dict:
    """Streams chat completions (SSE). Same gate + ledger as openai_chat."""
    from tmi.streaming import openai_stream

    _require_live(settings)
    _key(settings, "OPENAI_API_KEY")
    model = model or PROVIDERS["openai_chat"]["model"]
    prompt = "\n".join(str(item.get("content", "")) for item in messages)
    estimate = openai_estimate_usd(rough_tokens(prompt), 400)
    body = {"model": model, "messages": messages, "stream": True, "stream_options": {"include_usage": True}}

    def call():
        headers = {"Authorization": "Bearer " + settings.key("OPENAI_API_KEY"), "Content-Type": "application/json"}
        response = _stream_transport(stream_transport)("POST", "https://api.openai.com/v1/chat/completions",
                                                       headers, json.dumps(body).encode(), 120)
        result = openai_stream(settings, response, on_token)
        usage = result["usage"]
        actual = None
        if "prompt_tokens" in usage and "completion_tokens" in usage:
            actual = openai_estimate_usd(int(usage["prompt_tokens"]), int(usage["completion_tokens"]))
        return {**result, "model": model, "actual_usd": actual}

    return gate.run_paid(provider="openai", operation=operation, estimate_usd=estimate, approval_id=approval_id,
                         episode_id=episode_id, call=call)


def gemini_text_stream(settings, gate: Gate, stream_transport, *, prompt: str, model: str, approval_id: str,
                       on_token, episode_id: str = "", operation: str = "chat") -> dict:
    """Streams streamGenerateContent?alt=sse. Same gate + ledger as gemini_text."""
    from tmi.streaming import gemini_stream

    _require_live(settings)
    _key(settings, "GEMINI_API_KEY")
    model = model or PROVIDERS["gemini_chat"]["model"]
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent?alt=sse"
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}

    def call():
        headers = {"x-goog-api-key": settings.key("GEMINI_API_KEY"), "Content-Type": "application/json"}
        response = _stream_transport(stream_transport)("POST", url, headers, json.dumps(body).encode(), 120)
        result = gemini_stream(settings, response, on_token)
        if not result["text"]:
            raise ProviderError("Gemini returned no text parts. Nothing was filled in.")
        return {**result, "model": model}

    return gate.run_paid(provider="gemini", operation=operation, estimate_usd=_estimate(settings, "gemini_chat"),
                         approval_id=approval_id, episode_id=episode_id, call=call)


def ollama_chat_stream(settings, stream_transport, *, messages: list[dict], on_token, model: str = "",
                       tools: list[dict] | None = None, gate: Gate | None = None, episode_id: str = "",
                       operation: str = "chat", timeout: float = 300) -> dict:
    """POST /api/chat with stream true (NDJSON). Always $0."""
    from tmi.streaming import ollama_stream

    url = ollama_base_url(settings) + "/api/chat"
    model = ollama_model(settings, model)
    body: dict = {"model": model, "messages": messages, "stream": True}
    if tools:
        body["tools"] = tools

    def call():
        response = _stream_transport(stream_transport)("POST", url, {"Content-Type": "application/json"},
                                                       json.dumps(body, ensure_ascii=False).encode(), timeout)
        result = ollama_stream(settings, response, on_token)
        result["model"] = result.get("model") or model
        return result

    if gate is not None:
        return gate.run_free(provider=OLLAMA, operation=operation, episode_id=episode_id, call=call)
    return call()


def llm_text_stream(settings, gate: Gate, stream_transport, *, provider: str, prompt: str, on_token,
                    model: str = "", approval_id: str = "", episode_id: str = "", operation: str = "chat") -> dict:
    """Streaming llm_text: falls back to Ollama only if the cloud stream failed before any token."""
    emitted = []

    def tap(chunk):
        emitted.append(chunk)
        on_token(chunk)

    notice = ""
    if provider != OLLAMA and not (fallback_enabled(settings) and not cloud_key_set(settings, provider)):
        try:
            if provider == "gemini":
                return gemini_text_stream(settings, gate, stream_transport, prompt=prompt, model=model,
                                          approval_id=approval_id, on_token=tap, episode_id=episode_id,
                                          operation=operation)
            return openai_chat_stream(settings, gate, stream_transport, messages=[{"role": "user", "content": prompt}],
                                      model=model, approval_id=approval_id, on_token=tap, episode_id=episode_id,
                                      operation=operation)
        except Exception as exc:  # noqa: BLE001
            reason = fallback_reason(exc)
            if emitted or not reason or not fallback_enabled(settings):
                raise
            notice = fallback_notice(provider, reason)
    elif provider != OLLAMA:
        notice = fallback_notice(provider, "no key")
    result = ollama_chat_stream(settings, stream_transport, messages=[{"role": "user", "content": prompt}],
                                on_token=on_token, gate=gate, episode_id=episode_id, operation=operation)
    result["fallback_notice"] = notice
    result["provider"] = OLLAMA
    return result

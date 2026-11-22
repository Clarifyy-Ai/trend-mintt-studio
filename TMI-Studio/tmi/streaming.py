"""Token streaming for chat providers (OpenAI SSE, Gemini SSE, Ollama NDJSON).

A *stream transport* is ``transport(method, url, headers, body, timeout) -> StreamResponse``.
``StreamResponse.lines`` yields raw lines (bytes) as they arrive; on HTTP >= 400 ``body``
holds the error payload and ``lines`` is empty. Tests pass fake stream transports.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Iterable, Iterator

from tmi.errors import ProviderError
from tmi.redact import redact


@dataclass
class StreamResponse:
    status: int
    headers: dict
    lines: Iterable[bytes] = field(default_factory=list)
    body: bytes = b""


class StreamInterrupted(ProviderError):
    """The stream broke after at least one token was delivered. ``partial`` keeps the text so far."""

    def __init__(self, message: str, partial: str = ""):
        super().__init__(message)
        self.partial = partial


class RunCancelled(Exception):
    """The owner pressed Stop while tokens were streaming."""


def urllib_stream_transport(method: str, url: str, headers: dict, body: bytes | None,
                            timeout: float) -> StreamResponse:
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        response = urllib.request.urlopen(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        return StreamResponse(exc.code, {k.lower(): v for k, v in exc.headers.items()}, [], exc.read())

    def lines() -> Iterator[bytes]:
        try:
            for line in response:
                yield line
        finally:
            response.close()

    return StreamResponse(response.status, {k.lower(): v for k, v in response.headers.items()}, lines())


class StreamRedactor:
    """Redacts secrets on the accumulated buffer, holding back a short tail so a secret
    split across chunks is never emitted in pieces."""

    def __init__(self, secrets: list[str] | None = None, holdback: int = 64):
        self.secrets = [s for s in (secrets or []) if s]
        self.holdback = max([holdback] + [len(s) + 8 for s in self.secrets])
        self.raw = ""
        self.sent = ""

    def _emit(self, upto_end: bool) -> str:
        clean = redact(self.raw, self.secrets)
        limit = len(clean) if upto_end else max(0, len(clean) - self.holdback)
        if not clean.startswith(self.sent):  # earlier output would change: never re-send
            return ""
        out = clean[len(self.sent):limit] if limit > len(self.sent) else ""
        self.sent += out
        return out

    def feed(self, chunk: str) -> str:
        self.raw += chunk
        return self._emit(False)

    def flush(self) -> str:
        return self._emit(True)


def _sse_payloads(lines: Iterable[bytes]) -> Iterator[str]:
    for raw in lines:
        line = raw.decode("utf-8", errors="replace").strip() if isinstance(raw, bytes) else str(raw).strip()
        if line.startswith("data:"):
            yield line[5:].strip()


def _consume(label: str, payloads: Iterator, handle: Callable, text: list[str]) -> None:
    """Drive the payload iterator; a failure after the first token becomes StreamInterrupted."""
    try:
        for payload in payloads:
            handle(payload)
    except (RunCancelled, StreamInterrupted):
        raise
    except Exception as exc:  # noqa: BLE001
        if text:
            raise StreamInterrupted(f"{label} stream interrupted: {type(exc).__name__}: {exc}",
                                    "".join(text)) from exc
        raise


def _check(settings, response: StreamResponse, label: str) -> None:
    if response.status >= 400:
        snippet = (response.body or b"")[:400].decode("utf-8", errors="replace")
        secrets = settings.secret_values() if settings is not None else []
        raise ProviderError(redact(f"{label} HTTP {response.status}: {snippet}", secrets))


def openai_stream(settings, response: StreamResponse, on_token: Callable[[str], None]) -> dict:
    _check(settings, response, "OpenAI")
    text: list[str] = []
    calls: dict[int, dict] = {}
    usage: dict = {}

    def handle(payload: str) -> None:
        if payload == "[DONE]":
            return
        data = json.loads(payload)
        if data.get("error"):
            raise ProviderError(f"OpenAI stream error: {data['error']}")
        if data.get("usage"):
            usage.update(data["usage"])
        for choice in data.get("choices") or []:
            delta = choice.get("delta") or {}
            if delta.get("content"):
                text.append(delta["content"])
                on_token(delta["content"])
            for tc in delta.get("tool_calls") or []:
                slot = calls.setdefault(int(tc.get("index", 0)), {"id": "", "name": "", "args": ""})
                slot["id"] = tc.get("id") or slot["id"]
                fn = tc.get("function") or {}
                slot["name"] += fn.get("name") or ""
                slot["args"] += fn.get("arguments") or ""

    _consume("OpenAI", _sse_payloads(response.lines), handle, text)
    parsed = []
    for _, slot in sorted(calls.items()):
        try:
            args = json.loads(slot["args"] or "{}")
        except json.JSONDecodeError:
            args = None
        parsed.append({"id": slot["id"], "name": slot["name"], "arguments": args})
    return {"text": "".join(text), "calls": parsed, "usage": usage}


def gemini_stream(settings, response: StreamResponse, on_token: Callable[[str], None]) -> dict:
    _check(settings, response, "Gemini")
    text: list[str] = []
    calls: list[dict] = []
    usage: dict = {}

    def handle(payload: str) -> None:
        data = json.loads(payload)
        if data.get("error"):
            raise ProviderError(f"Gemini stream error: {data['error']}")
        if data.get("usageMetadata"):
            usage.update(data["usageMetadata"])
        for candidate in data.get("candidates") or []:
            for part in (candidate.get("content") or {}).get("parts") or []:
                if part.get("text"):
                    text.append(part["text"])
                    on_token(part["text"])
                if "functionCall" in part:
                    fc = part["functionCall"]
                    calls.append({"id": str(len(calls)), "name": fc.get("name", ""), "arguments": fc.get("args", {})})

    _consume("Gemini", _sse_payloads(response.lines), handle, text)
    return {"text": "".join(text), "calls": calls, "usage": usage}


def ollama_stream(settings, response: StreamResponse, on_token: Callable[[str], None]) -> dict:
    from tmi.providers import _parse_ollama_calls

    _check(settings, response, "Ollama")
    text: list[str] = []
    calls: list[dict] = []
    meta: dict = {}

    def payloads():
        for raw in response.lines:
            line = raw.decode("utf-8", errors="replace").strip() if isinstance(raw, bytes) else str(raw).strip()
            if line:
                yield line

    def handle(line: str) -> None:
        data = json.loads(line)
        if data.get("error"):
            raise ProviderError(f"Ollama stream error: {data['error']}")
        message = data.get("message") or {}
        if message.get("content"):
            text.append(message["content"])
            on_token(message["content"])
        calls.extend(_parse_ollama_calls(message))
        if data.get("done"):
            meta.update({k: data[k] for k in ("prompt_eval_count", "eval_count", "model") if k in data})

    _consume("Ollama", payloads(), handle, text)
    for i, call in enumerate(calls):
        call["id"] = str(i)
    return {"text": "".join(text), "calls": calls, "model": meta.pop("model", ""), "usage": meta,
            "actual_usd": 0.0}

"""Provider-neutral request/response types for tmi.llm.

Messages use the OpenAI-style shape everywhere inside TMI:
  {"role": "system"|"user"|"assistant"|"tool", "content": str | list,
   "tool_calls": [{"id", "name", "arguments": dict}],   # assistant only
   "tool_call_id": str}                                 # tool only
Image parts in ``content`` lists ({"type": "image_url", ...} or {"type": "image"}) mark a vision need.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator

from tmi.errors import ProviderError


@dataclass
class ChatRequest:
    messages: list[dict]
    tools: list[dict] = field(default_factory=list)  # {"name", "description", "parameters": JSON schema}
    temperature: float | None = None
    max_tokens: int | None = None
    stream: bool = False
    model: str = ""  # empty = adapter/router default
    tool_choice: str = "auto"  # "auto" | "none" | "required"


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict

    def as_dict(self) -> dict:
        return {"id": self.id, "name": self.name, "arguments": self.arguments}


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0


@dataclass
class ChatResponse:
    text: str
    tool_calls: list[ToolCall]
    usage: Usage
    finish_reason: str
    provider: str
    model: str
    cost_usd: float | None = None
    fallbacks: list[str] = field(default_factory=list)  # disclosed fallback notices

    def legacy(self) -> dict:
        """Shape used by agent_runtime._provider_step today: {text, calls, usage}."""
        return {"text": self.text, "calls": [c.as_dict() for c in self.tool_calls],
                "usage": {"prompt_tokens": self.usage.input_tokens,
                          "completion_tokens": self.usage.output_tokens}}


@dataclass
class StreamDelta:
    """kind: text | tool_call | usage | done. Tool-call deltas carry an index and an
    ``arguments`` JSON fragment (concatenated per index during assembly)."""
    kind: str
    text: str = ""
    index: int = 0
    id: str = ""
    name: str = ""
    arguments: str = ""
    usage: Usage | None = None
    finish_reason: str = ""


class LLMError(ProviderError):
    def __init__(self, message: str, *, provider: str = "", status: int = 0, retryable: bool = False):
        super().__init__(message)
        self.provider = provider
        self.status = status
        self.retryable = retryable


def parse_arguments(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return {"_raw": str(raw)}
    return value if isinstance(value, dict) else {"_value": value}


def assemble(deltas: Iterable[StreamDelta], *, provider: str, model: str,
             on_token=None) -> ChatResponse:
    text: list[str] = []
    calls: dict[int, dict] = {}
    usage = Usage()
    finish = ""
    for delta in deltas:
        if delta.kind == "text" and delta.text:
            text.append(delta.text)
            if on_token:
                on_token(delta.text)
        elif delta.kind == "tool_call":
            slot = calls.setdefault(delta.index, {"id": "", "name": "", "args": []})
            slot["id"] = delta.id or slot["id"]
            slot["name"] = delta.name or slot["name"]
            if delta.arguments:
                slot["args"].append(delta.arguments)
        elif delta.kind == "usage" and delta.usage:
            usage = Usage(delta.usage.input_tokens or usage.input_tokens,
                          delta.usage.output_tokens or usage.output_tokens,
                          delta.usage.cached_tokens or usage.cached_tokens)
        if delta.finish_reason:
            finish = delta.finish_reason
    tool_calls = [ToolCall(slot["id"] or f"call_{i}", slot["name"], parse_arguments("".join(slot["args"])))
                  for i, slot in sorted(calls.items())]
    if tool_calls and finish in ("", "stop"):
        finish = "tool_calls"
    return ChatResponse("".join(text), tool_calls, usage, finish or "stop", provider, model)


def iter_lines_text(lines: Iterable[bytes]) -> Iterator[str]:
    for line in lines:
        if isinstance(line, bytes):
            line = line.decode("utf-8", "replace")
        line = line.strip()
        if line:
            yield line


def sse_data(lines: Iterable[bytes]) -> Iterator[dict]:
    for line in iter_lines_text(lines):
        if not line.startswith("data:"):
            continue
        payload = line[5:].strip()
        if payload == "[DONE]":
            return
        try:
            yield json.loads(payload)
        except json.JSONDecodeError:
            continue

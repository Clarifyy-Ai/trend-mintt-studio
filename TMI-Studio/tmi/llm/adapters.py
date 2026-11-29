"""Provider adapters. Each one only builds requests and parses responses; all I/O goes
through an injected transport with tmi.http_client's signature
``(method, url, headers, body, timeout) -> HttpResponse`` (or a StreamResponse with
``lines`` for streaming), so the existing mock/live spend gate can wrap it.

Keys come from a passed mapping (or any object with ``.key(name)`` such as Settings);
adapters never read the environment.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Iterator, Mapping

from tmi.redact import redact
from tmi.llm.types import (ChatRequest, ChatResponse, LLMError, StreamDelta, ToolCall, Usage,
                           assemble, iter_lines_text, parse_arguments, sse_data)

Transport = Callable[..., Any]


def get_key(keys: Any, name: str) -> str:
    if not name or keys is None:
        return ""
    if hasattr(keys, "key"):
        return keys.key(name) or ""
    if isinstance(keys, Mapping):
        return keys.get(name, "") or ""
    return ""


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return "" if content is None else str(content)


class Adapter:
    name = ""
    key_name = ""
    default_model = ""
    timeout = 60.0

    def __init__(self, keys: Any = None, *, base_url: str = "", timeout: float | None = None):
        self.keys = keys
        self.base_url = (base_url or self.default_base_url()).rstrip("/")
        if timeout:
            self.timeout = timeout

    def default_base_url(self) -> str:
        return ""

    @property
    def key(self) -> str:
        return get_key(self.keys, self.key_name)

    def available(self) -> bool:
        return not self.key_name or bool(self.key)

    # --- implemented per provider ---
    def build(self, request: ChatRequest, model: str) -> tuple[str, str, dict, dict]:
        raise NotImplementedError

    def parse(self, data: dict, model: str) -> ChatResponse:
        raise NotImplementedError

    def parse_stream(self, lines) -> Iterator[StreamDelta]:
        raise NotImplementedError

    def stream_target(self, url: str, body: dict) -> tuple[str, dict]:
        return url, {**body, "stream": True}

    # --- shared I/O ---
    def _secrets(self) -> list[str]:
        return [self.key] if self.key else []

    def _error(self, status: int, body: bytes | str) -> LLMError:
        text = body.decode("utf-8", "replace") if isinstance(body, bytes) else str(body or "")
        try:
            data = json.loads(text)
            err = data.get("error", data) if isinstance(data, dict) else data
            text = err.get("message", text) if isinstance(err, dict) else str(err)
        except (json.JSONDecodeError, AttributeError):
            pass
        retryable = status == 429 or status >= 500 or status == 0
        return LLMError(redact(f"{self.name} HTTP {status}: {text[:300]}", self._secrets()),
                        provider=self.name, status=status, retryable=retryable)

    def _send(self, transport: Transport, request: ChatRequest, model: str, stream: bool):
        if self.key_name and not self.key:
            raise LLMError(f"{self.name}: no API key set ({self.key_name})", provider=self.name)
        method, url, headers, body = self.build(request, model)
        if stream:
            url, body = self.stream_target(url, body)
        try:
            return transport(method, url, headers, json.dumps(body).encode("utf-8"), self.timeout)
        except LLMError:
            raise
        except Exception as exc:  # timeouts, connection refused, gate refusals
            raise LLMError(redact(f"{self.name} request failed: {exc}", self._secrets()),
                           provider=self.name, retryable=True) from exc

    def complete(self, transport: Transport, request: ChatRequest, model: str = "") -> ChatResponse:
        model = model or request.model or self.default_model
        response = self._send(transport, request, model, stream=False)
        if response.status >= 400:
            raise self._error(response.status, response.body)
        try:
            data = json.loads(response.body.decode("utf-8")) if response.body else {}
            return self.parse(data, model)
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise LLMError(redact(f"{self.name}: unreadable response ({exc})", self._secrets()),
                           provider=self.name, status=response.status) from exc

    def stream(self, transport: Transport, request: ChatRequest, model: str = "") -> Iterator[StreamDelta]:
        model = model or request.model or self.default_model
        response = self._send(transport, request, model, stream=True)
        if response.status >= 400:
            raise self._error(response.status, getattr(response, "body", b""))
        return self.parse_stream(getattr(response, "lines", []))

    def complete_stream(self, transport: Transport, request: ChatRequest, model: str = "",
                        on_token=None) -> ChatResponse:
        model = model or request.model or self.default_model
        return assemble(self.stream(transport, request, model), provider=self.name, model=model,
                        on_token=on_token)


# ---------------------------------------------------------------- OpenAI-compatible
class OpenAIAdapter(Adapter):
    name = "openai"
    key_name = "OPENAI_API_KEY"
    default_model = "gpt-5-nano"
    max_tokens_field = "max_completion_tokens"

    def default_base_url(self) -> str:
        return "https://api.openai.com/v1"

    def headers(self) -> dict:
        return {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"}

    @staticmethod
    def convert_messages(messages: list[dict]) -> list[dict]:
        out = []
        for msg in messages:
            item = {k: v for k, v in msg.items() if k in ("role", "content", "tool_call_id", "name")}
            if msg.get("tool_calls"):
                item["tool_calls"] = [{"id": c["id"], "type": "function", "function": {
                    "name": c["name"], "arguments": json.dumps(c.get("arguments") or {})}}
                    for c in msg["tool_calls"]]
                item.setdefault("content", None)
            out.append(item)
        return out

    def build(self, request, model):
        body: dict = {"model": model, "messages": self.convert_messages(request.messages)}
        if request.tools:
            body["tools"] = [{"type": "function", "function": {
                "name": t["name"], "description": t.get("description", ""),
                "parameters": t.get("parameters") or {"type": "object", "properties": {}}}}
                for t in request.tools]
            body["tool_choice"] = request.tool_choice
        if request.temperature is not None:
            body["temperature"] = request.temperature
        if request.max_tokens:
            body[self.max_tokens_field] = request.max_tokens
        return "POST", self.base_url + "/chat/completions", self.headers(), body

    def stream_target(self, url, body):
        return url, {**body, "stream": True, "stream_options": {"include_usage": True}}

    def parse(self, data, model):
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        calls = [ToolCall(c.get("id", ""), c["function"]["name"],
                          parse_arguments(c["function"].get("arguments")))
                 for c in message.get("tool_calls") or []]
        usage = data.get("usage") or {}
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
        return ChatResponse(_text_of(message.get("content")), calls,
                            Usage(int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0)),
                                  int(cached or 0)),
                            choice.get("finish_reason") or ("tool_calls" if calls else "stop"),
                            self.name, data.get("model") or model)

    def parse_stream(self, lines):
        for chunk in sse_data(lines):
            if chunk.get("usage"):
                u = chunk["usage"]
                yield StreamDelta("usage", usage=Usage(int(u.get("prompt_tokens", 0)),
                                                       int(u.get("completion_tokens", 0))))
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                if delta.get("content"):
                    yield StreamDelta("text", text=delta["content"])
                for tc in delta.get("tool_calls") or []:
                    fn = tc.get("function") or {}
                    yield StreamDelta("tool_call", index=int(tc.get("index", 0)), id=tc.get("id") or "",
                                      name=fn.get("name") or "", arguments=fn.get("arguments") or "")
                if choice.get("finish_reason"):
                    yield StreamDelta("done", finish_reason=choice["finish_reason"])


class XAIAdapter(OpenAIAdapter):
    name = "xai"
    key_name = "XAI_API_KEY"
    default_model = "grok-4-fast"
    max_tokens_field = "max_tokens"

    def default_base_url(self):
        return "https://api.x.ai/v1"


class OpenRouterAdapter(OpenAIAdapter):
    name = "openrouter"
    key_name = "OPENROUTER_API_KEY"
    default_model = "openrouter/auto"
    max_tokens_field = "max_tokens"

    def default_base_url(self):
        return "https://openrouter.ai/api/v1"

    def headers(self):
        return {**super().headers(), "X-Title": "TMI Studio"}


# ---------------------------------------------------------------- Anthropic
class AnthropicAdapter(Adapter):
    name = "anthropic"
    key_name = "ANTHROPIC_API_KEY"
    default_model = "claude-haiku-4-5"
    version = "2023-06-01"

    def default_base_url(self):
        return "https://api.anthropic.com/v1"

    @staticmethod
    def convert(messages: list[dict]) -> tuple[str, list[dict]]:
        system: list[str] = []
        out: list[dict] = []
        for msg in messages:
            role = msg.get("role")
            if role == "system":
                system.append(_text_of(msg.get("content")))
                continue
            if role == "tool":
                block = {"type": "tool_result", "tool_use_id": msg.get("tool_call_id", ""),
                         "content": _text_of(msg.get("content"))}
                last = out[-1] if out else None
                if last and last["role"] == "user" and isinstance(last["content"], list) \
                        and all(b.get("type") == "tool_result" for b in last["content"]):
                    last["content"].append(block)
                else:
                    out.append({"role": "user", "content": [block]})
                continue
            if role == "assistant" and msg.get("tool_calls"):
                blocks = []
                if _text_of(msg.get("content")):
                    blocks.append({"type": "text", "text": _text_of(msg.get("content"))})
                blocks += [{"type": "tool_use", "id": c["id"], "name": c["name"],
                            "input": c.get("arguments") or {}} for c in msg["tool_calls"]]
                out.append({"role": "assistant", "content": blocks})
                continue
            content = msg.get("content")
            out.append({"role": "assistant" if role == "assistant" else "user",
                        "content": content if isinstance(content, list) else _text_of(content)})
        return "\n\n".join(s for s in system if s), out

    def build(self, request, model):
        system, messages = self.convert(request.messages)
        body: dict = {"model": model, "messages": messages, "max_tokens": request.max_tokens or 1024}
        if system:
            body["system"] = system
        if request.temperature is not None:
            body["temperature"] = request.temperature
        if request.tools and request.tool_choice != "none":
            body["tools"] = [{"name": t["name"], "description": t.get("description", ""),
                              "input_schema": t.get("parameters") or {"type": "object", "properties": {}}}
                             for t in request.tools]
            if request.tool_choice == "required":
                body["tool_choice"] = {"type": "any"}
        headers = {"x-api-key": self.key, "anthropic-version": self.version,
                   "content-type": "application/json"}
        return "POST", self.base_url + "/messages", headers, body

    _FINISH = {"end_turn": "stop", "tool_use": "tool_calls", "max_tokens": "length",
               "stop_sequence": "stop"}

    def parse(self, data, model):
        text, calls = [], []
        for block in data.get("content") or []:
            if block.get("type") == "text":
                text.append(block.get("text", ""))
            elif block.get("type") == "tool_use":
                calls.append(ToolCall(block.get("id", ""), block["name"], parse_arguments(block.get("input"))))
        u = data.get("usage") or {}
        return ChatResponse("".join(text), calls,
                            Usage(int(u.get("input_tokens", 0)), int(u.get("output_tokens", 0)),
                                  int(u.get("cache_read_input_tokens", 0) or 0)),
                            self._FINISH.get(data.get("stop_reason"), data.get("stop_reason") or "stop"),
                            self.name, data.get("model") or model)

    def parse_stream(self, lines):
        for event in sse_data(lines):
            kind = event.get("type")
            if kind == "message_start":
                u = (event.get("message") or {}).get("usage") or {}
                yield StreamDelta("usage", usage=Usage(int(u.get("input_tokens", 0)),
                                                       int(u.get("output_tokens", 0))))
            elif kind == "content_block_start":
                block = event.get("content_block") or {}
                if block.get("type") == "tool_use":
                    yield StreamDelta("tool_call", index=int(event.get("index", 0)),
                                      id=block.get("id", ""), name=block.get("name", ""))
                elif block.get("text"):
                    yield StreamDelta("text", text=block["text"])
            elif kind == "content_block_delta":
                d = event.get("delta") or {}
                if d.get("type") == "text_delta":
                    yield StreamDelta("text", text=d.get("text", ""))
                elif d.get("type") == "input_json_delta":
                    yield StreamDelta("tool_call", index=int(event.get("index", 0)),
                                      arguments=d.get("partial_json", ""))
            elif kind == "message_delta":
                u = event.get("usage") or {}
                if u:
                    yield StreamDelta("usage", usage=Usage(0, int(u.get("output_tokens", 0))))
                reason = (event.get("delta") or {}).get("stop_reason")
                if reason:
                    yield StreamDelta("done", finish_reason=self._FINISH.get(reason, reason))
            elif kind == "error":
                err = event.get("error") or {}
                raise LLMError(redact(f"anthropic stream error: {err.get('message', '')}", self._secrets()),
                               provider=self.name, retryable=err.get("type") == "overloaded_error")


# ---------------------------------------------------------------- Gemini
class GeminiAdapter(Adapter):
    name = "gemini"
    key_name = "GEMINI_API_KEY"
    default_model = "gemini-3.8-flash"

    def default_base_url(self):
        return "https://generativelanguage.googleapis.com/v1beta"

    @staticmethod
    def convert(messages: list[dict]) -> tuple[str, list[dict]]:
        system, contents = [], []
        names: dict[str, str] = {}
        for msg in messages:
            role = msg.get("role")
            text = _text_of(msg.get("content"))
            if role == "system":
                system.append(text)
            elif role == "tool":
                name = names.get(msg.get("tool_call_id", ""), msg.get("name", "tool"))
                contents.append({"role": "user", "parts": [{"functionResponse": {
                    "name": name, "response": {"content": text}}}]})
            elif role == "assistant":
                parts = [{"text": text}] if text else []
                for c in msg.get("tool_calls") or []:
                    names[c["id"]] = c["name"]
                    parts.append({"functionCall": {"name": c["name"], "args": c.get("arguments") or {}}})
                contents.append({"role": "model", "parts": parts or [{"text": ""}]})
            else:
                contents.append({"role": "user", "parts": [{"text": text}]})
        return "\n\n".join(s for s in system if s), contents

    def build(self, request, model):
        system, contents = self.convert(request.messages)
        body: dict = {"contents": contents}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        config = {}
        if request.temperature is not None:
            config["temperature"] = request.temperature
        if request.max_tokens:
            config["maxOutputTokens"] = request.max_tokens
        if config:
            body["generationConfig"] = config
        if request.tools and request.tool_choice != "none":
            body["tools"] = [{"functionDeclarations": [
                {"name": t["name"], "description": t.get("description", ""),
                 "parameters": t.get("parameters") or {"type": "object", "properties": {}}}
                for t in request.tools]}]
            if request.tool_choice == "required":
                body["toolConfig"] = {"functionCallingConfig": {"mode": "ANY"}}
        headers = {"x-goog-api-key": self.key, "Content-Type": "application/json"}
        return "POST", f"{self.base_url}/models/{model}:generateContent", headers, body

    def stream_target(self, url, body):
        return url.replace(":generateContent", ":streamGenerateContent") + "?alt=sse", body

    _FINISH = {"STOP": "stop", "MAX_TOKENS": "length", "SAFETY": "content_filter"}

    def _deltas(self, data: dict, counter: list[int]) -> Iterator[StreamDelta]:
        for cand in (data.get("candidates") or [])[:1]:
            for part in (cand.get("content") or {}).get("parts") or []:
                if part.get("text"):
                    yield StreamDelta("text", text=part["text"])
                elif "functionCall" in part:
                    fc = part["functionCall"]
                    idx = counter[0]
                    counter[0] += 1
                    yield StreamDelta("tool_call", index=idx, id=fc.get("id") or f"call_{idx}",
                                      name=fc.get("name", ""), arguments=json.dumps(fc.get("args") or {}))
            if cand.get("finishReason"):
                reason = cand["finishReason"]
                yield StreamDelta("done", finish_reason=self._FINISH.get(reason, reason.lower()))
        u = data.get("usageMetadata")
        if u:
            yield StreamDelta("usage", usage=Usage(int(u.get("promptTokenCount", 0)),
                                                   int(u.get("candidatesTokenCount", 0)),
                                                   int(u.get("cachedContentTokenCount", 0) or 0)))

    def parse(self, data, model):
        return assemble(self._deltas(data, [0]), provider=self.name, model=data.get("modelVersion") or model)

    def parse_stream(self, lines):
        counter = [0]
        for chunk in sse_data(lines):
            yield from self._deltas(chunk, counter)


# ---------------------------------------------------------------- Ollama (local)
class OllamaAdapter(Adapter):
    name = "ollama"
    key_name = ""
    default_model = "qwen2.5:7b"
    timeout = 120.0

    def __init__(self, keys: Any = None, *, base_url: str = "", timeout: float | None = None):
        url = base_url or getattr(keys, "ollama_url", "") or \
            (keys.get("TMI_OLLAMA_URL", "") if isinstance(keys, Mapping) else "")
        super().__init__(keys, base_url=url, timeout=timeout)

    def default_base_url(self):
        return "http://127.0.0.1:11434"

    def build(self, request, model):
        messages = []
        for msg in request.messages:
            item = {"role": msg.get("role", "user"), "content": _text_of(msg.get("content"))}
            if msg.get("tool_calls"):
                item["tool_calls"] = [{"function": {"name": c["name"], "arguments": c.get("arguments") or {}}}
                                      for c in msg["tool_calls"]]
            messages.append(item)
        body: dict = {"model": model, "messages": messages, "stream": False}
        if request.tools and request.tool_choice != "none":
            body["tools"] = [{"type": "function", "function": {
                "name": t["name"], "description": t.get("description", ""),
                "parameters": t.get("parameters") or {"type": "object", "properties": {}}}}
                for t in request.tools]
        options = {}
        if request.temperature is not None:
            options["temperature"] = request.temperature
        if request.max_tokens:
            options["num_predict"] = request.max_tokens
        if options:
            body["options"] = options
        return "POST", self.base_url + "/api/chat", {"Content-Type": "application/json"}, body

    def _deltas(self, data: dict, counter: list[int]) -> Iterator[StreamDelta]:
        message = data.get("message") or {}
        if message.get("content"):
            yield StreamDelta("text", text=message["content"])
        for call in message.get("tool_calls") or []:
            fn = call.get("function") or {}
            idx = counter[0]
            counter[0] += 1
            args = fn.get("arguments")
            yield StreamDelta("tool_call", index=idx, id=call.get("id") or f"call_{idx}", name=fn.get("name", ""),
                              arguments=args if isinstance(args, str) else json.dumps(args or {}))
        if data.get("done"):
            yield StreamDelta("usage", usage=Usage(int(data.get("prompt_eval_count", 0)),
                                                   int(data.get("eval_count", 0))))
            reason = data.get("done_reason") or "stop"
            yield StreamDelta("done", finish_reason="length" if reason == "length" else "stop")

    def parse(self, data, model):
        return assemble(self._deltas(data, [0]), provider=self.name, model=data.get("model") or model)

    def parse_stream(self, lines):
        counter = [0]
        for line in iter_lines_text(lines):
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if data.get("error"):
                raise LLMError(redact(f"ollama: {data['error']}"), provider=self.name)
            yield from self._deltas(data, counter)


ADAPTERS: dict[str, type[Adapter]] = {
    "openai": OpenAIAdapter, "anthropic": AnthropicAdapter, "xai": XAIAdapter,
    "gemini": GeminiAdapter, "openrouter": OpenRouterAdapter, "ollama": OllamaAdapter,
}


def make_adapter(provider: str, keys: Any = None, **kwargs) -> Adapter:
    try:
        cls = ADAPTERS[provider]
    except KeyError:
        raise LLMError(f"Unknown LLM provider: {provider}", provider=provider) from None
    return cls(keys, **kwargs)

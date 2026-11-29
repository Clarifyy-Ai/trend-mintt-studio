"""Pick provider+model by policy and fall back on errors.

Policy: an explicit provider/model wins (tried first). Otherwise candidates that support
the needed features (tools, vision, long context) and have a key are ordered cheapest
first (unknown prices after known ones), and local Ollama is appended last when allowed.
Retryable failures (429, 5xx, timeouts, connection errors) and missing/invalid keys move
to the next candidate; each fallback is disclosed in ``ChatResponse.fallbacks``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from tmi.redact import redact
from tmi.llm.adapters import Adapter, get_key, make_adapter
from tmi.llm.prices import estimate_cost, price_for
from tmi.llm.types import ChatRequest, ChatResponse, LLMError


@dataclass(frozen=True)
class ModelSpec:
    provider: str
    model: str
    tools: bool = True
    vision: bool = False
    context_tokens: int = 128_000
    local: bool = False


# Capabilities are conservative defaults; override by passing ``models=`` to Router.
DEFAULT_MODELS: tuple[ModelSpec, ...] = (
    ModelSpec("openai", "gpt-5-nano", vision=True, context_tokens=400_000),
    ModelSpec("openai", "gpt-4.1-nano", vision=True, context_tokens=1_000_000),
    ModelSpec("gemini", "gemini-3.8-flash", vision=True, context_tokens=1_000_000),
    ModelSpec("anthropic", "claude-haiku-4-5", vision=True, context_tokens=200_000),
    ModelSpec("xai", "grok-4-fast", vision=True, context_tokens=256_000),
    ModelSpec("openrouter", "openrouter/auto", vision=True, context_tokens=128_000),
    ModelSpec("ollama", "qwen2.5:7b", tools=True, vision=False, context_tokens=32_000, local=True),
)

RETRY_STATUSES = {0, 401, 403, 408, 409, 429}


@dataclass
class Needs:
    tools: bool = False
    vision: bool = False
    context_tokens: int = 0


def _is_image(part: Any) -> bool:
    return isinstance(part, dict) and part.get("type") in ("image", "image_url", "input_image")


def needs_for(request: ChatRequest) -> Needs:
    chars = 0
    vision = False
    for msg in request.messages:
        content = msg.get("content")
        if isinstance(content, list):
            vision = vision or any(_is_image(p) for p in content)
            chars += sum(len(str(p.get("text", ""))) for p in content if isinstance(p, dict))
        else:
            chars += len(str(content or ""))
    tokens = chars // 4 + (request.max_tokens or 1024)
    return Needs(tools=bool(request.tools) and request.tool_choice != "none", vision=vision,
                 context_tokens=tokens)


def _sort_price(spec: ModelSpec) -> tuple:
    rates = price_for(spec.provider, spec.model)
    if rates is None:
        return (1, 0.0)
    return (0, rates[0] + rates[1] * 0.5)  # rough blended input-heavy chat mix


class Router:
    def __init__(self, keys: Any, transport: Callable, *, stream_transport: Callable | None = None,
                 models: tuple[ModelSpec, ...] | list[ModelSpec] = DEFAULT_MODELS,
                 allow_local: bool = True, adapter_options: dict | None = None):
        self.keys = keys
        self.transport = transport
        self.stream_transport = stream_transport
        self.models = list(models)
        self.allow_local = allow_local
        self.adapter_options = adapter_options or {}
        self._adapters: dict[str, Adapter] = {}

    def adapter(self, provider: str) -> Adapter:
        if provider not in self._adapters:
            self._adapters[provider] = make_adapter(provider, self.keys, **self.adapter_options.get(provider, {}))
        return self._adapters[provider]

    def _secrets(self) -> list[str]:
        if hasattr(self.keys, "secret_values"):
            return list(self.keys.secret_values())
        names = {self.adapter(s.provider).key_name for s in self.models}
        return [v for v in (get_key(self.keys, n) for n in names if n) if v]

    @staticmethod
    def capable(spec: ModelSpec, needs: Needs) -> bool:
        return ((not needs.tools or spec.tools) and (not needs.vision or spec.vision)
                and spec.context_tokens >= needs.context_tokens)

    def candidates(self, request: ChatRequest, *, provider: str = "", model: str = "") -> list[ModelSpec]:
        needs = needs_for(request)
        chosen: list[ModelSpec] = []
        if provider:
            match = next((s for s in self.models if s.provider == provider and (not model or s.model == model)),
                         None)
            chosen.append(match or ModelSpec(provider, model or self.adapter(provider).default_model,
                                             local=provider == "ollama"))
        elif model:
            match = next((s for s in self.models if s.model == model), None)
            if match is None:
                raise LLMError(f"Unknown model {model!r}; pass its provider too")
            chosen.append(match)
        pool = [s for s in self.models if not s.local and self.capable(s, needs)
                and self.adapter(s.provider).available()]
        chosen += [s for s in sorted(pool, key=_sort_price) if s not in chosen]
        if self.allow_local:
            chosen += [s for s in self.models if s.local and self.capable(s, needs) and s not in chosen]
        elif chosen and chosen[0].local:
            raise LLMError("Local model requested but local fallback is disabled", provider="ollama")
        return chosen

    def complete(self, request: ChatRequest, *, provider: str = "", model: str = "",
                 on_token: Callable[[str], None] | None = None) -> ChatResponse:
        candidates = self.candidates(request, provider=provider, model=model)
        if not candidates:
            raise LLMError("No configured model supports this request (check keys and features)")
        notices: list[str] = []
        errors: list[str] = []
        streaming = request.stream and self.stream_transport is not None
        for index, spec in enumerate(candidates):
            adapter = self.adapter(spec.provider)
            try:
                if streaming:
                    response = adapter.complete_stream(self.stream_transport, request, spec.model, on_token=on_token)
                else:
                    response = adapter.complete(self.transport, request, spec.model)
            except LLMError as exc:
                message = redact(str(exc), self._secrets())
                errors.append(message)
                retry = exc.retryable or exc.status in RETRY_STATUSES or "no API key" in message
                if not retry or index == len(candidates) - 1:
                    raise LLMError(" | ".join(errors), provider=exc.provider, status=exc.status,
                                   retryable=exc.retryable) from None
                nxt = candidates[index + 1]
                notices.append(f"{spec.provider}/{spec.model} failed ({message[:120]}); "
                               f"falling back to {nxt.provider}/{nxt.model}")
                continue
            cost = estimate_cost(response.provider, spec.model, response.usage.input_tokens,
                                 response.usage.output_tokens)
            response.cost_usd = cost.usd
            response.fallbacks = notices
            return response
        raise LLMError("No model succeeded")  # pragma: no cover

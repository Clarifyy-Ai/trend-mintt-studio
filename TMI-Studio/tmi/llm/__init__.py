"""Provider-neutral LLM layer: adapters, streaming deltas, router and cost estimates."""

from tmi.llm.adapters import (ADAPTERS, Adapter, AnthropicAdapter, GeminiAdapter, OllamaAdapter,
                              OpenAIAdapter, OpenRouterAdapter, XAIAdapter, make_adapter)
from tmi.llm.prices import CostEstimate, estimate_cost, price_for
from tmi.llm.router import DEFAULT_MODELS, ModelSpec, Router, needs_for
from tmi.llm.types import (ChatRequest, ChatResponse, LLMError, StreamDelta, ToolCall, Usage,
                           assemble)

__all__ = [
    "ADAPTERS", "Adapter", "AnthropicAdapter", "GeminiAdapter", "OllamaAdapter", "OpenAIAdapter",
    "OpenRouterAdapter", "XAIAdapter", "make_adapter", "CostEstimate", "estimate_cost", "price_for",
    "DEFAULT_MODELS", "ModelSpec", "Router", "needs_for", "ChatRequest", "ChatResponse", "LLMError",
    "StreamDelta", "ToolCall", "Usage", "assemble",
]

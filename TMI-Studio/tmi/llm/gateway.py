"""tmi.llm Router behind the studio spend gate, for the Auto-chat model turn.

``providers.py`` stays the path for OpenAI / Gemini / Ollama chat (and all media/search). Agents whose
provider is one of :data:`ROUTER_PROVIDERS` (Anthropic, xAI, OpenRouter) take their model turn here:

    auto_agent._model_turn  ->  Gate.run_metered(provider, "chat", estimate, chat approval)  ->  router_step
                                (cap, budget, anti-splitting, ledger: identical to OpenAI/Gemini)
    on a fallback-eligible failure before the first token (no key / 401 / 403 / 429 / 5xx / network)
                            ->  disclosed local Ollama via Gate.run_free (same rule as providers.py)

The Router is built with exactly ONE candidate (the agent's provider/model) and ``allow_local=False``:
it never silently moves an approved call to a different (paid) provider. Ollama is only ever reached
through the disclosed fallback in ``auto_agent._model_turn``.
"""

from __future__ import annotations

from tmi.llm.types import ChatRequest, LLMError

ROUTER_PROVIDERS = ("anthropic", "xai", "openrouter")
DEFAULT_MODELS = {"anthropic": "claude-haiku-4-5", "xai": "grok-4-fast", "openrouter": "openrouter/auto"}
ESTIMATE_USD = 0.05  # per model turn when the price table has no sourced rate (shown before approval)


def is_router_provider(provider: str) -> bool:
    return provider in ROUTER_PROVIDERS


def turn_estimate_usd(settings, provider: str, model: str, transcript_chars: int) -> float:
    """Safety estimate for one turn: priced rates when sourced, else the configured flat estimate."""
    from tmi.llm.prices import estimate_cost

    cost = estimate_cost(provider, model, max(1, transcript_chars // 4), 1024)
    flat = float((getattr(settings, "estimates", {}) or {}).get(f"{provider}_chat") or ESTIMATE_USD)
    return max(flat, float(cost.usd or 0.0)) if cost.known else flat


def build_router(studio, provider: str, model: str):
    from tmi.llm.router import ModelSpec, Router

    return Router(studio.settings, studio.transport, stream_transport=getattr(studio, "stream_transport", None),
                  models=[ModelSpec(provider, model or DEFAULT_MODELS.get(provider, ""))], allow_local=False)


def router_step(studio, agent: dict, transcript: list[dict], tools: list, *, final: bool, provider: str,
                on_token=None) -> dict:
    """One model turn through tmi.llm. Must be called inside the spend gate. Returns {text, calls, usage}."""
    from tmi.agent.studio import from_transcript

    model = agent.get("model") or DEFAULT_MODELS.get(provider, "")
    offered = [{"name": t.name, "description": t.description, "parameters": t.schema()} for t in tools]
    stream = on_token is not None and getattr(studio, "stream_transport", None) is not None
    request = ChatRequest(messages=from_transcript(transcript), tools=[] if final else offered,
                          tool_choice="none" if final else "auto", max_tokens=1024, stream=stream)
    response = build_router(studio, provider, model).complete(request, provider=provider, model=model,
                                                              on_token=on_token if stream else None)
    out = response.legacy()
    if response.cost_usd is not None:
        out["actual_usd"] = float(response.cost_usd)
    return out


def fallback_reason(exc: BaseException) -> str | None:
    """providers.fallback_reason plus tmi.llm's status-less transport failures."""
    from tmi import providers as prov

    reason = prov.fallback_reason(exc)
    if reason:
        return reason
    if isinstance(exc, LLMError):
        if "no API key" in str(exc):
            return "no key"
        if exc.status == 0 and exc.retryable:
            return "network error"
    return None


__all__ = ["ROUTER_PROVIDERS", "DEFAULT_MODELS", "is_router_provider", "turn_estimate_usd", "router_step",
           "fallback_reason", "build_router"]

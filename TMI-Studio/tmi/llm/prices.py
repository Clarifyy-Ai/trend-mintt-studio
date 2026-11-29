"""Price table (USD per million tokens). ``None`` means UNKNOWN: not sourced, never guessed.

OpenAI rates are reused from tmi.catalog.OPENAI_TEXT_PRICES. Local models cost 0.
"""

from __future__ import annotations

from dataclasses import dataclass

from tmi.catalog import OPENAI_TEXT_PRICES

UNKNOWN = None

PRICES: dict[tuple[str, str], tuple[float, float] | None] = {
    **{("openai", model): rates for model, rates in OPENAI_TEXT_PRICES.items()},
}


@dataclass
class CostEstimate:
    usd: float | None
    known: bool
    note: str


def price_for(provider: str, model: str) -> tuple[float, float] | None:
    if provider == "ollama":
        return (0.0, 0.0)
    return PRICES.get((provider, model), UNKNOWN)


def estimate_cost(provider: str, model: str, input_tokens: int, output_tokens: int) -> CostEstimate:
    rates = price_for(provider, model)
    if rates is None:
        return CostEstimate(None, False, f"price unknown for {provider}/{model}; not sourced")
    usd = input_tokens / 1_000_000 * rates[0] + output_tokens / 1_000_000 * rates[1]
    return CostEstimate(usd, True, "local, free" if provider == "ollama" else "from price table")

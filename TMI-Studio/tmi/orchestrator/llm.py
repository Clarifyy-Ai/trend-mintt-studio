"""Model routing per subtask and the bounded/gated LLM wrapper the AgentRuntime calls.

Routing (no silent cloud fallback):
    provider_mode != live         -> MockLLM (offline)
    hint "local" or no cloud cap  -> ollama/<settings model>, via gate.run_free
    hint "auto"                   -> the active chat agent's cloud provider if its key is set, else ollama
    hint "<provider>[/<model>]"   -> that provider; cloud calls go through gate.run_metered against the
                                     task's owner-granted spend approval (never without one)
The Router is built with exactly one ModelSpec, so it can never fall through to another provider.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from tmi.llm.types import ChatRequest, ChatResponse


class Interrupt(Exception):
    """Raised before a model turn to stop a subtask cleanly (state stays resumable)."""

    reason = "interrupted"
    retryable = False


class Cancelled(Interrupt):
    reason = "cancelled"


class PauseRequested(Interrupt):
    reason = "paused"


class LimitExceeded(Interrupt):
    reason = "limit"


class TimeLimit(LimitExceeded):
    reason = "time"
    retryable = True


def resolve_route(studio, hint: str, *, allow_cloud: bool) -> tuple[str, str]:
    """(provider, model) for an agent's routing hint."""
    if studio is None or getattr(studio.settings, "provider_mode", "mock") != "live":
        return "mock", "mock-1"
    from tmi import providers as prov

    local = ("ollama", prov.ollama_model(studio.settings))
    hint = (hint or "auto").strip()
    if hint == "local" or not allow_cloud:
        return local
    if hint == "auto":
        try:
            provider = studio.active_agent()["provider"]
        except Exception:  # noqa: BLE001
            provider = "openai"
        model = ""
    else:
        provider, _, model = hint.partition("/")
    if provider == "ollama":
        return "ollama", model or local[1]
    key_ok = prov.cloud_key_set(studio.settings, provider) or studio.settings.key_set(f"{provider.upper()}_API_KEY")
    if not key_ok:
        return local
    if not model:
        try:
            from tmi.llm.adapters import make_adapter
            model = make_adapter(provider, studio.settings).default_model
        except Exception:  # noqa: BLE001
            model = ""
    return provider, model


class GatedLLM:
    """One provider/model, every call through the studio gate (free ledger row or metered approval)."""

    def __init__(self, studio, provider: str, model: str, *, task_id: str, approval_id: str = "",
                 used_usd: Callable[[], float] = lambda: 0.0):
        self.studio, self.provider, self.model = studio, provider, model
        self.task_id, self.approval_id, self._used = task_id, approval_id, used_usd

    def _router(self):
        from tmi.llm.router import ModelSpec, Router

        spec = ModelSpec(self.provider, self.model, local=self.provider == "ollama")
        return Router(self.studio.settings, self.studio.transport, stream_transport=None, models=[spec],
                      allow_local=self.provider == "ollama")

    def complete(self, request: ChatRequest, **kw) -> ChatResponse:
        router = self._router()
        request.stream = False

        def call():
            return router.complete(request, provider=self.provider, model=self.model)

        gate = self.studio.gate
        if self.provider == "ollama":
            return gate.run_free(provider="ollama", operation="chat", call=call,
                                 note=f"Orchestrator task {self.task_id}. Local model call. No charge.")
        if not self.approval_id:
            from tmi.errors import ApprovalRequired
            raise ApprovalRequired(f"Refusing {self.provider}.chat: the task has no approved spend. No request was sent.")
        from tmi.llm.prices import estimate_cost
        chars = sum(len(str(m.get("content") or "")) for m in request.messages)
        est = estimate_cost(self.provider, self.model, chars // 4 + 200, 800).usd
        estimate = max(0.002, float(est or 0.02))
        return gate.run_metered(provider=self.provider, operation="chat", estimate_usd=estimate,
                                approval_id=self.approval_id, used_usd=self._used(), run_id=self.task_id,
                                call=call)


class BoundedLLM:
    """Wraps any ``complete(ChatRequest) -> ChatResponse`` LLM with per-turn checks and accounting."""

    def __init__(self, inner: Any, *, check: Callable[[], None], on_response: Callable[[ChatResponse], None],
                 on_turn: Callable[[], None] | None = None):
        self.inner, self.check, self.on_response, self.on_turn = inner, check, on_response, on_turn
        self.provider = getattr(inner, "provider", "")
        self.model = getattr(inner, "model", "")

    def complete(self, request: ChatRequest, **kw) -> ChatResponse:
        self.check()
        if self.on_turn:
            self.on_turn()
        kw.pop("run", None)
        started = time.monotonic()
        response = self.inner.complete(request, **{k: v for k, v in kw.items() if k == "on_token"})
        response.latency_s = round(time.monotonic() - started, 3)  # type: ignore[attr-defined]
        self.on_response(response)
        return response

import json

import pytest

from tmi.http_client import HttpResponse
from tmi.llm import ChatRequest, LLMError, ModelSpec, Router, estimate_cost

SECRET = "sk-test-openai-ROUTERSECRET"
TOOLS = [{"name": "f", "parameters": {"type": "object", "properties": {}}}]
OK_OPENAI = {"choices": [{"message": {"content": "openai ok"}, "finish_reason": "stop"}],
             "usage": {"prompt_tokens": 1000, "completion_tokens": 100}}
OK_ANTHROPIC = {"content": [{"type": "text", "text": "anthropic ok"}], "stop_reason": "end_turn",
                "usage": {"input_tokens": 1, "output_tokens": 1}}
OK_OLLAMA = {"done": True, "message": {"content": "local ok"}}


class Routed:
    """Fake transport keyed by host; value is (status, payload)."""

    def __init__(self, table):
        self.table, self.urls = table, []

    def __call__(self, method, url, headers, body, timeout):
        self.urls.append(url)
        for host, (status, payload) in self.table.items():
            if host in url:
                return HttpResponse(status, {}, json.dumps(payload).encode())
        raise AssertionError("unexpected host " + url)


def req(**kw):
    return ChatRequest([{"role": "user", "content": "hello"}], **kw)


def test_cheapest_known_price_first_and_unknown_after():
    router = Router({"OPENAI_API_KEY": SECRET, "ANTHROPIC_API_KEY": "a-key-xyz"}, Routed({}))
    order = [(s.provider, s.model) for s in router.candidates(req())]
    assert order[0] == ("openai", "gpt-5-nano")  # cheapest known
    assert order.index(("anthropic", "claude-haiku-4-5")) > order.index(("openai", "gpt-4.1-nano"))
    assert order[-1][0] == "ollama"
    assert all(p != "xai" for p, _ in order)  # no key -> skipped


def test_explicit_choice_wins():
    t = Routed({"anthropic.com": (200, OK_ANTHROPIC)})
    router = Router({"OPENAI_API_KEY": SECRET, "ANTHROPIC_API_KEY": "a-key-xyz"}, t)
    resp = router.complete(req(), provider="anthropic", model="claude-x")
    assert resp.text == "anthropic ok" and resp.model == "claude-x" and resp.fallbacks == []


def test_feature_filtering_vision_and_context():
    models = [ModelSpec("openai", "small", vision=False, context_tokens=1000),
              ModelSpec("openai", "big", vision=True, context_tokens=10**6),
              ModelSpec("ollama", "local", vision=False, context_tokens=1000, local=True)]
    router = Router({"OPENAI_API_KEY": SECRET}, Routed({}), models=models)
    vision = ChatRequest([{"role": "user", "content": [{"type": "text", "text": "what"},
                                                       {"type": "image_url", "image_url": {"url": "x"}}]}])
    assert [s.model for s in router.candidates(vision)] == ["big"]
    long = ChatRequest([{"role": "user", "content": "x" * 20000}])
    assert [s.model for s in router.candidates(long)] == ["big"]
    assert [s.model for s in router.candidates(req(max_tokens=10))] == ["small", "big", "local"]


def test_fallback_on_429_then_local_with_notice_and_no_key_leak():
    t = Routed({"api.openai.com": (429, {"error": {"message": f"rate limited for {SECRET}"}}),
                "127.0.0.1:11434": (200, OK_OLLAMA)})
    models = [ModelSpec("openai", "gpt-5-nano"), ModelSpec("ollama", "qwen2.5:7b", local=True)]
    router = Router({"OPENAI_API_KEY": SECRET}, t, models=models)
    resp = router.complete(req(tools=TOOLS))
    assert resp.text == "local ok" and resp.provider == "ollama" and resp.cost_usd == 0.0
    assert len(resp.fallbacks) == 1 and "falling back to ollama" in resp.fallbacks[0]
    assert SECRET not in resp.fallbacks[0]


def test_local_not_used_when_disallowed_and_error_redacted():
    t = Routed({"api.openai.com": (503, {"error": {"message": f"down {SECRET}"}})})
    models = [ModelSpec("openai", "gpt-5-nano"), ModelSpec("ollama", "qwen2.5:7b", local=True)]
    router = Router({"OPENAI_API_KEY": SECRET}, t, models=models, allow_local=False)
    with pytest.raises(LLMError) as info:
        router.complete(req())
    assert SECRET not in str(info.value) and "503" in str(info.value)
    assert all("11434" not in u for u in t.urls)


def test_bad_request_does_not_fall_back():
    t = Routed({"api.openai.com": (400, {"error": {"message": "bad schema"}}),
                "127.0.0.1:11434": (200, OK_OLLAMA)})
    router = Router({"OPENAI_API_KEY": SECRET}, t,
                    models=[ModelSpec("openai", "gpt-5-nano"), ModelSpec("ollama", "q", local=True)])
    with pytest.raises(LLMError, match="bad schema"):
        router.complete(req())
    assert len(t.urls) == 1


def test_cost_estimate_known_and_unknown():
    t = Routed({"api.openai.com": (200, OK_OPENAI)})
    resp = Router({"OPENAI_API_KEY": SECRET}, t).complete(req(), provider="openai", model="gpt-5-nano")
    assert resp.cost_usd == pytest.approx(1000 / 1e6 * 0.05 + 100 / 1e6 * 0.40)
    unknown = estimate_cost("xai", "grok-4-fast", 10, 10)
    assert unknown.usd is None and not unknown.known and "unknown" in unknown.note


def test_settings_like_object_supplies_keys():
    class S:
        ollama_url = "http://127.0.0.1:11434"

        def key(self, name):
            return SECRET if name == "OPENAI_API_KEY" else ""

        def secret_values(self):
            return [SECRET]
    t = Routed({"api.openai.com": (200, OK_OPENAI)})
    resp = Router(S(), t).complete(req())
    assert resp.provider == "openai"

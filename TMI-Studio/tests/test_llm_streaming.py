import json

from tmi.llm import AnthropicAdapter, ChatRequest, GeminiAdapter, OllamaAdapter, OpenAIAdapter
from tests.test_llm_adapters import KEYS, FakeTransport

REQ = ChatRequest([{"role": "user", "content": "hi"}], stream=True)


def sse(*events):
    return [f"data: {json.dumps(e)}" for e in events]


def test_openai_stream_assembles_text_and_tool_args():
    lines = sse(
        {"choices": [{"delta": {"content": "Hel"}}]},
        {"choices": [{"delta": {"content": "lo"}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "f", "arguments": "{\"a\""}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": ": 1}"}}]}}]},
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 4}},
    ) + ["data: [DONE]"]
    t = FakeTransport(lines=lines)
    tokens = []
    resp = OpenAIAdapter(KEYS).complete_stream(t, REQ, on_token=tokens.append)
    assert t.calls[0]["body"]["stream"] is True
    assert tokens == ["Hel", "lo"] and resp.text == "Hello"
    assert resp.tool_calls[0].as_dict() == {"id": "c1", "name": "f", "arguments": {"a": 1}}
    assert resp.usage.input_tokens == 9 and resp.finish_reason == "tool_calls"


def test_anthropic_stream_assembles_tool_use():
    lines = sse(
        {"type": "message_start", "message": {"usage": {"input_tokens": 12, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Ok"}},
        {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "tu", "name": "g"}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "{\"x\":"}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": "\"y\"}"}},
        {"type": "message_delta", "delta": {"stop_reason": "tool_use"}, "usage": {"output_tokens": 20}},
    )
    resp = AnthropicAdapter(KEYS).complete_stream(FakeTransport(lines=lines), REQ)
    assert resp.text == "Ok" and resp.tool_calls[0].arguments == {"x": "y"}
    assert resp.usage.input_tokens == 12 and resp.usage.output_tokens == 20
    assert resp.finish_reason == "tool_calls"


def test_gemini_stream_uses_sse_endpoint():
    lines = sse({"candidates": [{"content": {"parts": [{"text": "A"}]}}]},
                {"candidates": [{"content": {"parts": [{"text": "B"}]}, "finishReason": "STOP"}],
                 "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 2}})
    t = FakeTransport(lines=lines)
    resp = GeminiAdapter(KEYS).complete_stream(t, REQ, "gm")
    assert t.calls[0]["url"].endswith("/models/gm:streamGenerateContent?alt=sse")
    assert resp.text == "AB" and resp.usage.output_tokens == 2


def test_ollama_ndjson_stream():
    lines = [json.dumps({"message": {"content": "hi "}}), json.dumps({"message": {"content": "there"}}),
             json.dumps({"done": True, "prompt_eval_count": 5, "eval_count": 2, "message": {"content": ""}})]
    resp = OllamaAdapter({}).complete_stream(FakeTransport(lines=lines), REQ)
    assert resp.text == "hi there" and resp.usage.output_tokens == 2 and resp.provider == "ollama"

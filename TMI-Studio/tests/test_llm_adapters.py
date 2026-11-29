import json

import pytest

from tmi.http_client import HttpResponse
from tmi.llm import (AnthropicAdapter, ChatRequest, GeminiAdapter, LLMError, OllamaAdapter,
                     OpenAIAdapter, OpenRouterAdapter, XAIAdapter)
from tmi.streaming import StreamResponse

KEYS = {"OPENAI_API_KEY": "sk-test-openai-SECRET123", "ANTHROPIC_API_KEY": "anthropic-SECRET-456",
        "XAI_API_KEY": "xai-SECRET-789", "GEMINI_API_KEY": "AIzaFAKEgeminiSECRET",
        "OPENROUTER_API_KEY": "or-SECRET-000"}
TOOLS = [{"name": "get_weather", "description": "Weather",
          "parameters": {"type": "object", "properties": {"city": {"type": "string"}}}}]
MESSAGES = [
    {"role": "system", "content": "Be brief."},
    {"role": "user", "content": "Weather in Paris?"},
    {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "name": "get_weather",
                                                         "arguments": {"city": "Paris"}}]},
    {"role": "tool", "tool_call_id": "c1", "content": "18C"},
]


class FakeTransport:
    def __init__(self, payload=None, status=200, lines=None):
        self.payload, self.status, self.lines, self.calls = payload, status, lines, []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": headers,
                           "body": json.loads(body.decode()), "timeout": timeout})
        if self.lines is not None:
            return StreamResponse(self.status, {}, [l.encode() for l in self.lines])
        raw = self.payload if isinstance(self.payload, (bytes, str)) else json.dumps(self.payload)
        return HttpResponse(self.status, {}, raw.encode() if isinstance(raw, str) else raw)


OPENAI_TOOL = {"model": "gpt-5-nano", "choices": [{"finish_reason": "tool_calls", "message": {
    "role": "assistant", "content": None, "tool_calls": [{"id": "call_9", "type": "function",
        "function": {"name": "get_weather", "arguments": "{\"city\": \"Rome\"}"}}]}}],
    "usage": {"prompt_tokens": 50, "completion_tokens": 7}}


@pytest.mark.parametrize("cls,host,auth", [
    (OpenAIAdapter, "api.openai.com/v1", "Authorization"),
    (XAIAdapter, "api.x.ai/v1", "Authorization"),
    (OpenRouterAdapter, "openrouter.ai/api/v1", "Authorization"),
])
def test_openai_compatible_request_and_tool_calls(cls, host, auth):
    t = FakeTransport(OPENAI_TOOL)
    resp = cls(KEYS).complete(t, ChatRequest(MESSAGES, tools=TOOLS, max_tokens=99, temperature=0.2), "m")
    call = t.calls[0]
    assert call["url"] == f"https://{host}/chat/completions"
    assert call["headers"][auth] == "Bearer " + KEYS[cls.key_name]
    body = call["body"]
    assert body["model"] == "m" and body["tools"][0]["function"]["name"] == "get_weather"
    assert body["messages"][2]["tool_calls"][0]["function"]["arguments"] == '{"city": "Paris"}'
    assert body[cls.max_tokens_field] == 99 and body["temperature"] == 0.2
    assert resp.tool_calls[0].as_dict() == {"id": "call_9", "name": "get_weather", "arguments": {"city": "Rome"}}
    assert resp.usage.input_tokens == 50 and resp.finish_reason == "tool_calls"
    assert resp.provider == cls.name
    assert resp.legacy()["calls"][0]["name"] == "get_weather"


def test_anthropic_request_shape_and_tool_use():
    payload = {"model": "claude-haiku-4-5", "stop_reason": "tool_use", "content": [
        {"type": "text", "text": "Checking."},
        {"type": "tool_use", "id": "toolu_1", "name": "get_weather", "input": {"city": "Oslo"}}],
        "usage": {"input_tokens": 30, "output_tokens": 12}}
    t = FakeTransport(payload)
    resp = AnthropicAdapter(KEYS).complete(t, ChatRequest(MESSAGES, tools=TOOLS))
    call = t.calls[0]
    assert call["url"] == "https://api.anthropic.com/v1/messages"
    assert call["headers"]["x-api-key"] == KEYS["ANTHROPIC_API_KEY"]
    assert call["headers"]["anthropic-version"]
    body = call["body"]
    assert body["system"] == "Be brief." and body["max_tokens"] == 1024
    assert body["tools"][0]["input_schema"]["properties"]["city"]
    assert body["messages"][1]["content"][0] == {"type": "tool_use", "id": "c1", "name": "get_weather",
                                                 "input": {"city": "Paris"}}
    assert body["messages"][2] == {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "c1", "content": "18C"}]}
    assert resp.text == "Checking." and resp.finish_reason == "tool_calls"
    assert resp.tool_calls[0].arguments == {"city": "Oslo"}


def test_gemini_request_shape_and_function_call():
    payload = {"candidates": [{"finishReason": "STOP", "content": {"role": "model", "parts": [
        {"functionCall": {"name": "get_weather", "args": {"city": "Lima"}}}]}}],
        "usageMetadata": {"promptTokenCount": 20, "candidatesTokenCount": 5}}
    t = FakeTransport(payload)
    resp = GeminiAdapter(KEYS).complete(t, ChatRequest(MESSAGES, tools=TOOLS, max_tokens=64), "gemini-x")
    call = t.calls[0]
    assert call["url"].endswith("/models/gemini-x:generateContent")
    assert "key=" not in call["url"] and call["headers"]["x-goog-api-key"] == KEYS["GEMINI_API_KEY"]
    body = call["body"]
    assert body["systemInstruction"]["parts"][0]["text"] == "Be brief."
    assert body["tools"][0]["functionDeclarations"][0]["name"] == "get_weather"
    assert body["contents"][1]["parts"][0]["functionCall"]["args"] == {"city": "Paris"}
    assert body["contents"][2]["parts"][0]["functionResponse"]["name"] == "get_weather"
    assert body["generationConfig"]["maxOutputTokens"] == 64
    assert resp.tool_calls[0].name == "get_weather" and resp.tool_calls[0].arguments == {"city": "Lima"}
    assert resp.finish_reason == "tool_calls" and resp.usage.output_tokens == 5


def test_ollama_local_request_and_tool_calls():
    payload = {"model": "qwen2.5:7b", "done": True, "prompt_eval_count": 11, "eval_count": 3,
               "message": {"role": "assistant", "content": "", "tool_calls": [
                   {"function": {"name": "get_weather", "arguments": {"city": "Cairo"}}}]}}
    t = FakeTransport(payload)
    resp = OllamaAdapter({"TMI_OLLAMA_URL": "http://127.0.0.1:9999"}).complete(t, ChatRequest(MESSAGES, tools=TOOLS))
    call = t.calls[0]
    assert call["url"] == "http://127.0.0.1:9999/api/chat" and "Authorization" not in call["headers"]
    assert call["body"]["stream"] is False and call["body"]["tools"][0]["type"] == "function"
    assert resp.tool_calls[0].arguments == {"city": "Cairo"} and resp.usage.input_tokens == 11


def test_missing_key_fails_before_transport():
    t = FakeTransport({})
    with pytest.raises(LLMError, match="no API key"):
        OpenAIAdapter({}).complete(t, ChatRequest([{"role": "user", "content": "hi"}]))
    assert t.calls == []


@pytest.mark.parametrize("cls", [OpenAIAdapter, AnthropicAdapter, XAIAdapter, GeminiAdapter, OpenRouterAdapter])
def test_key_never_appears_in_errors(cls):
    secret = KEYS[cls.key_name]
    t = FakeTransport({"error": {"message": f"Invalid key {secret} provided"}}, status=401)
    with pytest.raises(LLMError) as info:
        cls(KEYS).complete(t, ChatRequest([{"role": "user", "content": "hi"}]))
    assert secret not in str(info.value) and info.value.status == 401

    def boom(*_args):
        raise OSError(f"connect failed for {secret}")
    with pytest.raises(LLMError) as info:
        cls(KEYS).complete(boom, ChatRequest([{"role": "user", "content": "hi"}]))
    assert secret not in str(info.value) and info.value.retryable


def test_rate_limit_is_retryable():
    t = FakeTransport({"error": {"message": "slow down"}}, status=429)
    with pytest.raises(LLMError) as info:
        OpenAIAdapter(KEYS).complete(t, ChatRequest([{"role": "user", "content": "hi"}]))
    assert info.value.retryable

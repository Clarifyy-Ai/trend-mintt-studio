import base64
import json

import pytest

from tmi.catalog import PROVIDERS, VERIFIED_ON, openai_estimate_usd
from tmi.http_client import HttpResponse
from tmi.paths import project_root
from tmi.providers import (
    eleven_tts,
    gemini_text,
    gemini_video,
    kling_text_to_video,
    llm_text,
    runway_text_to_video,
    serper_search,
    tavily_search,
    wikimedia_search,
)
from tmi.studio import Studio


def live(tmp_path, **keys):
    env = {"TMI_PROVIDER_MODE": "live", "TMI_BUDGET_USD": "25"}
    env.update(keys)
    return Studio.open(
        project_root(),
        data_path=tmp_path,
        env_file=tmp_path / "missing.env",
        environ=env,
        use_process_env=False,
    )


def grant(desk, provider, operation, amount=1.0):
    row = desk.gate.request_spend(provider=provider, operation=operation, amount_usd=amount, note="test")
    desk.gate.grant(row["id"])
    return row["id"]


def test_catalog_has_docs_and_a_verification_date():
    assert VERIFIED_ON == "2026-11-20"
    for name, spec in PROVIDERS.items():
        assert spec["docs"].startswith("https://"), name
        assert spec["endpoint"].startswith("POST ") or spec["endpoint"].startswith("GET "), name
        assert spec["manual_fallback"]


@pytest.mark.parametrize("provider,operation", [
    ("openai", "web_answer"), ("openai", "code_propose_fix"),
    ("gemini", "web_answer"), ("gemini", "code_propose_fix"),
])
def test_cloud_llm_text_preserves_approved_operation(tmp_path, provider, operation):
    keys = {"OPENAI_API_KEY": "sk-fake-openai"} if provider == "openai" else {"GEMINI_API_KEY": "fake-gemini"}
    desk = live(tmp_path, **keys)
    calls = []

    def transport(method, url, headers, body, timeout):
        calls.append((method, url))
        payload = ({"choices": [{"message": {"content": "done"}}]} if provider == "openai" else
                   {"candidates": [{"content": {"parts": [{"text": "done"}]}}]})
        return HttpResponse(200, {}, json.dumps(payload).encode())

    try:
        approval_id = grant(desk, provider, operation)
        result = llm_text(desk.settings, desk.gate, transport, provider=provider, prompt="task",
                          operation=operation, approval_id=approval_id)
        assert result["text"] == "done" and len(calls) == 1
        assert desk.db.get_approval(approval_id)["status"] == "consumed"
        assert any(row["approval_id"] == approval_id and row["operation"] == operation
                   for row in desk.db.ledger())
    finally:
        desk.close()


def test_openai_and_gemini_shapes(tmp_path):
    desk = live(tmp_path, OPENAI_API_KEY="sk-testsecret1234", GEMINI_API_KEY="AIzaSyTESTKEY123456")
    seen = {}

    def transport(method, url, headers, body, timeout):
        seen["url"] = url
        seen["body"] = json.loads(body)
        seen["auth"] = headers.get("Authorization") or headers.get("x-goog-api-key")
        if "openai" in url:
            payload = {"choices": [{"message": {"content": "సరే"}}], "usage": {"prompt_tokens": 10, "completion_tokens": 2}}
        else:
            payload = {"candidates": [{"content": {"parts": [{"text": "ముసాయిదా"}]}}]}
        return HttpResponse(200, {"content-type": "application/json"}, json.dumps(payload).encode())

    result = __import__("tmi.providers", fromlist=["openai_chat"]).openai_chat(
        desk.settings,
        desk.gate,
        transport,
        messages=[{"role": "user", "content": "హాయ్"}],
        model="",
        approval_id=grant(desk, "openai", "chat"),
    )
    assert seen["body"]["model"] == "gpt-6.2-astra"
    assert seen["url"] == "https://api.openai.com/v1/chat/completions"
    assert result["text"] == "సరే"
    assert "sk-testsecret1234" not in json.dumps(result)
    gem = gemini_text(
        desk.settings,
        desk.gate,
        transport,
        prompt="hello",
        model="",
        approval_id=grant(desk, "gemini", "chat"),
    )
    assert seen["body"]["contents"][0]["parts"][0]["text"] == "hello"
    assert "gemini-3.8-flash:generateContent" in seen["url"]
    assert gem["text"] == "ముసాయిదా"
    desk.close()


def test_low_cost_chat_price_and_output_cap(tmp_path):
    from tmi.providers import openai_chat

    desk = live(tmp_path, OPENAI_API_KEY="sk-testsecret1234")
    seen = {}

    def transport(method, url, headers, body, timeout):
        seen.update(json.loads(body))
        return HttpResponse(200, {}, json.dumps({"choices": [{"message": {"content": "OK"}}],
                                                  "usage": {"prompt_tokens": 20, "completion_tokens": 3}}).encode())

    try:
        approval = grant(desk, "openai", "chat", amount=0.01)
        result = openai_chat(desk.settings, desk.gate, transport,
                             messages=[{"role": "user", "content": "Say OK"}],
                             model="gpt-6-luna", approval_id=approval, max_output_tokens=16,
                             reasoning_effort="none")
        assert seen["model"] == "gpt-6-luna" and seen["max_completion_tokens"] == 16
        assert seen["reasoning_effort"] == "none"
        assert result["actual_usd"] == pytest.approx(openai_estimate_usd(20, 3, "gpt-6-luna"))
        assert result["actual_usd"] < 0.00001
    finally:
        desk.close()


def test_eleven_timestamps_path(tmp_path):
    desk = live(tmp_path, ELEVENLABS_API_KEY="xi-test-key-123456", ELEVENLABS_VOICE_ID="voice123")
    seen = {}

    def transport(method, url, headers, body, timeout):
        seen["url"] = url
        seen["body"] = json.loads(body)
        seen["header"] = headers.get("xi-api-key")
        payload = {
            "audio_base64": base64.b64encode(b"ID3fake").decode(),
            "alignment": {"characters": ["జ"], "character_start_times_seconds": [0.0], "character_end_times_seconds": [0.2]},
        }
        return HttpResponse(200, {"content-type": "application/json"}, json.dumps(payload).encode())

    dest = tmp_path / "voice.mp3"
    result = eleven_tts(
        desk.settings,
        desk.gate,
        transport,
        text="జగన్నాథ",
        dest=dest,
        approval_id=grant(desk, "elevenlabs", "tts"),
    )
    assert seen["url"].endswith("/text-to-speech/voice123/with-timestamps")
    assert seen["body"]["model_id"] == "eleven_v4"
    assert seen["body"]["language_code"] == "te"
    assert result["alignment"]["characters"] == ["జ"]
    assert dest.read_bytes() == b"ID3fake"
    desk.close()


def test_search_and_video_clients_do_not_invent(tmp_path):
    desk = live(
        tmp_path,
        TAVILY_API_KEY="tvly-test-key-123456",
        SERPER_API_KEY="serper-test",
        KLING_API_KEY="kling-test",
        RUNWAY_API_KEY="runway-test",
        GEMINI_API_KEY="AIzaSyTESTKEY123456",
    )
    seen = {}

    def transport(method, url, headers, body, timeout):
        seen["url"] = url
        seen["headers"] = headers
        seen["body"] = json.loads(body) if body else None
        if "tavily" in url:
            payload = {"results": [{"title": "Only this", "url": "https://example.org/a", "content": "snippet"}]}
        elif "serper" in url:
            payload = {"organic": [{"title": "Hit", "link": "https://example.org/b"}]}
        elif "commons.wikimedia" in url:
            payload = {
                "query": {
                    "pages": {
                        "1": {
                            "title": "File:Example.jpg",
                            "imageinfo": [
                                {
                                    "url": "https://commons.wikimedia.org/example.jpg",
                                    "extmetadata": {"LicenseShortName": {"value": "CC BY-SA 4.0"}},
                                }
                            ],
                        }
                    }
                }
            }
        elif "klingai" in url:
            payload = {"code": 0, "data": {"id": "task-1", "status": "submitted"}}
        elif "runwayml" in url:
            payload = {"id": "task-r"}
        else:
            payload = {"id": "interaction-1"}
        return HttpResponse(200, {"content-type": "application/json"}, json.dumps(payload).encode())

    tav = tavily_search(desk.settings, desk.gate, transport, query="Jagannath Temple Puri", approval_id=grant(desk, "tavily", "search", 0.2))
    assert tav["results"] == [
        {"title": "Only this", "url": "https://example.org/a", "content": "snippet", "retrieved": True, "provider": "tavily"}
    ]
    assert seen["headers"]["Authorization"].startswith("Bearer ")
    serper_search(desk.settings, desk.gate, transport, query="పూరీ", images=False, approval_id=grant(desk, "serper", "search", 0.2))
    assert seen["url"] == "https://google.serper.dev/search"
    assert seen["headers"]["X-API-KEY"] == "serper-test"
    wiki = wikimedia_search(desk.settings, desk.gate, transport, query="Jagannath Temple", approval_id=grant(desk, "wikimedia", "search", 0))
    assert wiki["results"][0]["licence"] == "CC BY-SA 4.0"
    assert "action=query" in seen["url"]
    kling = kling_text_to_video(
        desk.settings, desk.gate, transport, prompt="temple corridor, no real people", duration=5, aspect="16:9", approval_id=grant(desk, "kling", "text_to_video")
    )
    assert seen["url"] == "https://api-singapore.klingai.com/text-to-video/kling-4.0"
    assert seen["body"]["settings"]["aspect_ratio"] == "16:9"
    assert kling["file_written"] is False
    runway = runway_text_to_video(
        desk.settings, desk.gate, transport, prompt="sea wind", ratio="1280:720", duration=4, approval_id=grant(desk, "runway", "text_to_video")
    )
    assert seen["headers"]["X-Runway-Version"] == "2024-11-06"
    assert seen["body"]["model"] == "gen4.5"
    assert runway["file_written"] is False
    video = gemini_video(desk.settings, desk.gate, transport, prompt="a corridor", approval_id=grant(desk, "gemini", "video"))
    assert seen["body"] == {"model": "gemini-omni-1.2-flash", "input": "a corridor"}
    assert video["file_written"] is False
    desk.close()

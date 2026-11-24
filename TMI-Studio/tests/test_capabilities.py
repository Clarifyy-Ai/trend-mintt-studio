import pytest

from tmi.tools import capabilities as C


class S:
    def __init__(self, keys=None, mode="live"):
        self.keys = keys or {}
        self.provider_mode = mode

    def key_set(self, name):
        return bool(self.keys.get(name))



@pytest.fixture(autouse=True)
def _no_local_ollama(monkeypatch):
    """Keep results independent of whether Ollama happens to run on this machine."""
    monkeypatch.setattr(C, "ollama_ready", lambda settings: False)


def test_image_missing_key():
    r = C.check("make a thumbnail image", "live", S())
    assert not r["ok"]
    assert r["missing"][0]["type"] == "api_key" and "OPENAI_API_KEY" in r["message"]
    assert r["message"].startswith("Can't create images yet")


def test_image_ok_with_gemini():
    assert C.check("draw a picture", "live", S({"GEMINI_API_KEY": "x"}))["ok"]


def test_video_keys():
    assert not C.check("generate a video clip", "live", S())["ok"]
    assert C.check("generate a video clip", "live", S({"RUNWAY_API_KEY": "x"}))["ok"]


def test_research_needs_search_and_llm():
    r = C.check("research the latest news", "live", S({"TAVILY_API_KEY": "x"}))
    names = [m["name"] for m in r["missing"]]
    assert names == ["OPENAI_API_KEY or GEMINI_API_KEY"]
    assert C.check("research it", "live", S({"SERPER_API_KEY": "x", "OPENAI_API_KEY": "y"}))["ok"]


def test_voice():
    r = C.check("add a voiceover", "live", S())
    assert "ELEVENLABS_API_KEY" in r["message"]


def test_youtube_oauth():
    r = C.check("upload this to youtube", "live", S())
    assert r["missing"][0]["type"] == "plugin"
    assert C.check("upload to youtube", "live", S({"YOUTUBE_REFRESH_TOKEN": "t"}))["ok"]


def test_browser_installs():
    r = C.check("open the website and click login", "live", S({"OPENAI_API_KEY": "k"}), has_playwright=False)
    assert r["missing"][0]["name"] == "playwright"
    r = C.check("browse the site", "live", S({"OPENAI_API_KEY": "k"}), has_playwright=True, has_chromium=False)
    assert r["missing"][0]["name"] == "chromium"
    assert C.check("browse", "live", S({"OPENAI_API_KEY": "k"}), has_playwright=True, has_chromium=True)["ok"]


def test_unsupported():
    for text, word in [("send an email to bob", "Gmail"), ("message him on whatsapp", "WhatsApp Business"),
                       ("add to my calendar", "Calendar"), ("make a call to mom", "Twilio"), ("pay the invoice", "Stripe")]:
        r = C.check(text, "live", S({"OPENAI_API_KEY": "k"}))
        assert not r["ok"] and r["missing"][0]["type"] == "unsupported" and word in r["message"]


def test_mock_mode_for_paid():
    r = C.check("make an image", "mock", S({"OPENAI_API_KEY": "k"}))
    assert not r["ok"] and "Provider mode to live" in r["message"]
    assert C.check("explain this", "mock", S({"OPENAI_API_KEY": "k"}))["ok"]


def test_code_fix_and_chat_need_llm():
    assert "OPENAI_API_KEY" in C.check("fix the bug in my code", "live", S())["message"]
    assert C.check("fix the bug in my code", "live", S({"GEMINI_API_KEY": "g"}))["ok"]


def test_tool_handler():
    tool = C.TOOLS[0]
    assert tool["name"] == "capabilities_check"
    r = tool["handler"]({"settings": S({"OPENAI_API_KEY": "k"})}, {"request": "hello there"})
    assert r["ok"]


def test_short_adjective_is_not_a_video_request():
    from tmi.tools.capabilities import detect_intents

    assert "video" not in detect_intents("Say hello in one short sentence.")
    assert "video" in detect_intents("make a youtube short about cats")
    assert "video" in detect_intents("make 3 shorts")

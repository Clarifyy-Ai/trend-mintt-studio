import base64
import io
import json

import pytest
from PIL import Image

from tmi import providers as P
from tmi.config import load_settings
from tmi.db import Database
from tmi.errors import ApprovalRequired
from tmi.gate import Gate
from tmi.http_client import HttpResponse
from tmi.tools import vision

KEY = "sk-testsecretkey123456"


@pytest.fixture
def env(tmp_path):
    settings = load_settings(tmp_path, use_process_env=False, data_path=tmp_path / "data",
                             environ={"TMI_PROVIDER_MODE": "live", "OPENAI_API_KEY": KEY,
                                      "GEMINI_API_KEY": "AIzaFakeGeminiKey123", "TMI_BUDGET_USD": "5"})
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    db = Database(tmp_path / "state.db")
    gate = Gate(settings, db)
    yield settings, db, gate
    db.close()


def _img(path, size=(10, 10)):
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, (200, 10, 10)).save(path)
    return path


def _granted(gate, provider, amount=1.0):
    row = gate.request_spend(provider=provider, operation="vision_analyze", amount_usd=amount)
    gate.grant(row["id"])
    return row["id"]


class Fake:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": headers,
                           "body": json.loads(body) if body else None})
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _json(data, status=200):
    return HttpResponse(status, {}, json.dumps(data).encode())


OPENAI_OK = {"choices": [{"message": {"content": "a red square"}}]}
TAGS = {"models": [{"name": "qwen2.5:7b", "capabilities": ["completion", "tools"]},
                   {"name": "llava:latest", "capabilities": ["completion", "vision"]}]}
OLLAMA_OK = {"model": "llava:latest", "message": {"role": "assistant", "content": "local answer"}}


def test_openai_request_shape(env):
    settings, db, gate = env
    img = _img(settings.data_dir / "a.png")
    fake = Fake(_json(OPENAI_OK))
    out = vision.analyze_image(settings, gate, fake, image_paths=[str(img)], question="what?",
                               provider="openai", approval_id=_granted(gate, "openai"))
    assert out["text"] == "a red square" and out["provider"] == "openai" and out["fallback_notice"] == ""
    call = fake.calls[0]
    assert call["url"] == vision.OPENAI_URL
    content = call["body"]["messages"][0]["content"]
    assert content[0] == {"type": "text", "text": "what?"}
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert call["body"]["model"] == vision.OPENAI_VISION_MODEL_DEFAULT


def test_gemini_request_shape(env):
    settings, db, gate = env
    img = _img(settings.data_dir / "a.png")
    fake = Fake(_json({"candidates": [{"content": {"parts": [{"text": "gem"}]}}]}))
    out = vision.analyze_image(settings, gate, fake, image_paths=[img], question="q",
                               provider="gemini", approval_id=_granted(gate, "gemini"))
    assert out["text"] == "gem"
    call = fake.calls[0]
    assert "generateContent" in call["url"] and call["headers"]["x-goog-api-key"]
    parts = call["body"]["contents"][0]["parts"]
    assert parts[1]["inline_data"]["mime_type"] == "image/png"
    assert base64.b64decode(parts[1]["inline_data"]["data"]) == img.read_bytes()


def test_resize_large_image(env):
    settings, db, gate = env
    img = _img(settings.data_dir / "big.png", size=(4000, 2000))
    fake = Fake(_json(OPENAI_OK))
    vision.analyze_image(settings, gate, fake, image_paths=[img], question="q", provider="openai",
                         approval_id=_granted(gate, "openai"))
    url = fake.calls[0]["body"]["messages"][0]["content"][1]["image_url"]["url"]
    assert url.startswith("data:image/jpeg;base64,")
    sent = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1])))
    assert max(sent.size) == vision.MAX_SIDE and sent.format == "JPEG"


def test_image_limit_and_path_restriction(env, tmp_path):
    settings, db, gate = env
    imgs = [_img(settings.data_dir / f"{i}.png") for i in range(6)]
    fake = Fake()
    with pytest.raises(vision.VisionError, match="At most 5"):
        vision.analyze_image(settings, gate, fake, image_paths=imgs, question="q", provider="openai")
    outside = _img(tmp_path / "outside" / "x.png")
    with pytest.raises(vision.VisionError, match="outside"):
        vision.analyze_image(settings, gate, fake, image_paths=[outside], question="q", provider="openai")
    txt = settings.data_dir / "notes.txt"
    txt.write_text("hi")
    with pytest.raises(vision.VisionError, match="Not an image"):
        vision.analyze_image(settings, gate, fake, image_paths=[txt], question="q", provider="openai")
    with pytest.raises(vision.VisionError, match="outside"):
        vision.TOOLS[0]["handler"]({"settings": settings, "gate": gate, "transport": fake},
                                   {"image_paths": [str(outside)], "question": "q", "attachment_paths": [str(outside)]})
    assert fake.calls == []
    # explicit attachment path via ctx is allowed
    fake = Fake(_json(OPENAI_OK))
    out = vision.TOOLS[0]["handler"]({"settings": settings, "gate": gate, "transport": fake,
                                      "allowed_paths": [str(outside)]},
                                     {"image_paths": [str(outside)], "question": "q", "provider": "openai",
                                      "approval_id": _granted(gate, "openai")})
    assert out["text"] == "a red square"


def test_gating_blocks_without_approval(env):
    settings, db, gate = env
    img = _img(settings.data_dir / "a.png")
    fake = Fake()
    with pytest.raises(ApprovalRequired):
        vision.analyze_image(settings, gate, fake, image_paths=[img], question="q", provider="openai")
    assert fake.calls == []
    assert vision.estimate_cost(settings, "openai", 2) > 0


@pytest.mark.parametrize("failure", [_json({"error": "x"}, 429), _json({"error": "x"}, 503),
                                     _json({"error": "x"}, 401), TimeoutError("timed out")])
def test_fallback_to_ollama_with_notice(env, failure):
    settings, db, gate = env
    P._STATUS_CACHE.clear()
    img = _img(settings.data_dir / "a.png")
    fake = Fake(failure, _json(TAGS), _json(OLLAMA_OK))
    out = vision.analyze_image(settings, gate, fake, image_paths=[img], question="q", provider="openai",
                               approval_id=_granted(gate, "openai"))
    assert out["provider"] == "ollama" and out["text"] == "local answer"
    assert "OpenAI failed" in out["fallback_notice"]
    body = fake.calls[2]["body"]
    assert body["model"] == "llava:latest" and body["messages"][0]["images"]
    assert fake.calls[2]["url"].endswith("/api/chat")


def test_no_fallback_on_400(env):
    settings, db, gate = env
    img = _img(settings.data_dir / "a.png")
    fake = Fake(_json({"error": "bad"}, 400))
    with pytest.raises(Exception, match="HTTP 400"):
        vision.analyze_image(settings, gate, fake, image_paths=[img], question="q", provider="openai",
                             approval_id=_granted(gate, "openai"))


def test_ollama_without_vision_model_errors(env):
    settings, db, gate = env
    img = _img(settings.data_dir / "a.png")
    fake = Fake(_json({"models": [{"name": "qwen2.5:7b"}]}))
    with pytest.raises(Exception, match="No Ollama vision model"):
        vision.analyze_image(settings, gate, fake, image_paths=[img], question="q", provider="ollama")


def test_ocr_and_screenshot_graceful(env, monkeypatch):
    settings, db, gate = env
    img = _img(settings.data_dir / "a.png")
    fake = Fake(_json(TAGS), _json(OLLAMA_OK))
    out = vision.ocr(settings, gate, fake, image_path=img, provider="ollama")
    assert out["text"] == "local answer" and fake.calls[1]["body"]["messages"][0]["content"] == vision.OCR_PROMPT
    import tmi.tools.browser_control as bc

    def boom():
        raise RuntimeError("no browser")
    monkeypatch.setattr(bc, "get_session", boom)
    res = vision.screenshot_and_ask(settings, gate, Fake(), question="q")
    assert res["available"] is False
    assert [t["name"] for t in vision.TOOLS] == ["vision_analyze", "vision_ocr"]


def test_vision_model_chosen_by_capability_not_name(env):
    """A vision model with an unfamiliar name is picked via /api/show capabilities; qwen2.5 is rejected."""
    settings, db, gate = env
    tags = _json({"models": [{"name": "qwen2.5:7b"}, {"name": "gemma3:4b"}]})  # older /api/tags: no capabilities
    fake = Fake(tags, _json({"capabilities": ["completion", "tools"]}), _json({"capabilities": ["completion", "vision"]}))
    assert vision.ollama_vision_model(settings, fake) == "gemma3:4b"
    assert fake.calls[1]["url"].endswith("/api/show") and fake.calls[1]["body"] == {"model": "qwen2.5:7b"}


def test_vision_capability_overrides_name(env):
    """A model named like a candidate but reporting no vision capability is not used."""
    settings, db, gate = env
    fake = Fake(_json({"models": [{"name": "llava:latest", "capabilities": ["completion"]}]}))
    with pytest.raises(Exception, match="No Ollama vision model"):
        vision.ollama_vision_model(settings, fake)

import base64
import json
from pathlib import Path

import pytest

from tmi.config import load_settings
from tmi.db import Database
from tmi.errors import ApprovalRequired, BudgetExceeded, ProviderError, ProviderModeError
from tmi.gate import Gate
from tmi.http_client import HttpResponse
from tmi.tools import image_gen

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
KEY = "sk-testsecretkey123456"


@pytest.fixture
def env(tmp_path):
    settings = load_settings(tmp_path, use_process_env=False, data_path=tmp_path / "data",
                             environ={"TMI_PROVIDER_MODE": "live", "OPENAI_API_KEY": KEY,
                                      "GEMINI_API_KEY": "AIzaFakeGeminiKey123", "TMI_BUDGET_USD": "5"})
    db = Database(tmp_path / "state.db")
    gate = Gate(settings, db)
    yield settings, db, gate
    db.close()


def _granted(gate, provider, amount=1.0, operation="image_generate"):
    row = gate.request_spend(provider=provider, operation=operation, amount_usd=amount)
    gate.grant(row["id"])
    return row["id"]


class Fake:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": headers, "body": body})
        return self.responses.pop(0)


def _json(data, status=200):
    return HttpResponse(status, {}, json.dumps(data).encode())


def test_no_request_without_approval(env):
    settings, db, gate = env
    fake = Fake()
    with pytest.raises(ApprovalRequired):
        image_gen.generate(settings, gate, fake, prompt="a cat")
    pending = gate.request_spend(provider="openai", operation="image_generate", amount_usd=1)["id"]
    with pytest.raises(ApprovalRequired):
        image_gen.generate(settings, gate, fake, prompt="a cat", approval_id=pending)
    small = _granted(gate, "openai", amount=0.01)
    with pytest.raises(BudgetExceeded):
        image_gen.generate(settings, gate, fake, prompt="a cat", approval_id=small)
    assert fake.calls == []


def test_reference_upload_refuses_unregistered_file(env, tmp_path):
    settings, _, gate = env
    outside = tmp_path / "outside.png"
    outside.write_bytes(PNG)
    fake = Fake()
    with pytest.raises(ValueError, match="outside the registered"):
        image_gen.edit(settings, gate, fake, image_path=str(outside), prompt="change color",
                       approval_id=_granted(gate, "openai", operation="image_edit"))
    with pytest.raises(ValueError, match="outside the registered"):
        image_gen.generate(settings, gate, fake, prompt="reference", provider="gemini",
                           reference_image=str(outside), approval_id=_granted(gate, "gemini"))
    assert fake.calls == []
    assert image_gen.validate_reference_image(settings, str(outside), [outside]) == outside.resolve()


def test_mock_mode_refuses(tmp_path):
    settings = load_settings(tmp_path, use_process_env=False, environ={"OPENAI_API_KEY": KEY})
    db = Database(tmp_path / "s.db")
    fake = Fake()
    with pytest.raises(ProviderModeError):
        image_gen.generate(settings, Gate(settings, db), fake, prompt="x", approval_id="abc")
    assert fake.calls == []
    db.close()


def test_openai_generate_saves_pngs_and_ledger(env):
    settings, db, gate = env
    approval = _granted(gate, "openai")
    b64 = base64.b64encode(PNG).decode()
    fake = Fake(_json({"data": [{"b64_json": b64}, {"b64_json": b64}]}))
    result = image_gen.generate(settings, gate, fake, prompt="a cat", n=2, approval_id=approval)
    assert len(result["paths"]) == 2
    for p in result["paths"]:
        path = Path(p)
        assert path.read_bytes() == PNG
        assert path.parent.parent.name == "images" and path.parent.parent.parent.name == "media"
        meta = json.loads(path.with_suffix(".json").read_text())
        assert meta["model"] == "gpt-image-2.5-flare"
    sent = json.loads(fake.calls[0]["body"])
    assert sent == {"model": "gpt-image-2.5-flare", "prompt": "a cat", "size": "1024x1024", "n": 2}
    assert db.spent_usd() == pytest.approx(image_gen.estimate_cost(settings, "openai", 2))
    assert db.get_approval(approval)["status"] == "consumed"
    assert KEY not in json.dumps(result)


def test_model_id_configurable(env):
    settings, db, gate = env
    settings.models["openai_image"] = "gpt-image-2.6-flare"
    fake = Fake(_json({"data": [{"b64_json": base64.b64encode(PNG).decode()}]}))
    image_gen.generate(settings, gate, fake, prompt="x", approval_id=_granted(gate, "openai"))
    assert json.loads(fake.calls[0]["body"])["model"] == "gpt-image-2.6-flare"


def test_retired_image_model_is_blocked_before_paid_request(env):
    settings, db, gate = env
    settings.models["openai_image"] = "gpt-image-1"
    fake = Fake()
    approval = _granted(gate, "openai")
    with pytest.raises(ProviderError, match="retired"):
        image_gen.generate(settings, gate, fake, prompt="a cat", approval_id=approval)
    assert not fake.calls and db.get_approval(approval)["status"] == "granted"


def test_invalid_image_model_error_is_actionable(env):
    settings, db, gate = env
    fake = Fake(_json({"error": {"message": "The model does not exist", "param": "model",
                                 "code": "invalid_value"}}, status=400))
    with pytest.raises(ProviderError, match="Settings > Providers"):
        image_gen.generate(settings, gate, fake, prompt="a cat", approval_id=_granted(gate, "openai"))


def test_gemini_generate_with_reference(env, tmp_path):
    settings, db, gate = env
    ref = settings.data_dir / "ref.png"
    ref.parent.mkdir(parents=True, exist_ok=True)
    ref.write_bytes(PNG)
    fake = Fake(_json({"candidates": [{"content": {"parts": [
        {"text": "here"}, {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(PNG).decode()}}]}}]}))
    result = image_gen.generate(settings, gate, fake, prompt="x", provider="gemini", reference_image=str(ref),
                                approval_id=_granted(gate, "gemini"))
    assert Path(result["paths"][0]).read_bytes() == PNG
    parts = json.loads(fake.calls[0]["body"])["contents"][0]["parts"]
    assert parts[1]["inlineData"]["data"] == base64.b64encode(PNG).decode()
    assert ":generateContent" in fake.calls[0]["url"]


def test_edit_uses_multipart(env, tmp_path):
    settings, db, gate = env
    src = settings.data_dir / "in.png"
    src.parent.mkdir(parents=True, exist_ok=True)
    src.write_bytes(PNG)
    fake = Fake(_json({"data": [{"b64_json": base64.b64encode(PNG).decode()}]}))
    result = image_gen.edit(settings, gate, fake, image_path=str(src), prompt="make it blue",
                            approval_id=_granted(gate, "openai", operation="image_edit"))
    call = fake.calls[0]
    assert call["url"].endswith("/images/edits")
    assert call["headers"]["Content-Type"].startswith("multipart/form-data")
    assert b"make it blue" in call["body"] and PNG in call["body"]
    assert result["operation"] == "edit" and Path(result["paths"][0]).is_file()


def test_errors_surfaced_and_redacted(env):
    settings, db, gate = env
    approval = _granted(gate, "openai")
    fake = Fake(_json({"error": {"message": f"bad key {KEY}"}}, status=401))
    with pytest.raises(ProviderError) as exc:
        image_gen.generate(settings, gate, fake, prompt="x", approval_id=approval)
    assert "401" in str(exc.value) and KEY not in str(exc.value)
    assert db.get_approval(approval)["status"] == "consumed"

    fake = Fake(_json({"data": []}))
    with pytest.raises(ProviderError):
        image_gen.generate(settings, gate, fake, prompt="x", approval_id=_granted(gate, "openai"))


def test_tools_registry(env):
    settings, db, gate = env
    names = {tool["name"] for tool in image_gen.TOOLS}
    assert names == {"image_generate", "image_edit", "image_estimate_cost"}
    for tool in image_gen.TOOLS:
        assert callable(tool["handler"]) and tool["parameters"]["type"] == "object"
    fake = Fake(_json({"data": [{"b64_json": base64.b64encode(PNG).decode()}]}))
    tool = next(t for t in image_gen.TOOLS if t["name"] == "image_generate")
    out = tool["handler"]({"settings": settings, "gate": gate, "transport": fake},
                          {"prompt": "x", "approval_id": _granted(gate, "openai")})
    assert Path(out["paths"][0]).is_file()

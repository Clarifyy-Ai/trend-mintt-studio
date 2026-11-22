import json
import shutil
import threading
from pathlib import Path

import pytest

from tmi.config import load_settings
from tmi.db import Database
from tmi.errors import ApprovalRequired, ProviderError
from tmi.gate import Gate
from tmi.http_client import HttpResponse
from tmi.tools import video_gen

KEY = "rw-secret-runway-key-123456"
MP4 = b"\x00\x00\x00\x18ftypmp42fake-video-bytes"


@pytest.fixture
def env(tmp_path, monkeypatch):
    settings = load_settings(tmp_path, use_process_env=False, data_path=tmp_path / "data",
                             environ={"TMI_PROVIDER_MODE": "live", "RUNWAY_API_KEY": KEY,
                                      "KLING_API_KEY": "kling-secret-xyz", "TMI_BUDGET_USD": "5"})
    db = Database(tmp_path / "state.db")
    monkeypatch.setattr(video_gen, "_probe", lambda path: None)
    yield settings, db, Gate(settings, db)
    db.close()


def _granted(gate, provider, amount=1.0, operation="text_to_video"):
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
        video_gen.text_to_video(settings, gate, fake, prompt="waves")
    assert fake.calls == []


def test_image_to_video_refuses_unregistered_file(env, tmp_path):
    settings, _, gate = env
    outside = tmp_path / "outside.png"
    outside.write_bytes(b"png")
    fake = Fake()
    with pytest.raises(ValueError, match="outside the registered"):
        video_gen.image_to_video(settings, gate, fake, image_path=str(outside), provider="kling",
                                 approval_id=_granted(gate, "kling", operation="image_to_video"))
    assert fake.calls == []


def test_runway_create_poll_download(env):
    settings, db, gate = env
    approval = _granted(gate, "runway")
    fake = Fake(
        _json({"id": "task1"}),
        _json({"id": "task1", "status": "PENDING"}),
        _json({"id": "task1", "status": "RUNNING"}),
        _json({"id": "task1", "status": "SUCCEEDED", "output": ["https://cdn.example/v.mp4"]}),
        HttpResponse(200, {}, MP4),
    )
    sleeps = []
    result = video_gen.text_to_video(settings, gate, fake, prompt="waves", approval_id=approval,
                                     poll_interval_s=2, sleep=sleeps.append)
    assert Path(result["path"]).read_bytes() == MP4
    assert Path(result["path"]).parent.parent.name == "videos"
    assert Path(result["metadata_path"]).is_file()
    assert result["polls"] == 3 and sleeps == [2, 2]
    assert fake.calls[0]["url"].endswith("/v1/text_to_video")
    assert fake.calls[1]["url"].endswith("/v1/tasks/task1")
    assert fake.calls[-1]["headers"] == {}  # key never sent to the CDN
    assert db.spent_usd() == pytest.approx(video_gen.estimate_cost(settings, "runway"))
    assert db.get_approval(approval)["status"] == "consumed"


def test_kling_image_to_video(env, tmp_path):
    settings, db, gate = env
    img = settings.data_dir / "a.png"
    img.parent.mkdir(parents=True, exist_ok=True)
    img.write_bytes(b"png")
    fake = Fake(
        _json({"code": 0, "data": {"task_id": "k1", "task_status": "submitted"}}),
        _json({"data": {"task_id": "k1", "task_status": "succeed",
                        "task_result": {"videos": [{"url": "https://cdn.example/k.mp4"}]}}}),
        HttpResponse(200, {}, MP4),
    )
    result = video_gen.image_to_video(settings, gate, fake, image_path=str(img), provider="kling",
                                      approval_id=_granted(gate, "kling", operation="image_to_video"), sleep=lambda s: None)
    assert result["task_id"] == "k1" and Path(result["path"]).is_file()
    assert "image2video" in fake.calls[0]["url"] and fake.calls[1]["url"].endswith("/k1")


AK, SK = "ak-test-access", "sk-test-secret-987"


def _kling_env(tmp_path, monkeypatch, **extra):
    environ = {"TMI_PROVIDER_MODE": "live", "TMI_BUDGET_USD": "5", **extra}
    settings = load_settings(tmp_path, use_process_env=False, data_path=tmp_path / "data", environ=environ)
    db = Database(tmp_path / "state.db")
    monkeypatch.setattr(video_gen, "_probe", lambda path: None)
    return settings, db, Gate(settings, db)


def _b64d(part):
    import base64
    return base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))


def _kling_ok(task="k9"):
    return (
        _json({"code": 0, "data": {"task_id": task, "task_status": "submitted"}}),
        _json({"data": {"task_id": task, "task_status": "processing"}}),
        _json({"data": {"task_id": task, "task_status": "succeed",
                        "task_result": {"videos": [{"url": "https://cdn.example/k.mp4"}]}}}),
        HttpResponse(200, {}, MP4),
    )


def test_kling_jwt_text_to_video(tmp_path, monkeypatch):
    import hashlib, hmac, time as _t
    monkeypatch.delenv("TMI_KLING_BASE_URL", raising=False)
    settings, db, gate = _kling_env(tmp_path, monkeypatch, KLING_ACCESS_KEY=AK, KLING_SECRET_KEY=SK,
                                    KLING_API_KEY="legacy-should-not-be-used")
    fake = Fake(*_kling_ok())
    result = video_gen.text_to_video(settings, gate, fake, prompt="waves", provider="kling",
                                     approval_id=_granted(gate, "kling"), sleep=lambda s: None)
    db.close()
    assert result["task_id"] == "k9"
    assert fake.calls[0]["url"] == "https://api-singapore.klingai.com/v1/videos/text2video"
    assert fake.calls[1]["url"] == "https://api-singapore.klingai.com/v1/videos/text2video/k9"
    body = json.loads(fake.calls[0]["body"])
    assert body["model_name"] == "kling-v2-1" and body["prompt"] == "waves"
    auth = fake.calls[0]["headers"]["Authorization"]
    assert auth.startswith("Bearer ") and "legacy" not in auth
    token = auth[len("Bearer "):]
    h, p, s = token.split(".")
    assert json.loads(_b64d(h)) == {"alg": "HS256", "typ": "JWT"}
    payload = json.loads(_b64d(p))
    now = int(_t.time())
    assert payload["iss"] == AK
    assert abs(payload["exp"] - (now + 1800)) <= 5 and abs(payload["nbf"] - (now - 5)) <= 5
    expected = hmac.new(SK.encode(), f"{h}.{p}".encode(), hashlib.sha256).digest()
    assert _b64d(s) == expected
    assert SK not in token
    assert fake.calls[-1]["headers"] == {}


def test_kling_jwt_deterministic():
    token = video_gen.kling_jwt(AK, SK, now=1000)
    payload = json.loads(_b64d(token.split(".")[1]))
    assert payload == {"iss": AK, "exp": 2800, "nbf": 995}


def test_kling_image2video_polling_url_and_base_override(tmp_path, monkeypatch):
    monkeypatch.setenv("TMI_KLING_BASE_URL", "https://api.klingai.com/")
    settings, db, gate = _kling_env(tmp_path, monkeypatch, KLING_ACCESS_KEY=AK, KLING_SECRET_KEY=SK)
    img = settings.data_dir / "a.png"
    img.parent.mkdir(parents=True, exist_ok=True)
    img.write_bytes(b"png")
    fake = Fake(*_kling_ok("i7"))
    video_gen.image_to_video(settings, gate, fake, image_path=str(img), provider="kling",
                             approval_id=_granted(gate, "kling", operation="image_to_video"), sleep=lambda s: None)
    db.close()
    assert fake.calls[0]["url"] == "https://api.klingai.com/v1/videos/image2video"
    assert fake.calls[1]["url"] == "https://api.klingai.com/v1/videos/image2video/i7"
    assert fake.calls[2]["url"] == "https://api.klingai.com/v1/videos/image2video/i7"


def test_kling_legacy_single_key_raw_bearer(tmp_path, monkeypatch):
    monkeypatch.delenv("TMI_KLING_BASE_URL", raising=False)
    settings, db, gate = _kling_env(tmp_path, monkeypatch, KLING_API_KEY="legacy-raw-token")
    fake = Fake(*_kling_ok())
    video_gen.text_to_video(settings, gate, fake, prompt="x", provider="kling",
                            approval_id=_granted(gate, "kling"), sleep=lambda s: None)
    db.close()
    assert fake.calls[0]["headers"]["Authorization"] == "Bearer legacy-raw-token"


def test_kling_missing_keys_sends_nothing(tmp_path, monkeypatch):
    from tmi.errors import MissingCredential
    settings, db, gate = _kling_env(tmp_path, monkeypatch, KLING_ACCESS_KEY=AK)
    fake = Fake()
    with pytest.raises(MissingCredential):
        video_gen.text_to_video(settings, gate, fake, prompt="x", provider="kling",
                                approval_id=_granted(gate, "kling"))
    db.close()
    assert fake.calls == []


def test_kling_error_redacts_secret(tmp_path, monkeypatch):
    settings, db, gate = _kling_env(tmp_path, monkeypatch, KLING_ACCESS_KEY=AK, KLING_SECRET_KEY=SK)
    fake = Fake(_json({"error": f"bad {SK} {AK}"}, status=401))
    with pytest.raises(ProviderError) as exc:
        video_gen.text_to_video(settings, gate, fake, prompt="x", provider="kling",
                                approval_id=_granted(gate, "kling"))
    db.close()
    assert SK not in str(exc.value) and AK not in str(exc.value)


def test_failed_task_surfaces_error(env):
    settings, db, gate = env
    fake = Fake(_json({"id": "t"}), _json({"status": "FAILED", "failure": "content policy"}))
    with pytest.raises(ProviderError, match="content policy"):
        video_gen.text_to_video(settings, gate, fake, prompt="x", approval_id=_granted(gate, "runway"),
                                sleep=lambda s: None)


def test_http_error_redacted(env):
    settings, db, gate = env
    fake = Fake(_json({"error": f"bad {KEY}"}, status=401))
    with pytest.raises(ProviderError) as exc:
        video_gen.text_to_video(settings, gate, fake, prompt="x", approval_id=_granted(gate, "runway"))
    assert KEY not in str(exc.value)


def test_timeout_cancels(env):
    settings, db, gate = env
    fake = Fake(_json({"id": "t"}), _json({"status": "RUNNING"}), HttpResponse(204, {}, b""))
    with pytest.raises(ProviderError, match="timed out"):
        video_gen.text_to_video(settings, gate, fake, prompt="x", approval_id=_granted(gate, "runway"),
                                timeout_s=0, sleep=lambda s: None)
    assert fake.calls[-1]["method"] == "DELETE"


def test_cancel_event(env):
    settings, db, gate = env
    cancel = threading.Event()
    fake = Fake(_json({"id": "t"}), _json({"status": "RUNNING"}), HttpResponse(204, {}, b""))
    with pytest.raises(video_gen.VideoCancelled):
        video_gen.text_to_video(settings, gate, fake, prompt="x", approval_id=_granted(gate, "runway"),
                                cancel_event=cancel, sleep=lambda s: cancel.set())
    assert fake.calls[-1]["method"] == "DELETE"


def test_qc_failure_surfaced(env, monkeypatch):
    settings, db, gate = env
    monkeypatch.setattr(video_gen, "_probe", lambda p: {"passed": False, "checks": [
        {"id": "probe", "passed": False, "detail": "invalid data"}]})
    fake = Fake(_json({"id": "t"}), _json({"status": "SUCCEEDED", "output": ["https://x/v.mp4"]}),
                HttpResponse(200, {}, MP4))
    with pytest.raises(ProviderError, match="QC"):
        video_gen.text_to_video(settings, gate, fake, prompt="x", approval_id=_granted(gate, "runway"))


def test_tools_registry():
    assert {t["name"] for t in video_gen.TOOLS} == {
        "video_text_to_video", "video_image_to_video", "video_slideshow", "video_estimate_cost"}
    assert all(callable(t["handler"]) for t in video_gen.TOOLS)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_slideshow_ffmpeg(tmp_path):
    from PIL import Image
    settings = load_settings(tmp_path, use_process_env=False, data_path=tmp_path / "data")
    imgs = []
    for i, color in enumerate(["red", "blue"]):
        p = tmp_path / f"{i}.png"
        Image.new("RGB", (320, 240), color).save(p)
        imgs.append(str(p))
    result = video_gen.slideshow_video(settings, imgs, duration=1.0, size="320x240")
    assert Path(result["path"]).stat().st_size > 0
    if shutil.which("ffprobe"):
        assert result["qc_passed"] is True
        assert result["qc"]["metadata"]["duration_s"] == pytest.approx(2.0, abs=0.3)

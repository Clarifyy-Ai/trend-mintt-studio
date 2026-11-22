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


def _granted(gate, provider, amount=1.0):
    row = gate.request_spend(provider=provider, operation="video", amount_usd=amount)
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
    img = tmp_path / "a.png"
    img.write_bytes(b"png")
    fake = Fake(
        _json({"code": 0, "data": {"task_id": "k1", "task_status": "submitted"}}),
        _json({"data": {"task_id": "k1", "task_status": "succeed",
                        "task_result": {"videos": [{"url": "https://cdn.example/k.mp4"}]}}}),
        HttpResponse(200, {}, MP4),
    )
    result = video_gen.image_to_video(settings, gate, fake, image_path=str(img), provider="kling",
                                      approval_id=_granted(gate, "kling"), sleep=lambda s: None)
    assert result["task_id"] == "k1" and Path(result["path"]).is_file()
    assert "image2video" in fake.calls[0]["url"] and fake.calls[1]["url"].endswith("/k1")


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

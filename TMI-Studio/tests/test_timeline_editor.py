"""Timeline editor: model ops, undo/redo, path safety, music license, render, endpoints."""

from web_auth import authorize
import json
import shutil
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from tmi import timeline_editor as tl

ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required")


def _clip(path, dur=2.0, color="red", audio=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    args = ["ffmpeg", "-hide_banner", "-y", "-f", "lavfi", "-i", f"color=c={color}:s=320x180:r=30:d={dur}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency=440:duration={dur}"]
    args += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-shortest", str(path)]
    subprocess.run(args, check=True, capture_output=True)
    return path


def _tone(path, dur=6.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-hide_banner", "-y", "-f", "lavfi", "-i", f"sine=frequency=220:duration={dur}",
                    str(path)], check=True, capture_output=True)
    return path


@pytest.fixture
def data(tmp_path):
    d = tmp_path / "data"
    _clip(d / "media" / "a.mp4", color="red")
    _clip(d / "media" / "b.mp4", color="blue", audio=False)
    _tone(d / "media" / "music.wav")
    return d


@ffmpeg
def test_ops_and_undo_redo(data):
    t = tl.create(data, "T")
    tid = t["id"]
    v = tl.mutate(data, tid, {"op": "add_clip", "path": "media/a.mp4"})
    v = tl.mutate(data, tid, {"op": "add_clip", "path": "media/b.mp4"})
    st = v["state"]
    assert len(st["clips"]) == 2 and st["transitions"] == [None]
    a, b = st["clips"]
    v = tl.mutate(data, tid, {"op": "move_clip", "clip_id": b["id"], "index": 0})
    assert [c["id"] for c in v["state"]["clips"]] == [b["id"], a["id"]]
    v = tl.mutate(data, tid, {"op": "trim_clip", "clip_id": a["id"], "in": 0.5, "out": 1.5})
    assert v["duration"] == pytest.approx(3.0)
    v = tl.mutate(data, tid, {"op": "set_transition", "index": 0, "transition": {"type": "fade", "duration": 0.5}})
    assert v["duration"] == pytest.approx(2.5)
    with pytest.raises(tl.TimelineError):
        tl.mutate(data, tid, {"op": "set_transition", "index": 0, "transition": {"type": "fade", "duration": 1.5}})
    v = tl.mutate(data, tid, {"op": "add_text", "text": "నమస్కారం", "start": 0.2, "duration": 1})
    assert v["state"]["texts"][0]["text"] == "నమస్కారం"
    v = tl.mutate(data, tid, {"op": "undo"})
    assert v["state"]["texts"] == [] and v["can_redo"]
    v = tl.mutate(data, tid, {"op": "redo"})
    assert len(v["state"]["texts"]) == 1
    v = tl.mutate(data, tid, {"op": "remove_clip", "clip_id": b["id"]})
    assert len(v["state"]["clips"]) == 1 and v["state"]["transitions"] == []
    for _ in range(60):
        tl.mutate(data, tid, {"op": "rename", "name": "x"})
    assert len(tl.load(data, tid)["past"]) == tl.HISTORY_CAP


@ffmpeg
def test_path_validation_rejects_outside(data, tmp_path):
    outside = _clip(tmp_path / "outside.mp4")
    tid = tl.create(data)["id"]
    for bad in (str(outside), "../outside.mp4", "media/../../outside.mp4", "timelines/x.mp4", "media/nope.mp4"):
        with pytest.raises(tl.TimelineError):
            tl.mutate(data, tid, {"op": "add_clip", "path": bad})
    with pytest.raises(tl.TimelineError):
        tl.mutate(data, tid, {"op": "set_look", "look": {"lut": {"path": "../../x.cube"}}})


@ffmpeg
def test_music_requires_license(data):
    tid = tl.create(data)["id"]
    with pytest.raises(tl.TimelineError, match="license"):
        tl.mutate(data, tid, {"op": "set_music", "path": "media/music.wav", "license": "  "})
    v = tl.mutate(data, tid, {"op": "set_music", "path": "media/music.wav", "license": "own", "duck_db": -10})
    assert v["state"]["music"]["license"] == "own"


@ffmpeg
def test_render_full_pipeline(data):
    tid = tl.create(data)["id"]
    tl.mutate(data, tid, {"op": "add_clip", "path": "media/a.mp4"})
    tl.mutate(data, tid, {"op": "add_clip", "path": "media/b.mp4"})
    tl.mutate(data, tid, {"op": "set_transition", "index": 0, "transition": {"type": "dissolve", "duration": 0.5}})
    tl.mutate(data, tid, {"op": "add_text", "text": "Hello తెలుగు", "start": 0.2, "duration": 1.5})
    tl.mutate(data, tid, {"op": "set_look", "look": {"grade": {"preset": next(iter(tl.effects.GRADE_PRESETS)), "intensity": 0.6},
                                                    "vignette": {"strength": 0.3}}})
    tl.mutate(data, tid, {"op": "set_music", "path": "media/music.wav", "license": "royalty-free: test"})
    tl.mutate(data, tid, {"op": "set_output", "preset": "draft_360p"})
    steps = []
    res = tl.render(data, tid, progress=lambda d, t, m: steps.append((d, t, m)))
    out = data / res["path"]
    assert res["path"].startswith("media/timeline/") and out.name == "v001.mp4" and res["qc_passed"]
    probe = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width",
                                       "-of", "json", str(out)], capture_output=True, check=True).stdout)
    assert abs(float(probe["format"]["duration"]) - 3.5) < 0.3
    assert {s["codec_type"] for s in probe["streams"]} == {"video", "audio"}
    assert json.loads(out.with_suffix(".json").read_text(encoding="utf-8"))["music_license"] == "royalty-free: test"
    assert steps[-1][0] == steps[-1][1]
    assert tl.render(data, tid)["version"] == "v002"


@ffmpeg
def test_youtube_delivery_cpu_audio_master_and_qc(data):
    from tmi import audio_mix

    tid = tl.create(data)["id"]
    clip = tl.mutate(data, tid, {"op": "add_clip", "path": "media/a.mp4"})["state"]["clips"][0]
    tl.mutate(data, tid, {"op": "trim_clip", "clip_id": clip["id"], "out": 0.8})
    tl.mutate(data, tid, {"op": "set_output", "preset": "youtube_1080p", "use_gpu": False})
    result = tl.render(data, tid)
    assert result["qc_passed"] and result["encoder"] == "libx264"
    record = json.loads((data / result["path"]).with_suffix(".json").read_text(encoding="utf-8"))
    assert record["qc"]["passed"] and record["qc"]["metadata"]["width"] == 1920
    assert record["qc"]["metadata"]["height"] == 1080
    assert abs(record["audio_report"]["loudness"]["integrated_lufs"] + 14) <= 1.0
    assert record["audio_report"]["loudness"]["true_peak_dbtp"] <= -1.5
    assert audio_mix.measure_loudness(data / result["path"])["true_peak_dbtp"] <= -1.5


@ffmpeg
def test_silent_source_still_renders_with_audio_stream(data):
    tid = tl.create(data)["id"]
    clip = tl.mutate(data, tid, {"op": "add_clip", "path": "media/b.mp4"})["state"]["clips"][0]
    tl.mutate(data, tid, {"op": "trim_clip", "clip_id": clip["id"], "out": 0.5})
    tl.mutate(data, tid, {"op": "set_output", "preset": "draft_360p"})
    result = tl.render(data, tid)
    record = json.loads((data / result["path"]).with_suffix(".json").read_text(encoding="utf-8"))
    assert result["qc_passed"] and record["qc"]["metadata"]["has_audio"]
    assert record["audio_report"]["status"] == "silent"


@ffmpeg
def test_shorts_delivery_cpu_shape_and_codec(data):
    tid = tl.create(data)["id"]
    clip = tl.mutate(data, tid, {"op": "add_clip", "path": "media/a.mp4"})["state"]["clips"][0]
    tl.mutate(data, tid, {"op": "trim_clip", "clip_id": clip["id"], "out": 0.5})
    tl.mutate(data, tid, {"op": "set_output", "preset": "shorts_1080x1920", "use_gpu": False})
    result = tl.render(data, tid)
    record = json.loads((data / result["path"]).with_suffix(".json").read_text(encoding="utf-8"))
    assert result["qc_passed"] and result["encoder"] == "libx264"
    assert (record["qc"]["metadata"]["width"], record["qc"]["metadata"]["height"]) == (1080, 1920)
    assert record["qc"]["metadata"]["video_codec"] == "h264"


@ffmpeg
def test_render_runs_in_background_job(data, tmp_path):
    from tmi.studio import Studio
    from tmi.web.routes_timeline import JOB_KIND, _ensure_handler

    tid = tl.create(data)["id"]
    clip = tl.mutate(data, tid, {"op": "add_clip", "path": "media/a.mp4"})["state"]["clips"][0]
    tl.mutate(data, tid, {"op": "trim_clip", "clip_id": clip["id"], "out": 0.5})
    tl.mutate(data, tid, {"op": "set_output", "preset": "draft_360p"})
    studio = Studio.open(project=tmp_path, data_path=data, use_process_env=False, start_workers=True)
    try:
        _ensure_handler(studio)
        job_id = studio.jobs.enqueue(JOB_KIND, {"timeline_id": tid}, lane="production")
        job = studio.jobs.wait(job_id, timeout=90)
        assert job["status"] == "done", job
        assert job["progress_total"] == job["progress_done"]
        assert (data / json.loads(job["result"])["path"]).is_file()
    finally:
        studio.close()


@ffmpeg
def test_failed_qc_does_not_publish_render(data, monkeypatch):
    from tmi import video_qc
    from tmi.errors import RenderError

    tid = tl.create(data)["id"]
    clip = tl.mutate(data, tid, {"op": "add_clip", "path": "media/a.mp4"})["state"]["clips"][0]
    tl.mutate(data, tid, {"op": "trim_clip", "clip_id": clip["id"], "out": 0.5})
    tl.mutate(data, tid, {"op": "set_output", "preset": "draft_360p"})

    def fail_qc(*args, **kwargs):
        raise RenderError("forced QC failure")

    monkeypatch.setattr(video_qc, "validate_video", fail_qc)
    with pytest.raises(RenderError, match="forced QC failure"):
        tl.render(data, tid)
    assert not tl.renders(data, tid)
    assert not list((data / "media" / "timeline" / tid).glob("*.partial.mp4"))


@pytest.fixture
def client(tmp_path, monkeypatch):
    from tmi.studio import Studio
    from tmi.web import server
    data = tmp_path / "data"
    monkeypatch.setenv("TMI_DATA_DIR", str(data))
    monkeypatch.delenv("TMI_ENV_FILE", raising=False)
    studio = Studio.open(project=tmp_path, data_path=data, use_process_env=False, start_workers=True)
    with TestClient(server.create_app(studio)) as c:
        authorize(c)
        c.data = data
        yield c
    studio.close()


@ffmpeg
def test_endpoints(client):
    d = client.data
    _clip(d / "media" / "a.mp4", dur=1.5)
    _clip(d / "media" / "b.mp4", dur=1.5, color="green")
    meta = client.get("/api/timelines").json()
    assert "hdr10" in meta["presets"] and meta["luts"]
    tid = client.post("/api/timelines", json={"name": "Web"}).json()["id"]
    assert client.post(f"/api/timelines/{tid}/render").status_code == 400
    r = client.post(f"/api/timelines/{tid}/ops", json={"op": "add_clip", "path": "media/a.mp4"})
    assert r.status_code == 200, r.text
    client.post(f"/api/timelines/{tid}/ops", json={"op": "add_clip", "path": "media/b.mp4"})
    assert client.post(f"/api/timelines/{tid}/ops", json={"op": "add_clip", "path": "C:/Windows/win.ini"}).status_code == 400
    assert client.post(f"/api/timelines/{tid}/undo").json()["state"]["clips"].__len__() == 1
    assert len(client.post(f"/api/timelines/{tid}/redo").json()["state"]["clips"]) == 2
    client.post(f"/api/timelines/{tid}/ops", json={"op": "set_output", "preset": "draft_360p"})
    assert client.get("/api/timelines/bad!").status_code in (400, 404)
    job = client.post(f"/api/timelines/{tid}/render").json()["job_id"]
    deadline = time.time() + 120
    while time.time() < deadline:
        j = client.get(f"/api/timeline-jobs/{job}").json()
        if j["status"] in ("done", "error", "cancelled"):
            break
        time.sleep(0.3)
    assert j["status"] == "done", j
    assert client.get(j["result"]["url"]).status_code == 200
    assert client.get(f"/api/timelines/{tid}").json()["renders"][0]["version"] == "v001"
    assert client.post(f"/api/timeline-jobs/{job}/cancel").status_code == 200
    up = client.post("/api/timeline-media", files={"file": ("c.mp4", (d / "media" / "a.mp4").read_bytes(), "video/mp4")})
    assert up.status_code == 200, up.text
    assert client.post(f"/api/timelines/{tid}/ops", json={"op": "add_clip", "path": up.json()["path"]}).status_code == 200
    assert client.delete(f"/api/timelines/{tid}").status_code == 200

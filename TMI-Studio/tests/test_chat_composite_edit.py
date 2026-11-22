"""An ordinary chat request executes one real versioned multi-step local edit."""

import shutil
import subprocess
from pathlib import Path

import pytest

from tmi.chat_edit import attach_edit_asset, attach_video, current_attachment, parse_edit_intent
from tmi.render import probe
from tmi.studio import Studio


def test_composite_intent_requires_explicit_supported_operations():
    request = "Make this video a vertical Reel, add my logo and subtitles"
    assert parse_edit_intent(request) == {"operation": "compose", "steps": [
        {"operation": "vertical"}, {"operation": "logo"}, {"operation": "subtitles"},
    ]}
    assert parse_edit_intent("Make this video cinematic with music") == {"operation": "unsupported"}


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required")
def test_chat_renders_vertical_logo_and_attached_subtitles(tmp_path):
    source = tmp_path / "source.mp4"
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
        "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-c:a", "aac", str(source),
    ], check=True)
    subtitles = tmp_path / "captions.srt"
    subtitles.write_text("1\n00:00:00,100 --> 00:00:01,700\nTrend Mintt test subtitle\n", encoding="utf-8")
    studio = Studio.open(data_path=tmp_path / "data", env_file=tmp_path / "missing.env",
                         use_process_env=False, start_workers=True)
    try:
        agent_id = studio.active_agent()["id"]
        attached = attach_video(studio, agent_id, source)
        asset = attach_edit_asset(studio, agent_id, subtitles, kind="subtitles")
        assert Path(asset["path"]).is_file()
        reply = studio.chat_now(agent_id, "Trim to 1 seconds, make this video a vertical Reel, add my logo and subtitles")
        job = studio.jobs.wait(reply["job_id"], timeout=180)
        assert job["status"] == "done", job.get("error")
        project = current_attachment(studio, agent_id)
        assert project["project_id"] == attached["project_id"]
        assert len(project["versions"]) == 1
        output = Path(project["active_video"])
        assert output.is_file() and output != source
        assert source.is_file()
        assert probe(output)["width"] == 1080
        assert probe(output)["height"] == 1920
        assert 0.8 < probe(output)["duration"] < 1.2
        assert project["versions"][0]["qc"]["passed"]
        assert Path(project["versions"][0]["qc_file"]).is_file()
    finally:
        studio.close()

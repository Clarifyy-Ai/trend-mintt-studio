import shutil
import subprocess
from pathlib import Path

import pytest

from tmi.chat_edit import (attach_video, current_attachment, list_edit_projects,
                           parse_edit_intent, select_edit_project)
from tmi.studio import Studio
from tmi.render import probe


def test_natural_language_edit_intents():
    assert parse_edit_intent("Remove the middle portion between 30 and 45 seconds") == {
        "operation": "remove_range", "start_s": 30, "end_s": 45}
    assert parse_edit_intent("Trim first 15 seconds from my video") == {
        "operation": "remove_start", "seconds": 15}
    assert parse_edit_intent("Make this video 30 seconds") == {
        "operation": "keep_start", "seconds": 30}
    assert parse_edit_intent("Make it cinematic") == {"operation": "unsupported"}
    assert parse_edit_intent("Resize to 720p") == {"operation": "resize", "width": 1280, "height": 720}
    assert parse_edit_intent("Change video speed to 1.5x") == {"operation": "speed", "rate": 1.5}
    assert parse_edit_intent("Extract audio") == {"operation": "extract_audio"}
    assert parse_edit_intent("Rotate the video 90 degrees clockwise") == {"operation": "rotate", "direction": "right"}
    assert parse_edit_intent("Rotate this clip left") == {"operation": "rotate", "direction": "left"}
    assert parse_edit_intent("What is a documentary?") is None


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required")
def test_chat_edits_real_video_in_background_and_preserves_original(tmp_path):
    source = tmp_path / "clip.mp4"
    subprocess.run([
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
        "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
        "-t", "4", "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-c:a", "aac", str(source),
    ], check=True)
    studio = Studio.open(data_path=tmp_path / "data", env_file=tmp_path / "missing.env",
                         use_process_env=False, start_workers=True)
    try:
        agent_id = studio.active_agent()["id"]
        attached = attach_video(studio, agent_id, source)
        assert list_edit_projects(studio, agent_id)[0]["project_id"] == attached["project_id"]
        assert select_edit_project(studio, agent_id, attached["project_id"])["project_id"] == attached["project_id"]
        reply = studio.chat_now(agent_id, "Remove the middle portion between 1 and 2 seconds")
        assert reply["job_id"]
        job = studio.jobs.wait(reply["job_id"], timeout=60)
        assert job["status"] == "done", job.get("error")
        edited = current_attachment(studio, agent_id)
        assert edited["source_video"] != edited["active_video"]
        assert source.exists() and 3.8 < probe(source)["duration"] < 4.2
        assert 2.5 < probe(Path(edited["active_video"]))["duration"] < 3.5
        assert edited["versions"][0]["qc"]["passed"] is True
        first_version = edited["versions"][0]
        assert first_version["qc"]["path"] == first_version["output"]
        assert Path(first_version["qc_file"]).is_file()
        assert all(".rendering" not in item.get("detail", "") for item in first_version["qc"]["checks"])
        second = studio.chat_now(agent_id, "Trim first 1 seconds from this video")
        job2 = studio.jobs.wait(second["job_id"], timeout=60)
        assert job2["status"] == "done", job2.get("error")
        assert len(current_attachment(studio, agent_id)["versions"]) == 2
        resized = studio.chat_now(agent_id, "Resize to 720p")
        resize_job = studio.jobs.wait(resized["job_id"], timeout=120)
        assert resize_job["status"] == "done", resize_job.get("error")
        latest = current_attachment(studio, agent_id)
        assert probe(Path(latest["active_video"]))["width"] == 1280
        audio = studio.chat_now(agent_id, "Extract audio")
        audio_job = studio.jobs.wait(audio["job_id"], timeout=120)
        assert audio_job["status"] == "done", audio_job.get("error")
        latest = current_attachment(studio, agent_id)
        assert latest["active_audio"].endswith(".wav")
        assert Path(latest["active_audio"]).is_file()
        assert any("Video edit complete:" in item["content"] for item in studio.db.messages(agent_id))
    finally:
        studio.close()


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required")
def test_rotate_creates_valid_version_without_changing_original(tmp_path):
    source = tmp_path / "portrait_source.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                    "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(source)], check=True)
    studio = Studio.open(data_path=tmp_path / "data", env_file=tmp_path / "missing.env",
                         use_process_env=False, start_workers=True)
    try:
        agent = studio.active_agent()["id"]
        attach_video(studio, agent, source)
        queued = studio.chat_now(agent, "Rotate the video 90 degrees clockwise")
        job = studio.jobs.wait(queued["job_id"], timeout=60)
        assert job["status"] == "done", job.get("error")
        edited = current_attachment(studio, agent)
        assert probe(Path(edited["active_video"]))["width"] == 180
        assert probe(Path(edited["active_video"]))["height"] == 320
        assert probe(source)["width"] == 320
        assert edited["versions"][0]["qc"]["passed"]
    finally:
        studio.close()

"""Explicit split, segment selection, and second-clip merge execute locally."""

import shutil
import subprocess
from pathlib import Path

import pytest

from tmi.chat_edit import attach_edit_asset, attach_video, current_attachment, parse_edit_intent
from tmi.render import probe
from tmi.studio import Studio


def test_split_merge_intents_are_explicit():
    assert parse_edit_intent("Keep from 1 to 2 seconds") == {
        "operation": "keep_range", "start_s": 1, "end_s": 2}
    assert parse_edit_intent("Split this video at 1 second") == {
        "operation": "split", "seconds": 1}
    assert parse_edit_intent("Combine these videos") == {"operation": "merge"}
    assert parse_edit_intent("Find the boring scenes") is None


@pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"), reason="FFmpeg required")
def test_chat_split_keep_range_and_merge_with_explicit_clip(tmp_path):
    primary, secondary = tmp_path / "first.mp4", tmp_path / "second.mp4"
    for path, size, seconds, tone in ((primary, "320x180", 3, 440),
                                      (secondary, "240x240", 2, 660)):
        subprocess.run([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc2=size={size}:rate=24",
            "-f", "lavfi", "-i", f"sine=frequency={tone}:sample_rate=48000",
            "-t", str(seconds), "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", str(path),
        ], check=True)
    studio = Studio.open(data_path=tmp_path / "data", env_file=tmp_path / "missing.env",
                         use_process_env=False, start_workers=True)
    try:
        agent_id = studio.active_agent()["id"]
        attach_video(studio, agent_id, primary)
        clip = attach_edit_asset(studio, agent_id, secondary, kind="clip")
        assert Path(clip["path"]).is_file()

        split = studio.chat_now(agent_id, "Split this video at 1 second")
        split_job = studio.jobs.wait(split["job_id"], timeout=120)
        assert split_job["status"] == "done", split_job.get("error")
        project = current_attachment(studio, agent_id)
        first_version = project["versions"][0]
        assert first_version["operation"] == "split"
        assert len(first_version["outputs"]) == 2
        assert all(Path(path).is_file() for path in first_version["outputs"])
        assert project["active_video"] == project["source_video"]

        kept = studio.chat_now(agent_id, "Keep from 1 to 2 seconds")
        keep_job = studio.jobs.wait(kept["job_id"], timeout=120)
        assert keep_job["status"] == "done", keep_job.get("error")
        kept_video = Path(current_attachment(studio, agent_id)["active_video"])
        assert 0.8 < probe(kept_video)["duration"] < 1.2

        merged = studio.chat_now(agent_id, "Combine these videos")
        merge_job = studio.jobs.wait(merged["job_id"], timeout=120)
        assert merge_job["status"] == "done", merge_job.get("error")
        merged_project = current_attachment(studio, agent_id)
        merged_video = Path(merged_project["active_video"])
        assert 2.7 < probe(merged_video)["duration"] < 3.3
        assert probe(merged_video)["width"] == 320
        assert merged_project["versions"][-1]["qc"]["passed"]
        assert 2.8 < probe(primary)["duration"] < 3.2
        assert 1.8 < probe(secondary)["duration"] < 2.2
    finally:
        studio.close()

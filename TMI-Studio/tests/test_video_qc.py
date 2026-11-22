"""Exercise QC against actual FFmpeg output and a damaged export."""

import os
import shutil
import subprocess

import pytest

from tmi.errors import RenderError
from tmi.video_qc import inspect_video, validate_video


@pytest.fixture
def clip(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg is unavailable")
    path = tmp_path / "sample.mp4"
    command = [
        "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=24",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100", "-t", "1.2",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", os.fspath(path),
    ]
    completed = subprocess.run(command, capture_output=True, check=False,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)
    assert completed.returncode == 0, completed.stderr.decode(errors="replace")[-500:]
    return path


def test_qc_decodes_real_video_and_checks_expected_shape(clip):
    report = validate_video(clip, expected_duration_s=1.2, expected_width=320, expected_height=180)
    assert report["passed"] and report["decode_checked"]
    assert report["metadata"]["has_audio"]
    assert report["metadata"]["fps"] > 0
    assert report["perceptual_sync_checked"] is False


def test_qc_rejects_wrong_duration_and_bad_container(clip, tmp_path):
    with pytest.raises(RenderError, match="expected_duration"):
        validate_video(clip, expected_duration_s=9.0)
    damaged = tmp_path / "damaged.mp4"
    damaged.write_bytes(b"not an mp4")
    report = inspect_video(damaged)
    assert not report["passed"]
    assert any(not item["passed"] for item in report["checks"])

"""Regressions found during the 2026-11-24 real-render verification."""

import shutil
import subprocess
from pathlib import Path

import pytest

from tmi import audio_mix
from tmi.chat_edit import attach_edit_asset, attach_video, current_attachment
from tmi.studio import Studio

ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg required")


def _ff(*args):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True)


@ffmpeg
def test_high_lra_narration_still_masters_to_target(tmp_path):
    # Loud bursts separated by long silences: loudnorm falls back to dynamic mode and
    # used to undershoot (-15.2 LUFS); the corrective gain pass must land within ±1 LU.
    narr = tmp_path / "narr.wav"
    _ff("-f", "lavfi", "-i", "sine=f=220:d=3,volume=0.9", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono",
        "-f", "lavfi", "-i", "sine=f=330:d=3,volume=0.05", "-filter_complex",
        "[1]atrim=0:5[s];[0][s][2]concat=n=3:v=0:a=1", "-ar", "48000", str(narr))
    music = tmp_path / "music.wav"
    _ff("-f", "lavfi", "-i", "sine=f=50:d=12", "-ar", "48000", str(music))
    rep = audio_mix.mix_with_music(narr, music, tmp_path / "mix.wav", music_license="own")
    assert abs(rep["loudness"]["integrated_lufs"] - audio_mix.TARGET_LUFS) <= audio_mix.LUFS_TOLERANCE
    assert rep["loudness"]["true_peak_dbtp"] <= audio_mix.TP_CEILING


@ffmpeg
def test_chat_edit_advances_active_video_and_uses_telugu_font(tmp_path, monkeypatch):
    src = tmp_path / "src.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=s=320x180:r=24", "-f", "lavfi", "-i", "sine=f=440:sample_rate=48000",
        "-t", "3", "-pix_fmt", "yuv420p", "-c:a", "aac", str(src))
    srt = tmp_path / "caps.srt"
    srt.write_text("1\n00:00:00,100 --> 00:00:01,500\nట్రెండ్ మింట్\n", encoding="utf-8")
    seen = []
    import tmi.chat_edit as ce
    real = ce._execute_encoded

    def spy(command, **kw):
        seen.append(" ".join(map(str, command)))
        return real(command, **kw)

    monkeypatch.setattr(ce, "_execute_encoded", spy)
    studio = Studio.open(data_path=tmp_path / "data", env_file=tmp_path / "missing.env",
                         use_process_env=False, start_workers=True)
    try:
        agent = studio.active_agent()["id"]
        attach_video(studio, agent, src)
        job = studio.jobs.wait(studio.chat_now(agent, "Trim first 1 seconds from this video")["job_id"], timeout=120)
        assert job["status"] == "done", job.get("error")
        first = current_attachment(studio, agent)["active_video"]
        assert "versions" in Path(first).parts
        attach_edit_asset(studio, agent, srt, kind="subtitles")
        job = studio.jobs.wait(studio.chat_now(agent, "Add subtitles to this video")["job_id"], timeout=120)
        assert job["status"] == "done", job.get("error")
        assert current_attachment(studio, agent)["active_video"] != first
        assert any("Noto Sans Telugu" in c and "fontsdir=" in c for c in seen), seen
    finally:
        studio.close()

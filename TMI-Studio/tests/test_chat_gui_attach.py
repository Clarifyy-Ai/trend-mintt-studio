import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from tmi.chat_edit import current_attachment
from tmi.gui import App
from tmi.studio import Studio


def test_chat_attaches_video_and_restores_project_context(tmp_path, monkeypatch):
    bundled = Path(__file__).resolve().parents[1] / "dist" / "TMI Studio" / "tools"
    monkeypatch.setenv("PATH", str(bundled) + os.pathsep + os.environ.get("PATH", ""))
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg is unavailable")
    clip = tmp_path / "reference.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=black:s=320x180:r=10",
                    "-t", "1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-y", str(clip)], check=True)
    monkeypatch.setattr("tmi.gui.filedialog.askopenfilename", lambda **_kwargs: str(clip))
    monkeypatch.setattr("tmi.gui.messagebox.askyesno", lambda *_args, **_kwargs: True)
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False)
    app = App(studio)
    try:
        agent_id = app.chat_agent.get()
        app._attach_chat_video()
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and "reference.mp4" not in app.chat_media_status.get():
            app.root.update()
            time.sleep(0.02)
        app.root.update()
        attached = current_attachment(studio, agent_id)
        assert attached is not None
        assert Path(attached["active_video"]).is_file()
        assert "reference.mp4" in app.chat_media_status.get()
        assert app.chat_project_picker.get()
        studio.db.add_message(agent_id, "assistant",
                              f"Video edit complete: {attached['active_video']} · QC passed. Original preserved.",
                              mock=False)
        app._fill_transcript(agent_id)
        assert app.transcript.tag_ranges("output_link_0")
        app.show("chat")
        assert "reference.mp4" in app.chat_media_status.get()
    finally:
        app.root.destroy()
        studio.close()

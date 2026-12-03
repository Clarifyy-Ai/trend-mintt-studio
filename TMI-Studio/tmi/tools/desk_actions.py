"""Agent-facing helpers for local renders, ElevenLabs, Supabase and REST.

Network calls take an injected transport. File paths must stay inside the data folder.
"""

from __future__ import annotations

import time
from pathlib import Path

from tmi import media_plan


def inside_data(data_dir: Path, raw: str) -> Path:
    path = Path(raw).expanduser().resolve()
    root = Path(data_dir).resolve()
    if not path.is_relative_to(root):
        raise ValueError("That file is outside the Trend Mintt data folder")
    return path


def plan_for(operation: str, source: str, dest: str, **kwargs) -> list[str]:
    operation = (operation or "").strip().lower()
    if operation == "trim":
        return media_plan.trim(source, dest, float(kwargs["start_s"]), float(kwargs["end_s"]))
    if operation == "cut":
        return media_plan.cut_range(source, dest, float(kwargs["start_s"]), float(kwargs["end_s"]),
                                    has_audio=bool(kwargs.get("has_audio", True)))
    if operation == "concat":
        return media_plan.concat_pair(source, str(kwargs["second"]), dest,
                                      width=int(kwargs.get("width", 1920)), height=int(kwargs.get("height", 1080)),
                                      has_audio=bool(kwargs.get("has_audio", True)))
    if operation == "text":
        return media_plan.text_overlay(source, dest, str(kwargs.get("text") or ""), position=str(kwargs.get("position") or "bottom"))
    if operation == "audio_replace":
        return media_plan.replace_audio(source, str(kwargs["audio"]), dest)
    if operation == "audio_mix":
        return media_plan.mix_audio(source, str(kwargs["audio"]), dest)
    if operation == "aspect":
        return media_plan.aspect(source, dest, str(kwargs.get("ratio") or "16:9"))
    if operation == "preset":
        return media_plan.export_preset(source, dest, str(kwargs.get("preset") or "hd"))
    raise ValueError("Unknown edit. Use trim, cut, concat, text, audio_replace, audio_mix, aspect, or preset.")


def run_plan(argv: list[str], cancel, *, popen) -> dict:
    """Run FFmpeg and kill it if cancel() becomes true. popen is injected in tests."""
    proc = popen(argv)
    while proc.poll() is None:
        if cancel():
            proc.kill()
            return {"ok": False, "cancelled": True, "detail": "Render cancelled."}
        time.sleep(0.05)
    err = ""
    stderr = getattr(proc, "stderr", None)
    if stderr is not None:
        data = stderr.read() if hasattr(stderr, "read") else b""
        err = data.decode("utf-8", "replace")[-400:] if isinstance(data, bytes) else str(data)[-400:]
    ok = proc.returncode == 0
    return {"ok": ok, "cancelled": False, "detail": "Export finished." if ok else (err or "FFmpeg failed.")}

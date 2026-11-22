"""Probe and fully decode a rendered video before reporting export success.

The checks here verify file structure, stream metadata, expected shape and
decodability. They cannot establish visual quality, perceptual A/V sync,
caption placement, or whether every requested edit is semantically correct.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

from tmi.errors import RenderError


def _run(command: list[str], *, timeout_s: float) -> subprocess.CompletedProcess[bytes]:
    if not shutil.which(command[0]):
        raise RenderError(f"{command[0]} is not available on PATH")
    kwargs: dict = {"capture_output": True, "check": False, "timeout": timeout_s}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        return subprocess.run(command, **kwargs)
    except subprocess.TimeoutExpired as exc:
        raise RenderError(f"{command[0]} timed out after {timeout_s:.0f}s") from exc


def _rate(value: str | None) -> float:
    try:
        number = float(Fraction(value or "0"))
        return number if math.isfinite(number) and number > 0 else 0.0
    except (ValueError, ZeroDivisionError):
        return 0.0


def inspect_video(
    path: Path,
    *,
    expected_duration_s: float | None = None,
    expected_width: int | None = None,
    expected_height: int | None = None,
    require_audio: bool = True,
    duration_tolerance_s: float = 0.35,
) -> dict:
    """Return an explicit QC report; a failed check never looks successful."""
    path = Path(path)
    checks: list[dict] = []

    def check(name: str, passed: bool, detail: str) -> None:
        checks.append({"id": name, "passed": bool(passed), "detail": detail})

    exists = path.is_file()
    check("file_exists", exists, str(path))
    size = path.stat().st_size if exists else 0
    check("nonempty", size > 0, f"{size} bytes")
    report = {"path": str(path), "size_bytes": size, "checks": checks,
              "metadata": {}, "decode_checked": False,
              "stream_timing_checked": False,
              "perceptual_sync_checked": False, "captions_visually_checked": False}
    if not exists or size <= 0:
        report["passed"] = False
        return report

    try:
        result = _run([
            "ffprobe", "-v", "error", "-show_entries",
            "format=duration,size:stream=index,codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,start_time,duration",
            "-of", "json", os.fspath(path),
        ], timeout_s=30)
    except RenderError as exc:
        check("probe", False, str(exc))
        report["passed"] = False
        return report
    if result.returncode:
        check("probe", False, result.stderr.decode("utf-8", errors="replace")[-500:] or "ffprobe failed")
        report["passed"] = False
        return report
    try:
        data = json.loads(result.stdout)
    except (ValueError, UnicodeDecodeError):
        check("probe", False, "ffprobe returned invalid JSON")
        report["passed"] = False
        return report
    check("probe", True, "ffprobe read streams and format")
    streams = data.get("streams") or []
    video = next((item for item in streams if item.get("codec_type") == "video"), None)
    audio = next((item for item in streams if item.get("codec_type") == "audio"), None)
    check("video_stream", video is not None, "video stream present" if video else "video stream missing")
    check("audio_stream", audio is not None or not require_audio,
          "audio stream present" if audio else ("audio not required" if not require_audio else "audio stream missing"))
    try:
        duration = float((data.get("format") or {}).get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    check("duration", math.isfinite(duration) and duration > 0, f"{duration:.3f}s")
    if expected_duration_s is not None:
        valid_target = math.isfinite(expected_duration_s) and expected_duration_s > 0
        close = valid_target and abs(duration - expected_duration_s) <= duration_tolerance_s
        check("expected_duration", close,
              f"actual {duration:.3f}s; expected {expected_duration_s:.3f}s ±{duration_tolerance_s:.3f}s")
    width = int((video or {}).get("width") or 0)
    height = int((video or {}).get("height") or 0)
    fps = _rate((video or {}).get("avg_frame_rate")) or _rate((video or {}).get("r_frame_rate"))
    check("dimensions", width > 0 and height > 0, f"{width}x{height}")
    check("frame_rate", fps > 0, f"{fps:.3f} fps")
    if expected_width is not None or expected_height is not None:
        matches = (expected_width is None or width == expected_width) and (expected_height is None or height == expected_height)
        check("expected_dimensions", matches,
              f"actual {width}x{height}; expected {expected_width or '*'}x{expected_height or '*'}")
    check("video_codec", bool((video or {}).get("codec_name")), str((video or {}).get("codec_name") or "missing"))
    report["metadata"] = {"duration_s": duration, "width": width, "height": height, "fps": fps,
                          "video_codec": (video or {}).get("codec_name"),
                          "audio_codec": (audio or {}).get("codec_name"), "has_audio": audio is not None}
    if video is not None and audio is not None:
        try:
            video_end = float(video.get("start_time") or 0) + float(video["duration"])
            audio_end = float(audio.get("start_time") or 0) + float(audio["duration"])
        except (KeyError, TypeError, ValueError):
            pass
        else:
            delta = abs(video_end - audio_end)
            check("stream_timing", delta <= 0.5,
                  f"video/audio stream ends differ by {delta:.3f}s; this does not verify perceptual sync")
            report["stream_timing_checked"] = True
            report["metadata"]["stream_end_delta_s"] = delta
    if video is not None and duration > 0:
        # Decode every selected video frame and audio packet, aborting on decode
        # errors. This is slower than a one-frame smoke test by design.
        try:
            decode = _run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-xerror",
                           "-i", os.fspath(path), "-map", "0:v:0", "-map", "0:a:0?",
                           "-f", "null", "-"], timeout_s=max(30, min(1800, duration * 4 + 30)))
            decoded = decode.returncode == 0
            detail = "full video/audio decode succeeded" if decoded else decode.stderr.decode("utf-8", errors="replace")[-500:]
            check("full_decode", decoded, detail)
            report["decode_checked"] = True
        except RenderError as exc:
            check("full_decode", False, str(exc))
            report["decode_checked"] = True
    report["passed"] = all(item["passed"] for item in checks)
    return report


def validate_video(path: Path, **kwargs) -> dict:
    """Return a passed report or raise with the exact failed checks."""
    report = inspect_video(path, **kwargs)
    if not report["passed"]:
        failures = "; ".join(f"{item['id']}: {item['detail']}" for item in report["checks"] if not item["passed"])
        raise RenderError(f"Video QC failed: {failures}")
    return report

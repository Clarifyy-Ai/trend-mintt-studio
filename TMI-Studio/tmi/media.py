"""Deterministic media helpers ported from the Episode 001 reference pipeline.

No command in this module is model-generated.  Callers supply validated Paths and
typed settings; outputs are written to a temporary sibling and promoted only after
ffprobe succeeds.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from PIL import ImageFont, features

from tmi.errors import RenderError


@dataclass(frozen=True)
class AudioMastering:
    playback_speed: float = 1.05
    integrated_lufs: float = -14.0
    true_peak_dbtp: float = -1.5
    loudness_range: float = 11.0
    sample_rate: int = 48_000

    def validate(self) -> None:
        if not 0.5 <= self.playback_speed <= 2.0:
            raise ValueError("playback_speed must be within FFmpeg atempo range")
        if not -24.0 <= self.integrated_lufs <= -8.0:
            raise ValueError("integrated_lufs is outside the safe publishing range")
        if not -3.0 <= self.true_peak_dbtp <= -1.0:
            raise ValueError("true_peak_dbtp must be between -3 and -1 dBTP")

    def filter(self) -> str:
        self.validate()
        return (
            f"atempo={self.playback_speed:.5g},"
            f"loudnorm=I={self.integrated_lufs:.1f}:"
            f"TP={self.true_peak_dbtp:.1f}:LRA={self.loudness_range:.1f}"
        )


@dataclass(frozen=True)
class SubtitleCue:
    start_s: float
    end_s: float
    text: str

    def validate(self) -> None:
        if self.start_s < 0 or self.end_s <= self.start_s:
            raise ValueError("subtitle cue has invalid timing")
        if not self.text.strip():
            raise ValueError("subtitle cue is empty")


def raqm_available() -> bool:
    """Pillow must expose RAQM so Telugu conjunct shaping is not silently broken."""
    try:
        return bool(features.check_feature("raqm"))
    except (ValueError, AttributeError):
        return False


def require_raqm(font_path: Path) -> None:
    if not font_path.is_file():
        raise RenderError(f"Telugu font is missing: {font_path}")
    if not raqm_available():
        raise RenderError("Pillow RAQM/HarfBuzz support is required for Telugu text")
    try:
        ImageFont.truetype(os.fspath(font_path), 32, layout_engine=ImageFont.Layout.RAQM)
    except Exception as exc:
        raise RenderError(f"Telugu font could not be opened with RAQM: {exc}") from exc


def _srt_time(seconds: float) -> str:
    millis = max(0, round(seconds * 1000))
    hours, rem = divmod(millis, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def _ass_time(seconds: float) -> str:
    centis = max(0, round(seconds * 100))
    hours, rem = divmod(centis, 360_000)
    minutes, rem = divmod(rem, 6000)
    secs, cs = divmod(rem, 100)
    return f"{hours:d}:{minutes:02d}:{secs:02d}.{cs:02d}"


def _clean_subtitle_text(text: str) -> str:
    return " ".join(text.replace("\r", " ").replace("\n", " ").split())


def write_srt(cues: Iterable[SubtitleCue], dest: Path) -> None:
    blocks: list[str] = []
    for index, cue in enumerate(cues, 1):
        cue.validate()
        blocks.append(
            f"{index}\n{_srt_time(cue.start_s)} --> {_srt_time(cue.end_s)}\n"
            f"{_clean_subtitle_text(cue.text)}"
        )
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text("\n\n".join(blocks) + ("\n" if blocks else ""), encoding="utf-8-sig")


def write_ass(
    cues: Iterable[SubtitleCue],
    dest: Path,
    *,
    vertical: bool = False,
    font_name: str = "Noto Sans Telugu",
) -> None:
    # Episode 001 vertical geometry: MarginV 520, MarginL 70, MarginR 135.
    width, height = (1080, 1920) if vertical else (1920, 1080)
    margin_l, margin_r, margin_v = (70, 135, 520) if vertical else (90, 90, 72)
    font_size = 58 if vertical else 48
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_name},{font_size},&H00FFFFFF,&H0000E29B,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,{margin_l},{margin_r},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: list[str] = []
    for cue in cues:
        cue.validate()
        text = _clean_subtitle_text(cue.text).replace("{", "(").replace("}", ")")
        events.append(f"Dialogue: 0,{_ass_time(cue.start_s)},{_ass_time(cue.end_s)},Default,,0,0,0,,{text}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(header + "\n".join(events) + ("\n" if events else ""), encoding="utf-8-sig")


def narration_cues_from_alignment(alignment: Sequence[dict]) -> list[SubtitleCue]:
    """Convert exact provider timing records; reject records labelled approximate."""
    result: list[SubtitleCue] = []
    for item in alignment:
        if item.get("timing_kind") not in ("provider_word", "provider_character"):
            raise ValueError("Only provider timing may be exported as exact subtitles")
        result.append(SubtitleCue(float(item["start_s"]), float(item["end_s"]), str(item["text"])))
    return result


def audio_master_command(source: Path, dest: Path, settings: AudioMastering = AudioMastering()) -> list[str]:
    settings.validate()
    return [
        "ffmpeg", "-y", "-i", os.fspath(source), "-vn", "-af", settings.filter(),
        "-ar", str(settings.sample_rate), "-ac", "2", "-c:a", "pcm_s24le", os.fspath(dest),
    ]


def parse_loudnorm_json(stderr: str) -> dict[str, float]:
    matches = re.findall(r"\{[^{}]*\}", stderr, flags=re.DOTALL)
    for candidate in reversed(matches):
        try:
            data = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if "input_i" in data and "input_tp" in data:
            return {"integrated_lufs": float(data["input_i"]), "true_peak_dbtp": float(data["input_tp"])}
    raise RenderError("FFmpeg loudness analysis did not return loudnorm JSON")


def loudness_analysis_command(source: Path) -> list[str]:
    return [
        "ffmpeg", "-hide_banner", "-nostats", "-i", os.fspath(source),
        "-af", "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-",
    ]


def _run_media_command(command: list[str]) -> subprocess.CompletedProcess:
    kwargs = {"capture_output": True, "check": False}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    completed = subprocess.run(command, **kwargs)
    if completed.returncode != 0:
        detail = completed.stderr.decode("utf-8", errors="replace")[-1200:]
        raise RenderError(detail or f"media command exited {completed.returncode}")
    return completed


def master_audio(source: Path, dest: Path, settings: AudioMastering = AudioMastering()) -> dict:
    if not source.is_file():
        raise RenderError(f"audio source is missing: {source}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = atomic_output_path(dest)
    if temp.exists():
        temp.unlink()
    try:
        _run_media_command(audio_master_command(source, temp, settings))
        measured = analyze_loudness(temp)
        if abs(measured["integrated_lufs"] - settings.integrated_lufs) > 1.0:
            raise RenderError("mastered audio missed the integrated loudness target")
        if measured["true_peak_dbtp"] > settings.true_peak_dbtp + 0.2:
            raise RenderError("mastered audio exceeded the true-peak ceiling")
        os.replace(temp, dest)
        return measured
    except Exception:
        if temp.exists():
            temp.unlink()
        raise


def analyze_loudness(source: Path) -> dict[str, float]:
    completed = _run_media_command(loudness_analysis_command(source))
    return parse_loudnorm_json(completed.stderr.decode("utf-8", errors="replace"))


def validate_media_probe(info: dict, *, width: int, height: int, require_audio: bool = True) -> None:
    if info.get("video_codec") != "h264":
        raise RenderError("render validation failed: video is not H.264")
    if (info.get("width"), info.get("height")) != (width, height):
        raise RenderError("render validation failed: unexpected frame dimensions")
    if require_audio and not info.get("has_audio"):
        raise RenderError("render validation failed: audio stream is missing")
    if float(info.get("duration") or 0) <= 0:
        raise RenderError("render validation failed: duration is zero")


def atomic_output_path(dest: Path) -> Path:
    return dest.with_name(f"{dest.stem}.rendering{dest.suffix}")


def promote_validated(temp: Path, dest: Path, info: dict, *, width: int, height: int) -> None:
    validate_media_probe(info, width=width, height=height)
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.replace(temp, dest)


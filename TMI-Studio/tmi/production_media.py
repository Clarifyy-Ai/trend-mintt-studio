"""Local, source-backed media assembly for an approved episode.

Inputs are an explicit manifest of licensed stills, narration and timed cues.
This module never creates evidence, invokes a provider, or publishes a video.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from tmi.errors import RenderError
from tmi.media import (AudioMastering, SubtitleCue, atomic_output_path, master_audio,
                       require_raqm, write_ass, write_srt)
from tmi.paths import brand_logo, font_bold, font_regular
from tmi.render import extract_frame, probe
from tmi.video_qc import validate_video


@dataclass(frozen=True)
class Shot:
    image: Path
    duration_s: float
    source_id: str
    licence: str
    asset_type: str

    def validate(self) -> None:
        if not self.image.is_file() or not self.source_id.strip() or not self.licence.strip():
            raise RenderError("Every still needs a local file, source ID and licence")
        if self.asset_type not in {"AUTHENTIC_ARCHIVAL_PHOTO", "LICENSED_STOCK_MEDIA",
                                   "PUBLIC_DOMAIN_ASSET", "AI_RECONSTRUCTION",
                                   "MAP_OR_DIAGRAM", "USER_PROVIDED_ASSET",
                                   "ORIGINAL_GENERATED_IMAGE"}:
            raise RenderError("Unknown visual classification")
        if not 0.5 <= self.duration_s <= 30:
            raise RenderError("Shot duration must be 0.5–30 seconds")
        try:
            with Image.open(self.image) as image:
                image.verify()
        except Exception as exc:
            raise RenderError(f"Unreadable still: {self.image.name}") from exc


@dataclass(frozen=True)
class ShortBeat:
    title: str
    start_s: float
    duration_s: float
    context_checked: bool
    shots: tuple[Shot, ...] = ()
    narration: Path | None = None
    narration_source: str = ""
    narration_licence: str = ""
    subtitle_cues: tuple[SubtitleCue, ...] = ()
    narration_pre_mastered: bool = False

    def validate(self, total_s: float) -> None:
        if not self.context_checked or not self.title.strip():
            raise RenderError("Short needs a titled, context-checked story beat")
        if not 30 <= self.duration_s <= 60 or self.start_s < 0 or self.start_s + self.duration_s > total_s + 0.1:
            raise RenderError("Short beat must be 30–60 seconds inside the documentary")
        if not self.shots or not self.narration or not self.narration.is_file():
            raise RenderError("Short needs its own visual sequence and narration")
        if not self.narration_source or not self.narration_licence or not self.subtitle_cues:
            raise RenderError("Short narration rights and timed subtitles are required")
        if abs(sum(shot.duration_s for shot in self.shots) - self.duration_s) > 0.1:
            raise RenderError("Short visual beats do not match planned duration")
        for shot in self.shots:
            shot.validate()
        for cue in self.subtitle_cues:
            cue.validate()
            if cue.end_s > self.duration_s + 0.1:
                raise RenderError("Short subtitle exceeds duration")


def _run_at(command: list[str], cwd: Path) -> None:
    result = subprocess.run(command, cwd=cwd, capture_output=True, check=False,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0)
    if result.returncode:
        raise RenderError(result.stderr.decode("utf-8", errors="replace")[-1200:])


def _concat_list(shots: tuple[Shot, ...], dest: Path) -> None:
    lines = ["ffconcat version 1.0"]
    for shot in shots:
        path = os.fspath(shot.image.resolve()).replace("'", "'\\''")
        lines.extend((f"file '{path}'", f"duration {shot.duration_s:.3f}"))
    last_path = os.fspath(shots[-1].image.resolve()).replace("'", "'\\''")
    lines.append(f"file '{last_path}'")
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")


def make_short_cover(frame: Path, dest: Path, *, title: str, logo: Path, font: Path) -> None:
    """Place a readable title in the Episode 001 Shorts cover safe area."""
    if not title.strip():
        raise RenderError("Short cover title is required")
    require_raqm(font)
    with Image.open(frame) as source:
        image = source.convert("RGB")
    if image.size != (1080, 1920):
        raise RenderError("Short cover source must be 1080x1920")
    draw = ImageDraw.Draw(image, "RGBA")
    # The title stays inside the 4:5 preview crop (y=285..1635), above UI at 1420.
    draw.rounded_rectangle((42, 770, 1038, 1370), radius=34, fill=(5, 12, 10, 226))
    draw.rounded_rectangle((70, 802, 86, 1338), radius=7, fill=(155, 226, 45, 255))
    words = title.split()
    for size in range(72, 39, -2):
        face = ImageFont.truetype(os.fspath(font), size, layout_engine=ImageFont.Layout.RAQM)
        lines: list[str] = []
        current = ""
        for word in words:
            trial = f"{current} {word}".strip()
            if draw.textbbox((0, 0), trial, font=face)[2] <= 840:
                current = trial
            else:
                if current:
                    lines.append(current)
                current = word
        if current:
            lines.append(current)
        if len(lines) <= 5 and all(draw.textbbox((0, 0), line, font=face)[2] <= 840 for line in lines):
            break
    else:
        raise RenderError("Short cover title is too long for the safe area")
    line_step = size + 18
    y = 1070 - len(lines) * line_step // 2
    for line in lines:
        draw.text((122, y), line, font=face, fill=(255, 255, 255, 255), stroke_width=1)
        y += line_step
    with Image.open(logo) as mark_source:
        mark = mark_source.convert("RGBA")
    mark.thumbnail((190, 90))
    image.paste(mark, (1080 - mark.width - 44, 90), mark)
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = dest.with_name(f"{dest.stem}.rendering{dest.suffix}")
    image.save(temp, "PNG")
    os.replace(temp, dest)


@dataclass(frozen=True)
class ProductionInputs:
    shots: tuple[Shot, ...]
    narration: Path
    narration_source: str
    narration_licence: str
    subtitle_cues: tuple[SubtitleCue, ...]
    shorts: tuple[ShortBeat, ...]
    title: str
    approved_script: Path
    factcheck_approved: bool
    shorts_target: int | None = None
    narration_pre_mastered: bool = False

    def validate(self, root: Path) -> float:
        if not self.factcheck_approved or not self.approved_script.is_file():
            raise RenderError("Approved script and cleared fact-check are required")
        if not self.shots or not self.narration.is_file() or not self.narration_source or not self.narration_licence:
            raise RenderError("Licensed visuals and narration are required")
        if not self.title.strip():
            raise RenderError("Title is required")
        if not brand_logo(root):
            raise RenderError("The supplied TMi logo is required")
        require_raqm(font_regular(root))
        for shot in self.shots:
            shot.validate()
        total = sum(shot.duration_s for shot in self.shots)
        if not 600 <= total <= 720:
            raise RenderError("Documentary must be 10–12 minutes")
        if not self.subtitle_cues:
            raise RenderError("Timed Telugu subtitles are required")
        for cue in self.subtitle_cues:
            cue.validate()
            if cue.end_s > total + 0.1:
                raise RenderError("Subtitle exceeds documentary duration")
        if self.shorts_target is None:
            # Existing Episode 001 manifests predate configurable production plans.
            if not 5 <= len(self.shorts) <= 6:
                raise RenderError("Five or six standalone Shorts are required for a legacy manifest")
        elif (not isinstance(self.shorts_target, int) or isinstance(self.shorts_target, bool)
              or not 0 <= self.shorts_target <= 12 or len(self.shorts) != self.shorts_target):
            raise RenderError(f"Exactly {self.shorts_target} standalone Shorts are required by the production plan")
        for beat in self.shorts:
            beat.validate(total)
        return total


def _render_approved_package_at(inputs: ProductionInputs, output: Path, *, root: Path) -> dict:
    """Render approved local inputs. Validate all media before promoting final files."""
    total = inputs.validate(root)
    output.mkdir(parents=True, exist_ok=True)
    audio_dir = output / "audio"
    audio_dir.mkdir(exist_ok=True)
    mastered = audio_dir / "narration_master.wav"
    loudness = master_audio(inputs.narration, mastered,
                            AudioMastering(playback_speed=1.0 if inputs.narration_pre_mastered else 1.05))
    # A 1.05x narration that does not cover the planned film is a script timing failure.
    audio_probe = probe(mastered)
    if abs(audio_probe["duration"] - total) > 3:
        raise RenderError("Narration duration does not match approved shot plan")
    write_srt(inputs.subtitle_cues, output / "subtitles.te.srt")
    write_ass(inputs.subtitle_cues, output / "subtitles.te.ass")
    font_dir = output / "fonts"
    font_dir.mkdir(exist_ok=True)
    shutil.copy2(font_regular(root), font_dir / "NotoSansTelugu-Regular.ttf")
    # Concat demuxer holds each licensed still for its planned duration.
    listing = output / "visuals.ffconcat"
    _concat_list(inputs.shots, listing)
    logo = brand_logo(root)
    assert logo is not None
    movie = output / "final_video.mp4"
    temp = atomic_output_path(movie)
    _run_at(["ffmpeg", "-y", "-safe", "0", "-f", "concat", "-i", os.fspath(listing),
                "-i", os.fspath(mastered), "-i", os.fspath(logo),
                "-filter_complex", "[0:v]fps=30,scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,setsar=1,ass=subtitles.te.ass:fontsdir=fonts[v];[2:v]scale=180:-1[logo];[v][logo]overlay=W-w-44:44:shortest=1[out]",
                "-map", "[out]", "-map", "1:a", "-t", f"{total:.3f}", "-c:v", "libx264",
                "-profile:v", "high", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", os.fspath(temp)], output)
    info = probe(temp)
    if (info["width"], info["height"], info["video_codec"], info["has_audio"]) != (1920, 1080, "h264", True) or abs(info["duration"] - total) > 1.0:
        raise RenderError("Documentary failed ffprobe validation")
    long_qc = validate_video(temp, expected_duration_s=total, expected_width=1920,
                             expected_height=1080, duration_tolerance_s=1.0)
    os.replace(temp, movie)
    short_dir = output / "shorts"
    short_dir.mkdir(exist_ok=True)
    made = []
    for index, beat in enumerate(inputs.shorts, 1):
        dest = short_dir / f"short_{index:02d}.mp4"
        scratch = atomic_output_path(dest)
        short_list = short_dir / f"short_{index:02d}.ffconcat"
        _concat_list(beat.shots, short_list)
        short_audio = short_dir / f"short_{index:02d}_master.wav"
        master_audio(beat.narration, short_audio,
                     AudioMastering(playback_speed=1.0 if beat.narration_pre_mastered else 1.05))
        if abs(probe(short_audio)["duration"] - beat.duration_s) > 2:
            raise RenderError(f"Short {index} narration does not match its story beats")
        short_ass = short_dir / f"short_{index:02d}.ass"
        write_ass(beat.subtitle_cues, short_ass, vertical=True)
        _run_at(["ffmpeg", "-y", "-safe", "0", "-f", "concat", "-i", os.fspath(short_list),
                    "-i", os.fspath(short_audio), "-i", os.fspath(logo), "-t", f"{beat.duration_s:.3f}",
                    "-filter_complex", f"[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,ass={short_ass.name}:fontsdir=../fonts[v];[2:v]scale=190:-1[l];[v][l]overlay=W-w-44:90:shortest=1[out]",
                    "-map", "[out]", "-map", "1:a",
                    "-c:v", "libx264", "-profile:v", "high", "-crf", "18", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "192k", os.fspath(scratch)], short_dir)
        short_info = probe(scratch)
        short_qc = validate_video(scratch, expected_duration_s=beat.duration_s,
                                  expected_width=1080, expected_height=1920,
                                  duration_tolerance_s=1.0)
        os.replace(scratch, dest)
        cover = short_dir / f"short_{index:02d}_cover.png"
        frame = short_dir / f"short_{index:02d}_cover_frame.png"
        try:
            extract_frame(dest, frame, min(beat.duration_s / 2, 10))
            make_short_cover(frame, cover, title=beat.title, logo=logo,
                             font=font_bold(root))
        finally:
            frame.unlink(missing_ok=True)
        made.append({"file": dest.name, "title": beat.title, "context_checked": True,
                     "technical_qc": short_qc})
    report = {"publish_ready": False, "requires_owner_review": True, "duration_s": total,
              "audio": loudness, "video": info, "technical_qc": long_qc, "shorts": made,
              "note": "Local package rendered from supplied assets; owner QC still required."}
    (output / "render_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def render_approved_package(inputs: ProductionInputs, output: Path, *, root: Path) -> dict:
    """Build and QC a complete package before making it the active reviewed export.

    An interrupted or failed run keeps the previous approved-media package intact.
    The sibling staging folder remains available for inspection and safe recovery.
    """
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex[:12]
    staging = output.with_name(f"{output.name}.rendering-{token}")
    previous = output.with_name(f"{output.name}.previous-{token}")
    report = _render_approved_package_at(inputs, staging, root=root)
    moved_previous = False
    try:
        if output.exists():
            os.replace(output, previous)
            moved_previous = True
        os.replace(staging, output)
    except OSError:
        if moved_previous and not output.exists():
            os.replace(previous, output)
        raise
    report["package_path"] = str(output)
    report["previous_package_path"] = str(previous) if moved_previous else None
    if isinstance(report.get("technical_qc"), dict):
        report["technical_qc"]["path"] = str(output / "final_video.mp4")
    for item in report.get("shorts", []):
        if isinstance(item.get("technical_qc"), dict):
            item["technical_qc"]["path"] = str(output / "shorts" / item["file"])
    (output / "render_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report

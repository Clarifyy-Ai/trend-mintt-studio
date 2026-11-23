"""FFmpeg assembly and Telugu stills. Placeholders are drawings, not photographs."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from tmi.errors import RenderError
from tmi.paths import brand_logo, font_bold, font_latin, font_latin_bold, font_regular
from tmi.redact import redact
from tmi.encoders import encoder_args, is_gpu, run_with_fallback
from tmi.media import atomic_output_path, promote_validated

FPS = 8
LONG_W, LONG_H = 1920, 1080
SHORT_W, SHORT_H = 1080, 1920
THUMB_W, THUMB_H = 1280, 720


def run_ffmpeg(cmd: list[str]) -> None:
    kwargs = {"capture_output": True, "check": False}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    completed = subprocess.run(cmd, **kwargs)
    if completed.returncode != 0:
        err = completed.stderr.decode("utf-8", errors="replace")[-1200:]
        raise RenderError(redact(err or f"ffmpeg exited {completed.returncode}"))


_STILL_CPU_ARGS = ["-c:v", "libx264", "-preset", "medium", "-tune", "stillimage",
                   "-profile:v", "high", "-crf", "18", "-pix_fmt", "yuv420p"]


def _encode_with_fallback(template: list[str], profile: str = "youtube_1080p") -> None:
    """Fill the __VIDEO_ENCODER__ slot; GPU when proven available, CPU retry on failure.

    The CPU path keeps the historic libx264 still-image settings byte-identical.
    """
    def build(args: list[str]) -> list[str]:
        chosen = _STILL_CPU_ARGS if not is_gpu(args) else args
        out: list[str] = []
        for item in template:
            out.extend(chosen if item == "__VIDEO_ENCODER__" else [item])
        return out

    run_with_fallback(build, profile, run_ffmpeg)


def probe(path: Path) -> dict:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-show_entries",
        "stream=codec_type,width,height,codec_name",
        "-of",
        "json",
        os.fspath(path),
    ]
    kwargs = {"capture_output": True, "check": False}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    completed = subprocess.run(cmd, **kwargs)
    if completed.returncode != 0:
        err = completed.stderr.decode("utf-8", errors="replace")[-800:]
        raise RenderError(redact(err or "ffprobe failed"))
    data = json.loads(completed.stdout.decode("utf-8"))
    duration = float((data.get("format") or {}).get("duration") or 0)
    video = next((s for s in data.get("streams") or [] if s.get("codec_type") == "video"), {})
    audio = next((s for s in data.get("streams") or [] if s.get("codec_type") == "audio"), None)
    return {
        "duration": duration,
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "video_codec": video.get("codec_name"),
        "has_audio": audio is not None,
    }


def decode_one_frame(path: Path) -> None:
    run_ffmpeg(["ffmpeg", "-v", "error", "-i", os.fspath(path), "-frames:v", "1", "-f", "null", "-"])


def extract_frame(path: Path, dest: Path, seconds: float) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-ss",
            f"{seconds:.3f}",
            "-i",
            os.fspath(path),
            "-frames:v",
            "1",
            os.fspath(dest),
        ]
    )


def _font(path: Path, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(os.fspath(path), size=size)


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, width: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = word if not current else current + " " + word
        if draw.textlength(trial, font=font) <= width:
            current = trial
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines or [text]


def scene_still(path: Path, *, root: Path, index: int, title: str, narration: str, total: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (LONG_W, LONG_H), "#10241c")
    draw = ImageDraw.Draw(image)
    palette = ("#1c4a3a", "#245c48", "#3dbe8c", "#e4b15a", "#0e1c18")
    color = palette[index % len(palette)]
    draw.rectangle((0, 0, LONG_W, 160), fill="#0c1a15")
    draw.ellipse((120 + index * 30, 220, 760 + index * 20, 860), outline=color, width=8)
    draw.rectangle((980, 260, 1760, 820), outline="#e4b15a", width=4)
    telugu = _font(font_regular(root), 42)
    latin_bold = _font(font_latin_bold(root), 32)
    latin = _font(font_latin(root), 26)
    draw.text((64, 36), "UNVERIFIED DRAFT  ·  not a photograph", font=latin_bold, fill="#e4b15a")
    draw.text((64, 92), f"Scene {index + 1}/{total}   {title}", font=latin, fill="#d5ebe3")
    bar_top = 760
    draw.rectangle((0, bar_top, LONG_W, LONG_H), fill="#07110e")
    lines = _wrap(draw, narration, telugu, LONG_W - 120)[:4]
    y = bar_top + 24
    for line in lines:
        draw.text((60, y), line, font=telugu, fill="#f4fbf8")
        y += 52
    logo = brand_logo(root)
    if logo:
        mark = Image.open(logo).convert("RGBA")
        mark.thumbnail((180, 80))
        image.paste(mark, (LONG_W - mark.width - 40, 36), mark)
    else:
        draw.text((LONG_W - 160, 48), "TMi", font=latin_bold, fill="#3dbe8c")
    image.save(path, "PNG")


def contact_sheet(paths: list[Path], dest: Path) -> None:
    thumbs = []
    for item in paths:
        img = Image.open(item).convert("RGB")
        img.thumbnail((480, 270))
        thumbs.append(img)
    cols = 3
    rows = (len(thumbs) + cols - 1) // cols
    cell_w, cell_h = 480, 270
    sheet = Image.new("RGB", (cols * cell_w, rows * cell_h), "#0e1c18")
    for i, img in enumerate(thumbs):
        x = (i % cols) * cell_w
        y = (i // cols) * cell_h
        sheet.paste(img, (x, y))
    dest.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(dest, "PNG")


def short_still(path: Path, *, root: Path, index: int, title: str, narration: str) -> None:
    """Vertical card. A center-crop of the 16:9 frame would cut the Telugu line off."""
    path.parent.mkdir(parents=True, exist_ok=True)
    image = Image.new("RGB", (SHORT_W, SHORT_H), "#10241c")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, SHORT_W, 220), fill="#0c1a15")
    draw.ellipse((120, 360, 960, 1200), outline="#3dbe8c", width=8)
    draw.rectangle((140, 1280, 940, 1500), outline="#e4b15a", width=4)
    latin_bold = _font(font_latin_bold(root), 36)
    latin = _font(font_latin(root), 28)
    telugu = _font(font_regular(root), 42)
    draw.text((48, 48), "UNVERIFIED DRAFT", font=latin_bold, fill="#e4b15a")
    draw.text((48, 110), f"Short {index}  ·  {title}", font=latin, fill="#d5ebe3")
    logo = brand_logo(root)
    if logo:
        mark = Image.open(logo).convert("RGBA")
        mark.thumbnail((190, 90))
        image.paste(mark, (SHORT_W - mark.width - 44, 90), mark)
    else:
        draw.text((SHORT_W - 150, 90), "TMi", font=latin_bold, fill="#3dbe8c")
    # Episode 001 safe zone: copy remains inside the 4:5 crop and above y=1420.
    draw.rounded_rectangle((38, 870, SHORT_W - 38, 1410), radius=24, fill="#07110e")
    lines = _wrap(draw, narration, telugu, SHORT_W - 140)[:7]
    y = 915
    for line in lines:
        draw.text((70, y), line, font=telugu, fill="#f4fbf8")
        y += 60
    image.save(path, "PNG")


def thumbnail(path: Path, *, root: Path, title_te: str, title_en: str, variant: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    colors = ("#12382c", "#1b2430", "#3a2a14")
    image = Image.new("RGB", (THUMB_W, THUMB_H), colors[variant % len(colors)])
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 18, THUMB_H), fill="#3dbe8c")
    telugu = _font(font_bold(root), 54)
    latin = _font(font_latin(root), 32)
    latin_bold = _font(font_latin_bold(root), 36)
    small = _font(font_latin(root), 24)
    lines = _wrap(draw, title_te, telugu, THUMB_W - 120)[:3]
    y = 160
    for line in lines:
        draw.text((56, y), line, font=telugu, fill="#f7fbf9")
        y += 70
    draw.text((56, y + 20), title_en, font=latin, fill="#e4b15a")
    draw.text((56, THUMB_H - 80), "Unverified draft · not publish-ready", font=small, fill="#d5ebe3")
    logo = brand_logo(root)
    if logo:
        mark = Image.open(logo).convert("RGBA")
        mark.thumbnail((160, 70))
        image.paste(mark, (THUMB_W - mark.width - 40, 36), mark)
    else:
        draw.text((THUMB_W - 140, 40), "TMi", font=latin_bold, fill="#3dbe8c")
    image.save(path, "PNG")


def tone_wav(dest: Path, duration: float, frequency: int) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-t",
            f"{duration:.3f}",
            "-i",
            f"sine=frequency={frequency}:sample_rate=48000",
            "-c:a",
            "pcm_s16le",
            os.fspath(dest),
        ]
    )


def encode_still(
    image: Path,
    dest: Path,
    duration: float,
    *,
    width: int,
    height: int,
    fps: int = FPS,
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    vf = f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},setsar=1,fps={fps}"
    _encode_with_fallback(
        [
            "ffmpeg",
            "-y",
            "-loop",
            "1",
            "-framerate",
            str(fps),
            "-t",
            f"{duration:.3f}",
            "-i",
            os.fspath(image),
            "-f",
            "lavfi",
            "-t",
            f"{duration:.3f}",
            "-i",
            "sine=frequency=196:sample_rate=48000",
            "-f",
            "lavfi",
            "-t",
            f"{duration:.3f}",
            "-i",
            "sine=frequency=98:sample_rate=48000",
            "-filter_complex",
            f"[0:v]{vf}[v];[1:a]volume=0.16[a1];[2:a]volume=0.04[a2];[a1][a2]amix=inputs=2:duration=longest[a]",
            "-map",
            "[v]",
            "-map",
            "[a]",
            "__VIDEO_ENCODER__",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-ac",
            "2",
            "-ar",
            "48000",
            "-shortest",
            "-movflags",
            "+faststart",
            os.fspath(dest),
        ]
    )


def encode_still_atomic(
    image: Path,
    dest: Path,
    duration: float,
    *,
    width: int,
    height: int,
    fps: int = FPS,
) -> dict:
    """Render to a sibling temp file, validate with ffprobe, then atomically promote."""
    temp = atomic_output_path(dest)
    if temp.exists():
        temp.unlink()
    try:
        encode_still(image, temp, duration, width=width, height=height, fps=fps)
        info = probe(temp)
        decode_one_frame(temp)
        promote_validated(temp, dest, info, width=width, height=height)
        return info
    except Exception:
        if temp.exists():
            temp.unlink()
        raise


def concat_copy(segments: list[Path], dest: Path, work: Path) -> None:
    work.mkdir(parents=True, exist_ok=True)
    listing = work / "concat.txt"
    lines = []
    for segment in segments:
        escaped = os.fspath(segment.resolve()).replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shared = [
        "ffmpeg",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        os.fspath(listing),
    ]
    try:
        run_ffmpeg([*shared, "-c", "copy", "-movflags", "+faststart", os.fspath(dest)])
    except RenderError:
        run_ffmpeg(
            [
                *shared,
                *encoder_args("fast_concat"),
                "-c:a",
                "aac",
                "-b:a",
                "96k",
                "-movflags",
                "+faststart",
                os.fspath(dest),
            ]
        )

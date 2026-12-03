"""FFmpeg argument builders for agent edits. They do not run FFmpeg."""

from __future__ import annotations

PRESETS = {
    "web": {"width": 1280, "height": 720, "crf": 23},
    "hd": {"width": 1920, "height": 1080, "crf": 20},
    "vertical": {"width": 1080, "height": 1920, "crf": 20},
    "square": {"width": 1080, "height": 1080, "crf": 20},
}


def _base(source: str) -> list[str]:
    return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", source]


def trim(source: str, dest: str, start_s: float, end_s: float) -> list[str]:
    if not 0 <= start_s < end_s:
        raise ValueError("trim end must be after the start")
    return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-ss", f"{start_s:.3f}", "-i", source, "-t", f"{end_s - start_s:.3f}",
            "-c", "copy", dest]


def cut_range(source: str, dest: str, start_s: float, end_s: float, *, has_audio: bool) -> list[str]:
    if not 0 < start_s < end_s:
        raise ValueError("cut range must fall inside the clip")
    if has_audio:
        graph = (f"[0:v]trim=start=0:end={start_s},setpts=PTS-STARTPTS[v0];"
                 f"[0:a]atrim=start=0:end={start_s},asetpts=PTS-STARTPTS[a0];"
                 f"[0:v]trim=start={end_s},setpts=PTS-STARTPTS[v1];"
                 f"[0:a]atrim=start={end_s},asetpts=PTS-STARTPTS[a1];"
                 "[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]")
        maps = ["-map", "[v]", "-map", "[a]"]
    else:
        graph = (f"[0:v]trim=start=0:end={start_s},setpts=PTS-STARTPTS[v0];"
                 f"[0:v]trim=start={end_s},setpts=PTS-STARTPTS[v1];"
                 "[v0][v1]concat=n=2:v=1:a=0[v]")
        maps = ["-map", "[v]"]
    return _base(source) + ["-filter_complex", graph, *maps, dest]


def concat_pair(first: str, second: str, dest: str, *, width: int, height: int, has_audio: bool) -> list[str]:
    transform = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                 f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps=30,setsar=1,setpts=PTS-STARTPTS")
    if has_audio:
        graph = (f"[0:v]{transform}[v0];[1:v]{transform}[v1];"
                 "[0:a]aresample=48000,asetpts=PTS-STARTPTS[a0];"
                 "[1:a]aresample=48000,asetpts=PTS-STARTPTS[a1];"
                 "[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]")
        maps = ["-map", "[v]", "-map", "[a]"]
    else:
        graph = f"[0:v]{transform}[v0];[1:v]{transform}[v1];[v0][v1]concat=n=2:v=1:a=0[v]"
        maps = ["-map", "[v]"]
    return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", first, "-i", second,
            "-filter_complex", graph, *maps, dest]


def text_overlay(source: str, dest: str, text: str, *, position: str = "bottom") -> list[str]:
    safe = text.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")[:120]
    y = {"top": "40", "center": "(h-text_h)/2", "bottom": "h-text_h-40"}.get(position, "h-text_h-40")
    draw = f"drawtext=text='{safe}':fontsize=36:fontcolor=white:x=(w-text_w)/2:y={y}"
    return _base(source) + ["-vf", draw, dest]


def replace_audio(video: str, audio: str, dest: str) -> list[str]:
    return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", video, "-i", audio,
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-shortest", dest]


def mix_audio(video: str, audio: str, dest: str, *, voice: float = 1.0, bed: float = 0.3) -> list[str]:
    graph = f"[0:a]volume={voice}[a0];[1:a]volume={bed}[a1];[a0][a1]amix=inputs=2:duration=first[a]"
    return ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", video, "-i", audio,
            "-filter_complex", graph, "-map", "0:v:0", "-map", "[a]", dest]


def aspect(source: str, dest: str, ratio: str) -> list[str]:
    if ratio == "16:9":
        width, height = 1920, 1080
    elif ratio == "9:16":
        width, height = 1080, 1920
    else:
        raise ValueError("ratio must be 16:9 or 9:16")
    filt = (f"scale={width}:{height}:force_original_aspect_ratio=increase,"
            f"crop={width}:{height}")
    return _base(source) + ["-vf", filt, dest]


def export_preset(source: str, dest: str, name: str) -> list[str]:
    preset = PRESETS.get(name)
    if not preset:
        raise ValueError(f"Unknown preset {name}. Choose web, hd, vertical, or square.")
    filt = (f"scale={preset['width']}:{preset['height']}:"
            "force_original_aspect_ratio=decrease,"
            f"pad={preset['width']}:{preset['height']}:(ow-iw)/2:(oh-ih)/2")
    return _base(source) + ["-vf", filt, "-c:v", "libx264", "-crf", str(preset["crf"]), "-c:a", "aac", dest]

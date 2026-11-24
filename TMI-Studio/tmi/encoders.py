"""Hardware encoder detection, per-profile FFmpeg encoder arguments, CPU fallback, 4K/HDR QC.

GPU encoders are only used after a real 1-second test encode proves they work. When no GPU
encoder works (or prefer_gpu is off) the arguments are byte-identical to the historic libx264
settings, so existing output does not change.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
from pathlib import Path
from typing import Callable

from tmi.errors import RenderError

log = logging.getLogger(__name__)

CANDIDATES: dict[str, list[str]] = {
    "h264": ["h264_nvenc", "h264_qsv", "h264_amf", "libx264"],
    "hevc": ["hevc_nvenc", "hevc_qsv", "hevc_amf", "libx265"],
}
CPU = {"h264": "libx264", "hevc": "libx265"}
PROFILES = ("youtube_1080p", "shorts_1080x1920", "4k", "hdr10", "fast_concat")
PROFILE_SIZE = {"youtube_1080p": (1920, 1080), "shorts_1080x1920": (1080, 1920),
                "4k": (3840, 2160), "hdr10": (3840, 2160)}
# Static HDR10 mastering metadata (P3-D65 1000-nit display, typical values).
MASTER_DISPLAY = "G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,1)"
MAX_CLL = "1000,400"
HDR_COLOR = ["-color_primaries", "bt2020", "-color_trc", "smpte2084", "-colorspace", "bt2020nc"]
# Encoders that support 10-bit output (Main10).
TEN_BIT = {"hevc_nvenc", "hevc_qsv", "hevc_amf", "libx265"}
# Encoders that can carry real HDR10 static metadata.
HDR_CAPABLE = {"libx265", "hevc_nvenc"}


class EncoderError(RenderError):
    pass


def _run(cmd: list[str], timeout: float = 30) -> subprocess.CompletedProcess:
    kwargs = {"capture_output": True, "check": False, "timeout": timeout}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(cmd, **kwargs)


def ffmpeg_version(runner: Callable = _run) -> str:
    try:
        out = runner(["ffmpeg", "-hide_banner", "-version"]).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    text = out.decode("utf-8", "replace") if isinstance(out, bytes) else str(out or "")
    return text.splitlines()[0].strip() if text else ""


def _listed(runner: Callable) -> set[str]:
    try:
        out = runner(["ffmpeg", "-hide_banner", "-encoders"]).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    text = out.decode("utf-8", "replace") if isinstance(out, bytes) else str(out or "")
    return {m.group(1) for m in re.finditer(r"^\s*V\S*\s+(\S+)", text, re.M)}


def _test_encode(name: str, runner: Callable, ten_bit: bool = False) -> bool:
    pix = "p010le" if ten_bit and name.endswith(("_nvenc", "_qsv", "_amf")) else (
        "yuv420p10le" if ten_bit else ("nv12" if name.endswith("_qsv") else "yuv420p"))
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
           "testsrc=size=640x360:rate=30:duration=1", "-pix_fmt", pix, "-c:v", name]
    if ten_bit and name.endswith("_nvenc"):
        cmd += ["-profile:v", "main10"]
    cmd += ["-f", "null", "-"]
    try:
        return runner(cmd, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _cache_path(data_dir: Path | None) -> Path:
    if data_dir is None:
        from tmi.paths import data_dir as default_dir
        data_dir = default_dir()
    return Path(data_dir) / "encoders.json"


def detect_encoders(data_dir: Path | None = None, *, refresh: bool = False,
                    runner: Callable = _run) -> dict:
    """Return {"ffmpeg_version", "available": {codec: [working encoders]}, "ten_bit": [...]}.

    Cached in <data_dir>/encoders.json keyed by ffmpeg version; refresh=True re-probes.
    """
    path = _cache_path(data_dir)
    version = ffmpeg_version(runner)
    if not refresh and path.exists():
        try:
            cached = json.loads(path.read_text(encoding="utf-8"))
            if cached.get("ffmpeg_version") == version:
                return cached
        except (OSError, ValueError):
            pass
    listed = _listed(runner)
    available: dict[str, list[str]] = {}
    ten_bit: list[str] = []
    for codec, names in CANDIDATES.items():
        available[codec] = [n for n in names if n in listed and _test_encode(n, runner)]
        ten_bit += [n for n in available[codec] if n in TEN_BIT and _test_encode(n, runner, True)]
    result = {"ffmpeg_version": version, "available": available, "ten_bit": ten_bit}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    except OSError:
        pass
    return result


def prefer_gpu_default() -> bool:
    return os.environ.get("TMI_PREFER_GPU", "1").strip().lower() not in ("0", "false", "no", "off")


def pick_encoder(codec: str, *, prefer_gpu: bool | None = None, detected: dict | None = None,
                 need_10bit: bool = False, need_hdr: bool = False) -> str:
    if prefer_gpu is None:
        prefer_gpu = prefer_gpu_default()
    cpu = CPU[codec]
    if not prefer_gpu:
        return cpu
    if detected is None:
        try:
            detected = detect_encoders()
        except Exception:  # detection must never break a render
            return cpu
    ten = set(detected.get("ten_bit", []))
    for name in detected.get("available", {}).get(codec, []):
        if name == cpu:
            continue
        if need_10bit and name not in ten:
            continue
        if need_hdr and name not in HDR_CAPABLE:
            continue
        return name
    return cpu


def _h264_args(enc: str, profile: str) -> list[str]:
    if enc == "h264_nvenc":
        return ["-c:v", enc, "-preset", "p5", "-rc", "vbr", "-cq", "19", "-b:v", "0",
                "-profile:v", "high", "-pix_fmt", "yuv420p"]
    if enc == "h264_qsv":
        return ["-c:v", enc, "-preset", "medium", "-global_quality", "20",
                "-profile:v", "high", "-pix_fmt", "nv12"]
    if enc == "h264_amf":
        return ["-c:v", enc, "-quality", "quality", "-rc", "cqp", "-qp_i", "20", "-qp_p", "20",
                "-profile:v", "high", "-pix_fmt", "yuv420p"]
    # Historic CPU settings, kept identical.
    return ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p"]


def _hevc_args(enc: str, ten_bit: bool, hdr: bool) -> list[str]:
    if enc == "hevc_nvenc":
        args = ["-c:v", enc, "-preset", "p5", "-rc", "vbr", "-cq", "21", "-b:v", "0",
                "-maxrate", "60M", "-bufsize", "120M"]
        args += ["-profile:v", "main10", "-pix_fmt", "p010le"] if ten_bit else ["-pix_fmt", "yuv420p"]
        if hdr:
            # nvenc emits mastering-display/CLL SEI from frame side data; color tags go in the VUI.
            args += ["-bsf:v", f"hevc_metadata=colour_primaries=9:transfer_characteristics=16:"
                               f"matrix_coefficients=9"]
        return args
    if enc == "hevc_qsv":
        args = ["-c:v", enc, "-preset", "medium", "-global_quality", "22"]
        return args + (["-profile:v", "main10", "-pix_fmt", "p010le"] if ten_bit else ["-pix_fmt", "nv12"])
    if enc == "hevc_amf":
        args = ["-c:v", enc, "-quality", "quality", "-rc", "cqp", "-qp_i", "22", "-qp_p", "22"]
        return args + (["-profile:v", "main10", "-pix_fmt", "p010le"] if ten_bit else ["-pix_fmt", "yuv420p"])
    args = ["-c:v", "libx265", "-preset", "medium", "-crf", "20", "-tag:v", "hvc1"]
    if ten_bit:
        args += ["-profile:v", "main10", "-pix_fmt", "yuv420p10le"]
    else:
        args += ["-pix_fmt", "yuv420p"]
    if hdr:
        args += ["-x265-params", "hdr-opt=1:repeat-headers=1:colorprim=bt2020:transfer=smpte2084:"
                                 f"colormatrix=bt2020nc:master-display={MASTER_DISPLAY}:max-cll={MAX_CLL}"]
    return args


def encoder_args(profile: str = "youtube_1080p", *, prefer_gpu: bool | None = None,
                 detected: dict | None = None, encoder: str | None = None) -> list[str]:
    """FFmpeg video-encoder arguments for a delivery profile.

    `encoder` forces a specific encoder (used by the CPU fallback). Scaling is not included;
    see PROFILE_SIZE / scale_filter() for target dimensions.
    """
    if profile not in PROFILES:
        raise ValueError(f"Unknown encoder profile: {profile}")
    if profile == "fast_concat":
        return ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "32", "-pix_fmt", "yuv420p"]
    if profile in ("youtube_1080p", "shorts_1080x1920"):
        enc = encoder or pick_encoder("h264", prefer_gpu=prefer_gpu, detected=detected)
        return _h264_args(enc, profile)
    hdr = profile == "hdr10"
    if encoder:
        enc = encoder
    else:
        enc = pick_encoder("hevc", prefer_gpu=prefer_gpu, detected=detected,
                           need_10bit=hdr, need_hdr=hdr)
    if hdr and enc not in HDR_CAPABLE:
        raise EncoderError(f"HDR10 output is not supported by encoder {enc}; refusing to "
                           "produce a file that claims HDR without proper metadata")
    if hdr and enc == "libx265" and detected is not None and "libx265" not in detected.get("ten_bit", ["libx265"]):
        raise EncoderError("This FFmpeg build's libx265 cannot encode 10-bit; HDR10 unavailable")
    ten_bit = hdr or (profile == "4k" and (enc == "libx265" or enc in set((detected or {}).get("ten_bit", []))))
    args = _hevc_args(enc, ten_bit, hdr)
    if hdr:
        args += HDR_COLOR
    return args


def scale_filter(profile: str) -> str | None:
    size = PROFILE_SIZE.get(profile)
    if not size:
        return None
    w, h = size
    vf = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2"
    if profile == "hdr10":
        # Convert the SDR BT.709 master into PQ/BT.2020 (SDR white -> 203 nits, BT.2408);
        # tagging alone would display SDR white near peak brightness.
        vf += (",format=yuv420p10le,zscale=tin=bt709:min=bt709:pin=bt709:rin=tv:"
               "t=smpte2084:m=bt2020nc:p=bt2020:r=tv:npl=203,format=yuv420p10le")
    return vf


def is_gpu(args: list[str]) -> bool:
    try:
        name = args[args.index("-c:v") + 1]
    except (ValueError, IndexError):
        return False
    return name.endswith(("_nvenc", "_qsv", "_amf"))


def run_with_fallback(build: Callable[[list[str]], list[str]], profile: str,
                      execute: Callable[[list[str]], None], *, prefer_gpu: bool | None = None,
                      detected: dict | None = None) -> list[str]:
    """Run build(encoder_args) via execute; if a GPU encode fails, retry once on CPU.

    Returns the encoder args that succeeded.
    """
    args = encoder_args(profile, prefer_gpu=prefer_gpu, detected=detected)
    try:
        execute(build(args))
        return args
    except Exception as exc:
        if not is_gpu(args):
            raise
        codec = "h264" if profile in ("youtube_1080p", "shorts_1080x1920") else "hevc"
        log.warning("GPU encode failed (%s); retrying once with %s", str(exc)[:200], CPU[codec])
        cpu_args = encoder_args(profile, encoder=CPU[codec], detected=detected)
        execute(build(cpu_args))
        return cpu_args


def validate_profile_output(path: Path, profile: str, runner: Callable = _run) -> dict:
    """QC for 4K dimensions and HDR10 color metadata via ffprobe."""
    out = runner(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                  "stream=width,height,codec_name,pix_fmt,color_transfer,color_primaries,color_space",
                  "-of", "json", str(path)]).stdout
    text = out.decode("utf-8", "replace") if isinstance(out, bytes) else str(out or "{}")
    streams = json.loads(text or "{}").get("streams") or [{}]
    s = streams[0]
    errors: list[str] = []
    if profile in PROFILE_SIZE:
        w, h = PROFILE_SIZE[profile]
        if (s.get("width"), s.get("height")) != (w, h):
            errors.append(f"expected {w}x{h}, got {s.get('width')}x{s.get('height')}")
    if profile == "hdr10":
        if s.get("color_transfer") != "smpte2084":
            errors.append(f"color_transfer {s.get('color_transfer')} != smpte2084")
        if s.get("color_primaries") != "bt2020":
            errors.append(f"color_primaries {s.get('color_primaries')} != bt2020")
        if "10" not in str(s.get("pix_fmt", "")):
            errors.append(f"pix_fmt {s.get('pix_fmt')} is not 10-bit")
    return {"ok": not errors, "errors": errors, "stream": s}

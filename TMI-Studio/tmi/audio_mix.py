"""Narration + background music mixing with ducking, SFX, and loudness mastering.

Targets match tmi.media.AudioMastering: -14 LUFS integrated, -1.5 dBTP true peak.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from tmi.errors import RenderError
from tmi.media import AudioMastering

_MASTER = AudioMastering()
TARGET_LUFS = _MASTER.integrated_lufs
TARGET_TP = _MASTER.true_peak_dbtp
TARGET_LRA = _MASTER.loudness_range
SAMPLE_RATE = _MASTER.sample_rate
LUFS_TOLERANCE = 1.0
TP_CEILING = -1.0
_FMT = f"aformat=sample_fmts=fltp:sample_rates={SAMPLE_RATE}:channel_layouts=stereo"


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    kwargs = {"capture_output": True, "check": False}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    done = subprocess.run(cmd, **kwargs)
    if done.returncode != 0:
        tail = done.stderr.decode("utf-8", errors="replace")[-1500:]
        raise RenderError(tail or f"ffmpeg exited {done.returncode}")
    return done


def _probe(path: Path) -> dict:
    done = _run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", os.fspath(path)])
    return json.loads(done.stdout.decode("utf-8", errors="replace") or "{}")


def _duration(path: Path) -> float:
    info = _probe(path)
    dur = info.get("format", {}).get("duration")
    if dur is None:
        raise RenderError(f"could not determine duration of {path}")
    return float(dur)


def _require_audio(path: Path, label: str) -> None:
    path = Path(path)
    if not path.is_file():
        raise RenderError(f"{label} file is missing: {path}")
    try:
        info = _probe(path)
    except RenderError as exc:
        raise RenderError(f"{label} file is not readable media: {path}") from exc
    if not any(s.get("codec_type") == "audio" for s in info.get("streams", [])):
        raise RenderError(f"{label} file has no audio stream: {path}")


def _filter_available(name: str) -> bool:
    try:
        done = _run(["ffmpeg", "-hide_banner", "-filters"])
    except (RenderError, OSError):
        return False
    return re.search(rf"\s{re.escape(name)}\s", done.stdout.decode("utf-8", errors="replace")) is not None


def measure_loudness(path: Path) -> dict:
    """Return integrated LUFS, true peak, LRA and threshold (loudnorm JSON analysis)."""
    done = _run([
        "ffmpeg", "-hide_banner", "-nostats", "-i", os.fspath(path),
        "-af", f"loudnorm=I={TARGET_LUFS}:TP={TARGET_TP}:LRA={TARGET_LRA}:print_format=json",
        "-f", "null", "-",
    ])
    stderr = done.stderr.decode("utf-8", errors="replace")
    for cand in reversed(re.findall(r"\{[^{}]*\}", stderr, flags=re.DOTALL)):
        try:
            data = json.loads(cand)
        except json.JSONDecodeError:
            continue
        if "input_i" in data:
            return {
                "integrated_lufs": float(data["input_i"]),
                "true_peak_dbtp": float(data["input_tp"]),
                "lra": float(data["input_lra"]),
                "threshold": float(data["input_thresh"]),
            }
    raise RenderError("loudnorm analysis returned no JSON")


def verify_loudness(measured: dict, target_lufs: float = TARGET_LUFS) -> None:
    if not math.isfinite(measured["integrated_lufs"]) or abs(measured["integrated_lufs"] - target_lufs) > LUFS_TOLERANCE:
        raise RenderError(
            f"integrated loudness {measured['integrated_lufs']:.2f} LUFS outside {target_lufs}±{LUFS_TOLERANCE} LU"
        )
    if measured["true_peak_dbtp"] > TP_CEILING:
        raise RenderError(f"true peak {measured['true_peak_dbtp']:.2f} dBTP exceeds {TP_CEILING} dBTP")


def _speech_intervals(narration: Path, duration: float, noise_db: float = -40.0, min_sil: float = 0.25) -> list[tuple[float, float]]:
    done = _run(["ffmpeg", "-hide_banner", "-nostats", "-i", os.fspath(narration),
                 "-af", f"silencedetect=n={noise_db}dB:d={min_sil}", "-f", "null", "-"])
    text = done.stderr.decode("utf-8", errors="replace")
    starts = [float(x) for x in re.findall(r"silence_start:\s*(-?[\d.]+)", text)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([\d.]+)", text)]
    silences = [(max(0.0, s), ends[i] if i < len(ends) else duration) for i, s in enumerate(starts)]
    speech, cur = [], 0.0
    for s, e in silences:
        if s > cur:
            speech.append((cur, s))
        cur = max(cur, e)
    if cur < duration:
        speech.append((cur, duration))
    return speech


def _duck_by_volume(intervals: list[tuple[float, float]], duck_db: float, attack: float, release: float) -> str:
    """Volume automation fallback: gain ramps into duck_db around each speech interval."""
    if not intervals:
        return "anull"
    terms = []
    for s, e in intervals:
        # 1 inside [s,e], linear ramps of attack before s and release after e
        terms.append(
            f"clip(min((t-({s - attack:.3f}))/{attack:.3f},(({e + release:.3f})-t)/{release:.3f}),0,1)"
        )
    amount = "max(" + ",".join(terms) + ")" if len(terms) > 1 else terms[0]
    # nested max only takes two args in ffmpeg; fold
    if len(terms) > 2:
        amount = terms[0]
        for term in terms[1:]:
            amount = f"max({amount},{term})"
    return f"volume='pow(10,({duck_db:.2f}*{amount})/20)':eval=frame"


def mix_with_music(
    narration: Path,
    music: Path,
    output: Path,
    *,
    music_license: str,
    duck_db: float = -12.0,
    attack_ms: float = 20.0,
    release_ms: float = 400.0,
    music_gain_db: float = -18.0,
    fade_in: float = 2.0,
    fade_out: float = 3.0,
    loop_music: bool = True,
    sfx: Sequence[tuple[Path, float, float]] = (),
    use_sidechain: bool | None = None,
) -> dict:
    """Mix narration over ducked music (+ optional SFX), master to -14 LUFS / -1.5 dBTP.

    Output codec follows extension: .wav -> PCM 24-bit, otherwise AAC 192k (.m4a/.aac/.mp4).
    Writes ``<output>.license.json`` sidecar. Returns a report dict incl. measured loudness.
    """
    if not music_license or not str(music_license).strip():
        raise RenderError("music_license is required (e.g. 'own' or 'royalty-free: <source>')")
    narration, music, output = Path(narration), Path(music), Path(output)
    _require_audio(narration, "narration")
    _require_audio(music, "music")
    sfx = [(Path(p), float(at), float(g)) for p, at, g in sfx]
    for p, at, _ in sfx:
        _require_audio(p, "sfx")
        if at < 0:
            raise RenderError(f"sfx offset must be >= 0: {p}")
    if duck_db > 0 or attack_ms <= 0 or release_ms <= 0 or fade_in < 0 or fade_out < 0:
        raise RenderError("invalid ducking/fade parameters")

    dur = _duration(narration)
    if not loop_music and _duration(music) < dur:
        # allowed: music simply ends; pad with silence
        pass
    if use_sidechain is None:
        use_sidechain = _filter_available("sidechaincompress")

    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tmi_mix_") as tmp:
        premix = Path(tmp) / "premix.wav"
        inputs = ["-i", os.fspath(narration)]
        inputs += (["-stream_loop", "-1"] if loop_music else []) + ["-i", os.fspath(music)]
        for p, _, _ in sfx:
            inputs += ["-i", os.fspath(p)]

        fo_start = max(0.0, dur - fade_out)
        music_chain = (
            f"[1:a]{_FMT},volume={music_gain_db}dB,apad,atrim=0:{dur:.3f},asetpts=PTS-STARTPTS"
            + (f",afade=t=in:st=0:d={fade_in}" if fade_in > 0 else "")
            + (f",afade=t=out:st={fo_start:.3f}:d={fade_out}" if fade_out > 0 else "")
        )
        parts = [f"[0:a]{_FMT},asplit=2[nar][key]", music_chain + "[mus]"]
        if use_sidechain:
            # Key well above threshold (~24 dB over); ratio chosen so reduction ~= |duck_db|.
            over = 24.0
            depth = min(abs(duck_db), over - 0.5)
            ratio = 1.0 if depth <= 0 else min(20.0, over / (over - depth))
            parts.append(
                f"[mus][key]sidechaincompress=threshold=0.015:ratio={ratio:.3f}:"
                f"attack={attack_ms}:release={release_ms}:makeup=1:link=maximum[duck]"
            )
            method = "sidechaincompress"
        else:
            spans = _speech_intervals(narration, dur)
            parts.append("[key]anullsink")
            parts.append(f"[mus]{_duck_by_volume(spans, duck_db, attack_ms / 1000, release_ms / 1000)}[duck]")
            method = "silencedetect-volume"
        mix_labels = ["[nar]", "[duck]"]
        for i, (_, at, gain) in enumerate(sfx):
            parts.append(f"[{i + 2}:a]{_FMT},volume={gain}dB,adelay={int(round(at * 1000))}:all=1[s{i}]")
            mix_labels.append(f"[s{i}]")
        parts.append(
            "".join(mix_labels)
            + f"amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0:normalize=0,"
            f"atrim=0:{dur:.3f}[out]"
        )
        _run(["ffmpeg", "-y", "-hide_banner", *inputs, "-filter_complex", ";".join(parts),
              "-map", "[out]", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_f32le", os.fspath(premix)])

        first = measure_loudness(premix)
        ln = (
            f"loudnorm=I={TARGET_LUFS}:TP={TARGET_TP}:LRA={TARGET_LRA}:"
            f"measured_I={first['integrated_lufs']}:measured_TP={first['true_peak_dbtp']}:"
            f"measured_LRA={first['lra']}:measured_thresh={first['threshold']}:linear=true"
        )
        is_wav = output.suffix.lower() == ".wav"
        codec = ["-c:a", "pcm_s24le"] if is_wav else ["-c:a", "aac", "-b:a", "192k"]
        temp_out = output.with_name(output.stem + ".partial" + output.suffix)
        _run(["ffmpeg", "-y", "-hide_banner", "-i", os.fspath(premix), "-af", ln,
              "-ar", str(SAMPLE_RATE), "-ac", "2", *codec, os.fspath(temp_out)])
        try:
            measured = measure_loudness(temp_out)
            delta = TARGET_LUFS - measured["integrated_lufs"]
            if math.isfinite(delta) and abs(delta) > 0.5:
                # loudnorm falls back to dynamic mode (and can undershoot) when linear
                # gain would breach the TP ceiling or LRA; correct with gain + limiter.
                fixed = Path(tmp) / ("fixed" + output.suffix)
                limit = 10 ** ((TARGET_TP - 0.5) / 20)
                _run(["ffmpeg", "-y", "-hide_banner", "-i", os.fspath(temp_out), "-af",
                      f"volume={delta:.2f}dB,alimiter=limit={limit:.4f}:attack=2:release=50:level=disabled",
                      "-ar", str(SAMPLE_RATE), "-ac", "2", *codec, os.fspath(fixed)])
                os.replace(fixed, temp_out)
                measured = measure_loudness(temp_out)
            verify_loudness(measured)
        except Exception:
            temp_out.unlink(missing_ok=True)
            raise
        os.replace(temp_out, output)

    report = {
        "output": os.fspath(output),
        "narration": os.fspath(narration),
        "music": os.fspath(music),
        "music_license": str(music_license).strip(),
        "duck_method": method,
        "duck_db": duck_db,
        "music_gain_db": music_gain_db,
        "duration_s": round(_duration(output), 3),
        "sfx": [{"path": os.fspath(p), "at_s": at, "gain_db": g} for p, at, g in sfx],
        "loudness": measured,
        "pre_normalization": first,
        "created_utc": datetime.now(timezone.utc).isoformat(),
    }
    sidecar = output.with_name(output.name + ".license.json")
    sidecar.write_text(json.dumps(report, indent=2), encoding="utf-8")
    report["sidecar"] = os.fspath(sidecar)
    return report


def replace_audio_in_video(video: Path, mixed_audio: Path, output: Path) -> dict:
    """Mux mixed_audio into video, copying the video stream (no re-encode); AAC 192k audio."""
    video, mixed_audio, output = Path(video), Path(mixed_audio), Path(output)
    if not video.is_file():
        raise RenderError(f"video file is missing: {video}")
    if not any(s.get("codec_type") == "video" for s in _probe(video).get("streams", [])):
        raise RenderError(f"no video stream in {video}")
    _require_audio(mixed_audio, "mixed audio")
    output.parent.mkdir(parents=True, exist_ok=True)
    temp_out = output.with_name(output.stem + ".partial" + output.suffix)
    _run(["ffmpeg", "-y", "-hide_banner", "-i", os.fspath(video), "-i", os.fspath(mixed_audio),
          "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
          "-shortest", "-movflags", "+faststart", os.fspath(temp_out)])
    os.replace(temp_out, output)
    info = _probe(output)
    return {
        "output": os.fspath(output),
        "streams": [s.get("codec_type") for s in info.get("streams", [])],
        "duration_s": float(info.get("format", {}).get("duration", 0.0)),
    }

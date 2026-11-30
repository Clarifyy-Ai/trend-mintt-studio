"""Local DJ mixing engine: analyse songs, plan a beatmatched harmonic mix, render and verify it.

Free and offline: FFmpeg (decode, rubberband/atempo stretch, filters, loudnorm, MP3) + numpy.
Beat tracking is an onset-autocorrelation tempo estimator (spectral flux over ffmpeg-decoded
PCM) refined by a least-squares fit of sample-accurate attack times, so BPM is typically within
a few hundredths of a BPM on steady-tempo music. Key is a chroma / Krumhansl-Schmuckler estimate
mapped to the Camelot wheel. librosa/aubio are not required (librosa pulls numba, llvmlite,
scipy and scikit-learn, ~200 MB, for no accuracy gain on this task).

Limits: assumes a steady tempo per track (no tempo-map following), downbeats are guessed from
accent strength (4/4 only), keys are estimates, and tempo matching is only applied within ±8% -
other tracks are mixed un-stretched with a short (<=2 bar) blend.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from tmi.audio_mix import LUFS_TOLERANCE, TARGET_LUFS, TARGET_TP, TP_CEILING
from tmi.errors import RenderError

AUDIO_SUFFIXES = {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".aif", ".aiff", ".wma"}
ANALYSIS_SR = 22050
NFFT = 1024
HOP = 256
MIX_SR = 44100
MAX_TRACKS = 40
MAX_ANALYSIS_S = 900.0
TEMPO_TOLERANCE = 0.08
STYLES = {
    # default crossfade bars, EQ bass swap, skip intro bars
    "smooth": {"bars": 16, "eq_swap": False},
    "club": {"bars": 16, "eq_swap": True},
    "radio": {"bars": 4, "eq_swap": False},
}
NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
_KS_MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
_KS_MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


class DJMixError(RenderError):
    """A mix failed validation; ``report`` holds the individual checks."""

    def __init__(self, message: str, report: dict | None = None):
        super().__init__(message)
        self.report = report or {}


# ----------------------------------------------------------------------------- ffmpeg helpers

def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    kwargs: dict[str, Any] = {"capture_output": True, "check": False}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        done = subprocess.run(cmd, **kwargs)
    except FileNotFoundError as exc:
        raise RenderError(f"{cmd[0]} is not installed or not on PATH") from exc
    if done.returncode != 0:
        tail = done.stderr.decode("utf-8", errors="replace")[-1500:]
        raise RenderError(tail or f"{cmd[0]} exited {done.returncode}")
    return done


def _probe_duration(path: Path) -> float:
    done = _run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", os.fspath(path)])
    info = json.loads(done.stdout.decode("utf-8", errors="replace") or "{}")
    if not any(s.get("codec_type") == "audio" for s in info.get("streams", [])):
        raise RenderError(f"no audio stream in {Path(path).name}")
    dur = info.get("format", {}).get("duration")
    if dur is None:
        raise RenderError(f"could not determine duration of {Path(path).name}")
    return float(dur)


_FILTER_CACHE: dict[str, bool] = {}


def _has_filter(name: str) -> bool:
    if name not in _FILTER_CACHE:
        try:
            out = _run(["ffmpeg", "-hide_banner", "-filters"]).stdout.decode("utf-8", errors="replace")
            _FILTER_CACHE[name] = re.search(rf"\s{re.escape(name)}\s", out) is not None
        except (RenderError, OSError):
            _FILTER_CACHE[name] = False
    return _FILTER_CACHE[name]


def _decode_mono(path: Path, sr: int = ANALYSIS_SR, max_s: float | None = None) -> np.ndarray:
    cmd = ["ffmpeg", "-v", "error", "-nostdin", "-i", os.fspath(path)]
    if max_s:
        cmd += ["-t", f"{max_s:.3f}"]
    cmd += ["-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
    data = _run(cmd).stdout
    return np.frombuffer(data, dtype="<f4").astype(np.float32)


def ebur128_loudness(path: Path) -> dict:
    """Fast EBU R128 integrated loudness + sample peak (ffmpeg ebur128 filter)."""
    done = _run(["ffmpeg", "-hide_banner", "-nostats", "-nostdin", "-i", os.fspath(path),
                 "-af", "ebur128=peak=sample", "-f", "null", "-"])
    text = done.stderr.decode("utf-8", errors="replace")
    summary = text[text.rfind("Summary:"):] if "Summary:" in text else text
    i = re.search(r"I:\s*(-?[\d.]+|-inf)\s*LUFS", summary)
    pk = re.search(r"Peak:\s*(-?[\d.]+|-inf)\s*dBFS", summary)
    lufs = float(i.group(1)) if i else float("-inf")
    return {"integrated_lufs": lufs, "sample_peak_dbfs": float(pk.group(1)) if pk else float("nan")}


def _decode_check(path: Path) -> None:
    done = _run(["ffmpeg", "-v", "error", "-nostdin", "-i", os.fspath(path), "-f", "null", "-"])
    err = done.stderr.decode("utf-8", errors="replace").strip()
    if err:
        raise RenderError(f"decode errors in {Path(path).name}: {err[-300:]}")


# ----------------------------------------------------------------------------- path validation

def _ctx_get(ctx, key):
    if ctx is None:
        return None
    return ctx.get(key) if isinstance(ctx, dict) else getattr(ctx, key, None)


def _ctx_data_dir(ctx) -> Path:
    raw = _ctx_get(ctx, "data_dir")
    if raw is None:
        settings = _ctx_get(ctx, "settings")
        raw = getattr(settings, "data_dir", None) if settings is not None else None
    if raw is None:
        from tmi.paths import data_dir
        raw = data_dir()
    return Path(raw).resolve()


def _ctx_roots(ctx) -> list[Path]:
    roots = [_ctx_data_dir(ctx)]
    for key in ("allowed_paths", "approved_dirs", "approved_paths"):
        for item in _ctx_get(ctx, key) or []:
            try:
                roots.append(Path(item).expanduser().resolve())
            except (OSError, RuntimeError):
                continue
    return roots


def validate_track_path(raw: str | os.PathLike, roots: Iterable[Path]) -> Path:
    """Accept only existing audio files inside the data dir or a user-approved file/folder."""
    if not raw or not str(raw).strip():
        raise ValueError("empty track path")
    path = Path(str(raw)).expanduser()
    try:
        path = path.resolve(strict=False)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"invalid track path: {raw}") from exc
    if path.suffix.lower() not in AUDIO_SUFFIXES:
        raise ValueError(f"unsupported audio type '{path.suffix}' for {path.name}")
    if not any(path == r or path.is_relative_to(r) for r in roots):
        raise ValueError(f"{path.name} is outside the data folder and the folders you approved")
    if not path.is_file():
        raise ValueError(f"track not found: {path.name}")
    return path


# ----------------------------------------------------------------------------- analysis

def _onset_envelope(y: np.ndarray) -> np.ndarray:
    """Half-wave rectified log-spectral flux, one value per HOP samples."""
    if len(y) < NFFT * 4:
        return np.zeros(1)
    frames = sliding_window_view(y, NFFT)[::HOP]
    win = np.hanning(NFFT).astype(np.float32)
    env = np.zeros(frames.shape[0])
    prev = None
    for s in range(0, frames.shape[0], 2048):
        mag = np.log1p(1000.0 * np.abs(np.fft.rfft(frames[s:s + 2048] * win, axis=1)))
        first = mag[:1] if prev is None else prev[None, :]
        env[s:s + len(mag)] = np.maximum(np.diff(mag, axis=0, prepend=first), 0.0).sum(axis=1)
        prev = mag[-1]
    return env


def _coarse_tempo(env: np.ndarray, fe: float) -> tuple[float, float]:
    win = max(3, int(fe))
    x = env - np.convolve(env, np.ones(win) / win, mode="same")
    n = len(x)
    spec = np.fft.rfft(x, 2 * n)
    acf = np.fft.irfft(np.abs(spec) ** 2)[:n]
    if acf[0] <= 0:
        return 0.0, 0.0
    acf = acf / acf[0]
    bpms = np.arange(60.0, 200.0, 0.05)
    lags = 60.0 * fe / bpms
    idx = np.arange(n)
    score = np.zeros_like(bpms)
    for k in range(1, 5):
        score += np.interp(k * lags, idx, acf, right=0.0)
    prior = np.exp(-0.5 * (np.log2(bpms / 122.0) / 0.5) ** 2)
    weighted = np.maximum(score, 0) * prior
    i = int(np.argmax(weighted))
    return float(bpms[i]), float(score[i] / 4.0)


def _attack_time(yh: np.ndarray, sr: int, t: float, radius: float, floor: float) -> tuple[float, float]:
    """Sample-accurate attack near t on a pre-emphasised signal: argmax of the log-energy jump
    between adjacent 4 ms windows (pre-emphasis stops low sines/kick bodies dominating)."""
    w = max(8, int(0.004 * sr))
    a = int((t - radius) * sr) - w
    b = int((t + radius) * sr) + w
    if a < 0 or b > len(yh):
        return t, 0.0
    seg = yh[a:b].astype(np.float64) ** 2
    c = np.concatenate([[0.0], np.cumsum(seg)])
    e = c[w:] - c[:-w]  # e[j] = energy of seg[j:j+w]
    le = np.log10(e + floor)
    d = le[w:] - le[:-w]  # jump at window start j+w
    j = int(np.argmax(d))
    return (a + j + w) / sr, float(d[j])


def _fit_grid(yh, sr, floor, period, icpt, kmax, radius):
    ks, ts, ss = [], [], []
    for kk in range(kmax):
        t, s = _attack_time(yh, sr, icpt + kk * period, radius, floor)
        if s > 0.05:
            ks.append(kk)
            ts.append(t)
            ss.append(s)
    if len(ks) < 6:
        return None
    ks_a, ts_a, ss_a = np.array(ks, float), np.array(ts), np.array(ss)
    keep = ss_a >= 0.5 * np.median(ss_a)
    for _ in range(4):
        if keep.sum() < 6:
            return None
        slope, b0 = np.polyfit(ks_a[keep], ts_a[keep], 1)
        res = ts_a - (slope * ks_a + b0)
        mad = np.median(np.abs(res[keep])) + 1e-6
        keep = keep & (np.abs(res) <= max(0.006, 4 * mad))
    if keep.sum() < 6:
        return None
    slope, b0 = np.polyfit(ks_a[keep], ts_a[keep], 1)
    return float(slope), float(b0), int(keep.sum())


def _beat_grid(y: np.ndarray, sr: int, env: np.ndarray, fe: float, bpm0: float) -> tuple[float, float, int]:
    """Return (period_s, t0_s, n_fit_beats): least-squares fit over refined attack times,
    widened in passes (32 beats, 128 beats, all) so a slightly-off coarse tempo cannot drift."""
    p_frames = 60.0 * fe / bpm0
    idx = np.arange(len(env))
    nbeats = int((len(env) - p_frames) / p_frames)
    if nbeats < 4:
        raise RenderError("track too short to find a beat")
    k = np.arange(min(nbeats, 32))
    phases = np.arange(0.0, p_frames, 0.25)
    scores = [np.interp(ph + k * p_frames, idx, env).sum() for ph in phases]
    ph = phases[int(np.argmax(scores))]
    period = 60.0 / bpm0
    icpt = ph / fe + NFFT / 2 / sr - 0.01
    fallback = (period, icpt % period, 0)
    yh = np.diff(np.diff(y.astype(np.float32), prepend=np.float32(0)), prepend=np.float32(0))
    w = max(8, int(0.004 * sr))
    floor = 0.01 * float(np.mean(np.square(yh, dtype=np.float64))) * w + 1e-12
    dur = len(y) / sr
    n_fit = 0
    for span in (32, 128, None):
        kmax = int((dur - icpt) / period) if span is None else min(span, int((dur - icpt) / period))
        radius = min(0.06, 0.15 * period) if n_fit == 0 else min(0.03, 0.08 * period)
        fit = _fit_grid(yh, sr, floor, period, icpt, kmax, radius)
        if fit is None:
            return fallback if n_fit == 0 else (period, icpt % period, n_fit)
        period, icpt, n_fit = fit
        if span is not None and span >= int((dur - icpt) / period):
            break
    return period, icpt % period, n_fit


def _sound_bounds(y: np.ndarray, sr: int) -> tuple[float, float]:
    blk = int(0.05 * sr)
    n = len(y) // blk
    if n == 0:
        return 0.0, 0.0
    rms = np.sqrt(np.mean(y[: n * blk].astype(np.float64).reshape(n, blk) ** 2, axis=1) + 1e-12)
    db = 20 * np.log10(rms)
    thr = max(-60.0, float(db.max()) - 40.0)
    on = np.nonzero(db > thr)[0]
    if len(on) == 0:
        return 0.0, 0.0
    return on[0] * blk / sr, (on[-1] + 1) * blk / sr


def camelot(pc: int, mode: str) -> str:
    major_pc = pc % 12 if mode == "major" else (pc + 3) % 12
    num = (7 * major_pc) % 12 + 8
    num = (num - 1) % 12 + 1
    return f"{num}{'B' if mode == 'major' else 'A'}"


def camelot_distance(a: str, b: str) -> int:
    na, la = int(a[:-1]), a[-1]
    nb, lb = int(b[:-1]), b[-1]
    d = abs(na - nb) % 12
    d = min(d, 12 - d)
    return d if la == lb else d + 1


def _estimate_key(y: np.ndarray, sr: int) -> dict:
    n = 8192
    if len(y) < n:
        return {"key": None, "camelot": None, "key_confidence": 0.0}
    frames = sliding_window_view(y, n)[::n]
    if frames.shape[0] > 400:
        frames = frames[np.linspace(0, frames.shape[0] - 1, 400).astype(int)]
    mag = np.abs(np.fft.rfft(frames * np.hanning(n).astype(np.float32), axis=1)) ** 2
    freqs = np.fft.rfftfreq(n, 1.0 / sr)
    sel = (freqs >= 65.0) & (freqs <= 2100.0)
    pcs = np.round(69 + 12 * np.log2(freqs[sel] / 440.0)).astype(int) % 12
    onehot = np.zeros((sel.sum(), 12))
    onehot[np.arange(sel.sum()), pcs] = 1.0
    chroma = mag[:, sel] @ onehot
    tot = chroma.sum(axis=1, keepdims=True)
    loud = tot[:, 0] > (tot.max() * 1e-3 if tot.size else 0)
    if not loud.any():
        return {"key": None, "camelot": None, "key_confidence": 0.0}
    prof = (chroma[loud] / tot[loud]).mean(axis=0)
    results = []
    for pc in range(12):
        for mode, tpl in (("major", _KS_MAJOR), ("minor", _KS_MINOR)):
            results.append((float(np.corrcoef(prof, np.roll(tpl, pc))[0, 1]), pc, mode))
    results.sort(reverse=True)
    best, second = results[0], results[1]
    return {"key": f"{NOTE_NAMES[best[1]]} {best[2]}", "camelot": camelot(best[1], best[2]),
            "key_confidence": round(best[0] - second[0], 4)}


_ANALYSIS_CACHE: dict[tuple, dict] = {}


def analyze_track(path: str | os.PathLike) -> dict:
    """BPM, beat grid, downbeats, key (Camelot), loudness and sound bounds of one file."""
    path = Path(path)
    st = path.stat()
    cache_key = (os.fspath(path.resolve()), st.st_size, st.st_mtime_ns)
    if cache_key in _ANALYSIS_CACHE:
        return dict(_ANALYSIS_CACHE[cache_key])
    duration = _probe_duration(path)
    y = _decode_mono(path, ANALYSIS_SR, MAX_ANALYSIS_S)
    if len(y) < ANALYSIS_SR * 8:
        raise RenderError(f"{path.name} is too short to mix (needs at least 8 s of audio)")
    first_sound, last_sound = _sound_bounds(y, ANALYSIS_SR)
    if last_sound <= first_sound:
        raise RenderError(f"{path.name} is silent")
    if duration > MAX_ANALYSIS_S:
        last_sound = duration  # grid extrapolated beyond the analysed window
    fe = ANALYSIS_SR / HOP
    env = _onset_envelope(y)
    bpm0, tempo_conf = _coarse_tempo(env, fe)
    if bpm0 <= 0 or tempo_conf <= 0.02:
        raise RenderError(f"no steady beat found in {path.name}")
    period, t0, n_fit = _beat_grid(y, ANALYSIS_SR, env, fe, bpm0)
    bpm = 60.0 / period
    while bpm < 80.0:
        bpm, period = bpm * 2, period / 2
    while bpm > 180.0:
        bpm, period = bpm / 2, period * 2
    t0 = t0 % period
    beats = np.arange(t0, duration, period)
    # downbeat phase: which beat of every four carries the strongest onsets
    frames = np.clip(np.round((beats - NFFT / 2 / ANALYSIS_SR) * fe).astype(int), 0, len(env) - 1)
    strength = np.array([env[max(0, f - 2): f + 3].max() for f in frames])
    usable = beats < len(y) / ANALYSIS_SR
    phase_scores = [float(strength[usable][i::4].mean()) if usable[i::4].any() else 0.0 for i in range(4)]
    order = sorted(range(4), key=lambda i: -phase_scores[i])
    db_phase = order[0]
    db_conf = (phase_scores[order[0]] - phase_scores[order[1]]) / (phase_scores[order[0]] + 1e-9)
    downbeats = beats[db_phase::4]
    key = _estimate_key(y, ANALYSIS_SR)
    loud = ebur128_loudness(path)
    if not math.isfinite(loud["integrated_lufs"]) or loud["integrated_lufs"] < -70:
        raise RenderError(f"{path.name} has no measurable loudness")
    first_db = next((float(d) for d in downbeats if d >= first_sound - 0.03), float(downbeats[0]))
    result = {
        "path": os.fspath(path),
        "title": path.stem,
        "duration_s": round(duration, 3),
        "bpm": round(bpm, 3),
        "beat_period_s": period,
        "beat_offset_s": round(t0, 4),
        "beats_fitted": n_fit,
        "tempo_confidence": round(tempo_conf, 3),
        "downbeat_phase": int(db_phase),
        "downbeat_confidence": round(float(db_conf), 3),
        "first_downbeat_s": round(first_db, 4),
        "downbeats_s": [round(float(d), 4) for d in downbeats],
        "first_sound_s": round(float(first_sound), 3),
        "last_sound_s": round(float(min(last_sound, duration)), 3),
        "key": key["key"],
        "camelot": key["camelot"],
        "key_confidence": key["key_confidence"],
        "loudness_lufs": round(loud["integrated_lufs"], 2),
        "sample_peak_dbfs": round(loud["sample_peak_dbfs"], 2),
        "analysis_backend": "numpy-onset-autocorrelation+ebur128(loudnorm)",
    }
    _ANALYSIS_CACHE[cache_key] = result
    return dict(result)


def analyze_tracks(paths: Sequence[str | os.PathLike]) -> list[dict]:
    return [analyze_track(p) for p in paths]


# ----------------------------------------------------------------------------- planning

def _tempo_fit(master: float, bpm: float) -> tuple[float, float]:
    """(playback speed factor to reach master, |deviation|). Analysis already folds BPM to 80-180."""
    speed = master / bpm
    return speed, abs(speed - 1.0)


def _pair_cost(a: dict, b: dict) -> float:
    cam = camelot_distance(a["camelot"], b["camelot"]) if a.get("camelot") and b.get("camelot") else 3
    _, dev = _tempo_fit(a["bpm"], b["bpm"])
    return 2.0 * cam + 50.0 * dev + (50.0 if dev > TEMPO_TOLERANCE else 0.0)


def harmonic_order(analyses: Sequence[dict]) -> list[int]:
    """Greedy Camelot/BPM path, trying every opener and keeping the cheapest."""
    n = len(analyses)
    if n <= 1:
        return list(range(n))
    best: tuple | None = None
    for start in range(n):
        path, cost, left = [start], 0.0, set(range(n)) - {start}
        while left:
            nxt = min(left, key=lambda j: (_pair_cost(analyses[path[-1]], analyses[j]), j))
            cost += _pair_cost(analyses[path[-1]], analyses[nxt])
            path.append(nxt)
            left.remove(nxt)
        cand = (round(cost, 6), analyses[start]["bpm"], start, path)
        if best is None or cand[:3] < best[:3]:
            best = cand
    return best[3]


def _phrase_floor(bars: int) -> int:
    return bars // 8 * 8 if bars >= 16 else bars


def plan_mix(analyses: Sequence[dict], *, order: Sequence[int] | None = None, harmonic: bool = True,
             target_length_s: float | None = None, style: str = "smooth", crossfade_bars: int | None = None,
             crossfade_s: float | None = None, eq_swap: bool | None = None, skip_intro_bars: int = 0) -> dict:
    if not analyses:
        raise ValueError("no tracks to mix")
    if len(analyses) > MAX_TRACKS:
        raise ValueError(f"at most {MAX_TRACKS} tracks per mix")
    style = (style or "smooth").lower()
    if style not in STYLES:
        raise ValueError(f"style must be one of {sorted(STYLES)}")
    if order is not None:
        order = [int(i) for i in order]
        if sorted(order) != list(range(len(analyses))):
            raise ValueError("order must list every track index exactly once")
        ordering = "given"
    elif harmonic:
        order = harmonic_order(analyses)
        ordering = "harmonic"
    else:
        order = list(range(len(analyses)))
        ordering = "input"
    eq = STYLES[style]["eq_swap"] if eq_swap is None else bool(eq_swap)
    tracks = [dict(analyses[i]) for i in order]
    master = float(tracks[0]["bpm"])
    bar_master = 4 * 60.0 / master
    if crossfade_bars is None and crossfade_s is not None:
        crossfade_bars = max(1, int(round(float(crossfade_s) / bar_master)))
    want_x = int(crossfade_bars) if crossfade_bars else STYLES[style]["bars"]
    if want_x < 1 or want_x > 64:
        raise ValueError("crossfade must be 1-64 bars")

    for t in tracks:
        speed, dev = _tempo_fit(master, t["bpm"])
        matched = dev <= TEMPO_TOLERANCE + 1e-9
        t["speed"] = speed if matched else 1.0
        t["tempo_matched"] = matched
        bar_src = 4 * t["beat_period_s"]
        t["bar_src_s"] = bar_src
        t["bar_eff_s"] = bar_src / t["speed"]
        downs = [d for d in t["downbeats_s"] if d >= t["first_downbeat_s"] - 1e-6]
        in_src = downs[min(len(downs) - 1, max(0, int(skip_intro_bars)))] if downs else t["first_downbeat_s"]
        t["in_src_s"] = float(in_src)
        t["avail_bars"] = int((t["last_sound_s"] - in_src) / bar_src + 1e-6)
        if t["avail_bars"] < 2:
            raise ValueError(f"{t['title']} has too little audio after its first downbeat")

    # crossfade bars per transition: power of two, at most half of either side
    xs = []
    for a, b in zip(tracks, tracks[1:]):
        cap = min(a["avail_bars"], b["avail_bars"]) // 2
        x = min(want_x, cap)
        if not (a["tempo_matched"] and b["tempo_matched"]):
            x = min(x, 2)
        x = 2 ** int(math.log2(x)) if x >= 1 else 1
        xs.append(max(1, x))
    min_bars = []
    for i in range(len(tracks)):
        xin = xs[i - 1] if i > 0 else 0
        xout = xs[i] if i < len(xs) else 0
        min_bars.append(max(xin + xout, 1))

    def total(lengths):
        dur = sum(L * t["bar_eff_s"] for L, t in zip(lengths, tracks))
        return dur - sum(x * tracks[i]["bar_eff_s"] for i, x in enumerate(xs))

    lengths = [max(m, _phrase_floor(t["avail_bars"])) for m, t in zip(min_bars, tracks)]
    lengths = [min(L, t["avail_bars"]) for L, t in zip(lengths, tracks)]
    note = None
    if target_length_s:
        target = float(target_length_s)
        if target <= 0:
            raise ValueError("target_length_s must be positive")
        if total(min_bars) > target + bar_master:
            raise ValueError(f"target length {target:.0f}s is too short for {len(tracks)} tracks with these crossfades "
                             f"(minimum about {total(min_bars):.0f}s)")
        if total(lengths) > target:
            share = (target + sum(x * tracks[i]["bar_eff_s"] for i, x in enumerate(xs))) / len(tracks)
            lengths = [min(t["avail_bars"], max(m, _phrase_floor(int(share / t["bar_eff_s"]))))
                       for m, t in zip(min_bars, tracks)]
            for step in (8, 1):  # grow in phrases first, then bars
                changed = True
                while changed and total(lengths) < target - step * bar_master / 2:
                    changed = False
                    for i in sorted(range(len(tracks)), key=lambda j: lengths[j]):
                        if lengths[i] + step <= tracks[i]["avail_bars"] and \
                                total(lengths) + step * tracks[i]["bar_eff_s"] <= target + bar_master / 2:
                            lengths[i] += step
                            changed = True
                            break
            while total(lengths) > target + bar_master / 2:
                i = max(range(len(tracks)), key=lambda j: lengths[j] - min_bars[j])
                if lengths[i] <= min_bars[i]:
                    break
                lengths[i] -= 1
        elif total(lengths) < target - bar_master:
            note = f"only {total(lengths):.0f}s of music available; target {target:.0f}s not reachable"

    start = 0.0
    out_tracks, transitions = [], []
    for i, t in enumerate(tracks):
        L = lengths[i]
        seg = L * t["bar_eff_s"]
        gain = max(-20.0, min(12.0, TARGET_LUFS - t["loudness_lufs"]))
        rec = {
            "index": i + 1, "title": t["title"], "path": t["path"],
            "bpm_original": t["bpm"], "bpm_played": round(t["bpm"] * t["speed"], 3),
            "tempo_ratio": round(t["speed"], 6), "tempo_matched": t["tempo_matched"],
            "key": t["key"], "camelot": t["camelot"],
            "in_source_s": round(t["in_src_s"], 4), "out_source_s": round(t["in_src_s"] + L * t["bar_src_s"], 4),
            "bars": L, "start_s": round(start, 4), "end_s": round(start + seg, 4),
            "duration_s": round(seg, 4), "gain_db": round(gain, 2),
            "_speed": t["speed"], "_bar_src": t["bar_src_s"], "_bar_eff": t["bar_eff_s"],
        }
        out_tracks.append(rec)
        if i < len(xs):
            x = xs[i]
            ov = x * t["bar_eff_s"]
            tr_start = start + seg - ov
            transitions.append({
                "from": i + 1, "to": i + 2, "bars": x, "start_s": round(tr_start, 4),
                "end_s": round(start + seg, 4), "duration_s": round(ov, 4),
                "out_source_s": round(t["in_src_s"] + (L - x) * t["bar_src_s"], 4),
                "eq_swap": eq and tracks[i]["tempo_matched"] and tracks[i + 1]["tempo_matched"],
                "beatmatched": tracks[i]["tempo_matched"] and tracks[i + 1]["tempo_matched"],
                "camelot_step": (camelot_distance(t["camelot"], tracks[i + 1]["camelot"])
                                 if t.get("camelot") and tracks[i + 1].get("camelot") else None),
            })
            start = tr_start
    expected = out_tracks[-1]["end_s"]
    return {
        "style": style, "ordering": ordering, "order": list(order), "master_bpm": round(master, 3),
        "bar_s": bar_master, "eq_swap": eq, "crossfade_bars": want_x,
        "target_length_s": float(target_length_s) if target_length_s else None,
        "expected_duration_s": round(expected, 3), "tracks": out_tracks, "transitions": transitions,
        "note": note,
    }


# ----------------------------------------------------------------------------- rendering

def _hms(t: float) -> str:
    t = max(0.0, t)
    return f"{int(t // 3600):d}:{int(t // 60 % 60):02d}:{t % 60:06.3f}"


def _stretch_filter(speed: float, method: str) -> str:
    if abs(speed - 1.0) < 1e-6:
        return "anull"
    if method == "rubberband":
        return f"rubberband=tempo={speed:.6f}:transients=crisp:detector=percussive:pitchq=quality"
    return f"atempo={speed:.6f}"


def _prepare_segment(rec: dict, dest: Path, method: str) -> int:
    n = int(round(rec["duration_s"] * MIX_SR))
    end_src = rec["out_source_s"] + 1.0
    chain = (f"aresample={MIX_SR},aformat=sample_fmts=fltp:channel_layouts=stereo,"
             f"atrim=start={rec['in_source_s']:.6f}:end={end_src:.6f},asetpts=PTS-STARTPTS,"
             f"{_stretch_filter(rec['_speed'], method)},atrim=end_sample={n},apad=whole_len={n},"
             f"volume={rec['gain_db']:.2f}dB")
    _run(["ffmpeg", "-y", "-v", "error", "-nostdin", "-i", rec["path"], "-af", chain,
          "-ar", str(MIX_SR), "-c:a", "pcm_f32le", os.fspath(dest)])
    return n


def _segment_graph(i: int, rec: dict, xin: float, xout: float, eq_in: bool, eq_out: bool, beat: float) -> str:
    d = rec["duration_s"]
    lab = f"[{i}:a]"
    chain = []
    if xin > 0:
        chain.append(f"afade=t=in:st=0:d={xin:.6f}:curve=qsin")
    if xout > 0:
        chain.append(f"afade=t=out:st={d - xout:.6f}:d={xout:.6f}:curve=qsin")
    body = ",".join(chain) or "anull"
    if not (eq_in or eq_out):
        return f"{lab}{body},adelay=delays={int(round(rec['start_s'] * 1000))}:all=1[m{i}]"
    ramp = max(0.05, beat)
    terms = []
    if eq_in:  # incoming: bass cut until the transition midpoint, then swapped in
        terms.append(f"clip((t-{xin / 2:.6f})/{ramp:.6f},0,1)")
    if eq_out:  # outgoing: bass leaves at the midpoint of its fade-out
        terms.append(f"(1-clip((t-{d - xout / 2:.6f})/{ramp:.6f},0,1))")
    gain = "*".join(terms)
    return (f"{lab}{body},acrossover=split=180:order=4th[lo{i}][hi{i}];"
            f"[lo{i}]volume='{gain}':eval=frame[lg{i}];"
            f"[lg{i}][hi{i}]amix=inputs=2:normalize=0,"
            f"adelay=delays={int(round(rec['start_s'] * 1000))}:all=1[m{i}]")


def _r128(path: Path) -> tuple[float, float]:
    """(integrated LUFS, true peak dBTP) via the ebur128 filter (4x oversampled true peak)."""
    done = _run(["ffmpeg", "-hide_banner", "-nostats", "-nostdin", "-i", os.fspath(path),
                 "-af", "ebur128=peak=true", "-f", "null", "-"])
    text = done.stderr.decode("utf-8", errors="replace")
    summary = text[text.rfind("Summary:"):]
    i = re.search(r"I:\s*(-?[\d.]+|-inf)\s*LUFS", summary)
    tp = re.search(r"True peak:\s*Peak:\s*(-?[\d.]+|-inf)\s*dBFS", summary)
    return (float(i.group(1)) if i else float("-inf")), (float(tp.group(1)) if tp else float("inf"))


def _loudness_report(path: Path) -> dict:
    lufs, tp = _r128(path)
    return {"integrated_lufs": lufs, "true_peak_dbtp": tp, "meter": "ffmpeg ebur128 (true peak 4x)"}


def _master(premix: Path, wav_out: Path, mp3_out: Path, tmp: Path) -> tuple[dict, dict]:
    """Gain to -14 LUFS through an oversampled limiter, iterating until loudness and true peak
    both land; then 24-bit WAV and 320k MP3, each re-measured from the written file."""
    lufs, _ = _r128(premix)
    if not math.isfinite(lufs):
        raise DJMixError("mix is silent")
    gain = TARGET_LUFS - lufs
    ceiling = TARGET_TP - 0.3  # dBFS sample ceiling for the limiter
    stage = tmp / "stage.wav"
    for _ in range(6):
        limit = 10 ** (ceiling / 20)
        _run(["ffmpeg", "-y", "-v", "error", "-nostdin", "-i", os.fspath(premix), "-af",
              f"volume={gain:.3f}dB,aresample={MIX_SR * 4},"
              f"alimiter=limit={limit:.5f}:attack=1:release=80:level=disabled:latency=1,aresample={MIX_SR}",
              "-ar", str(MIX_SR), "-ac", "2", "-c:a", "pcm_f32le", os.fspath(stage)])
        got, tp = _r128(stage)
        lufs_ok = abs(got - TARGET_LUFS) <= 0.3
        tp_ok = tp <= TARGET_TP + 0.1
        if lufs_ok and tp_ok:
            break
        if not tp_ok:
            ceiling -= tp - TARGET_TP + 0.2
        if not lufs_ok:
            gain += TARGET_LUFS - got
    _run(["ffmpeg", "-y", "-v", "error", "-nostdin", "-i", os.fspath(stage), "-c:a", "pcm_s24le",
          os.fspath(wav_out)])
    trim = 0.0
    for _ in range(3):
        af = ["-af", f"volume={trim:.2f}dB"] if trim else []
        _run(["ffmpeg", "-y", "-v", "error", "-nostdin", "-i", os.fspath(wav_out), *af, "-c:a", "libmp3lame",
              "-b:a", "320k", "-ar", str(MIX_SR), os.fspath(mp3_out)])
        _, tp = _r128(mp3_out)
        if tp <= TP_CEILING - 0.2:
            break
        trim -= max(0.3, tp - TP_CEILING + 0.3)
    return _loudness_report(wav_out), _loudness_report(mp3_out)


def _band(x: np.ndarray, sr: int, lo: float, hi: float) -> np.ndarray:
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(len(x), 1.0 / sr)
    spec[(f < lo) | (f > hi)] = 0
    return np.fft.irfft(spec, len(x))


def _locate(mix: np.ndarray, ref: np.ndarray, expect: int, search: int, sr: int) -> tuple[float, float]:
    """Lag (s) of ref inside mix around sample ``expect`` plus normalised correlation."""
    a = expect - search
    seg = mix[a: a + len(ref) + 2 * search]
    if a < 0 or len(seg) < len(ref) + 2 * search or len(ref) == 0:
        return float("nan"), 0.0
    # above the 180 Hz EQ crossover so its phase rotation cannot bias the lag
    seg = _band(seg.astype(np.float64), sr, 1000, 10000)
    r = _band(ref.astype(np.float64), sr, 1000, 10000)
    n = 1 << int(math.ceil(math.log2(len(seg) + len(r))))
    c = np.fft.irfft(np.fft.rfft(seg, n) * np.conj(np.fft.rfft(r, n)), n)[: 2 * search + 1]
    csum = np.concatenate([[0.0], np.cumsum(seg ** 2)])
    energy = np.sqrt((csum[len(r):len(r) + 2 * search + 1] - csum[: 2 * search + 1]) * np.sum(r ** 2)) + 1e-12
    norm = c / energy
    j = int(np.argmax(norm))
    return (j - search) / sr, float(norm[j])


def _check(checks: list, name: str, ok: bool, detail: str) -> None:
    checks.append({"name": name, "ok": bool(ok), "detail": detail})


def render_mix(plan: dict, out_dir: str | os.PathLike, name: str | None = None) -> dict:
    """Render the plan to WAV + MP3 320k + tracklist JSON + CUE; raise DJMixError unless verified."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "-", name or "").strip("-.")[:60] or \
        "dj-mix-" + datetime.now().strftime("%Y%m%d-%H%M%S")
    wav_final, mp3_final = out_dir / f"{stem}.wav", out_dir / f"{stem}.mp3"
    json_final, cue_final = out_dir / f"{stem}.tracklist.json", out_dir / f"{stem}.cue"
    method = "rubberband" if _has_filter("rubberband") else "atempo"
    tracks, transitions = plan["tracks"], plan["transitions"]
    beat = plan["bar_s"] / 4
    checks: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="tmi_dj_") as tmpd:
        tmp = Path(tmpd)
        segs = []
        for i, rec in enumerate(tracks):
            seg = tmp / f"seg{i:02d}.wav"
            _prepare_segment(rec, seg, method)
            segs.append(seg)
        parts, labels = [], []
        for i, rec in enumerate(tracks):
            tin = transitions[i - 1] if i > 0 else None
            tout = transitions[i] if i < len(transitions) else None
            parts.append(_segment_graph(i, rec, tin["duration_s"] if tin else 0.0,
                                        tout["duration_s"] if tout else 0.0,
                                        bool(tin and tin["eq_swap"]), bool(tout and tout["eq_swap"]), beat))
            labels.append(f"[m{i}]")
        total_n = int(round(plan["expected_duration_s"] * MIX_SR))
        parts.append("".join(labels) + f"amix=inputs={len(labels)}:duration=longest:dropout_transition=0:normalize=0,"
                     f"atrim=end_sample={total_n}[out]")
        inputs = []
        for seg in segs:
            inputs += ["-i", os.fspath(seg)]
        premix = tmp / "premix.wav"
        graph = ";".join(parts)
        if len(graph) < 20000:
            graph_args = ["-filter_complex", graph]
        else:  # long graphs go through a script file (ffmpeg >= 7 syntax)
            script = tmp / "graph.txt"
            script.write_text(graph, encoding="utf-8")
            graph_args = ["-/filter_complex", os.fspath(script)]
        _run(["ffmpeg", "-y", "-v", "error", "-nostdin", *inputs, *graph_args,
              "-map", "[out]", "-ar", str(MIX_SR), "-c:a", "pcm_f32le", os.fspath(premix)])
        wav_tmp, mp3_tmp = tmp / "mix.wav", tmp / "mix.mp3"
        wav_loud, mp3_loud = _master(premix, wav_tmp, mp3_tmp, tmp)

        # ---- validation (never claim success without these)
        for label, f in (("wav", wav_tmp), ("mp3", mp3_tmp)):
            try:
                _decode_check(f)
                _check(checks, f"decode_{label}", True, "decodes cleanly")
            except RenderError as exc:
                _check(checks, f"decode_{label}", False, str(exc))
        wav_dur = _probe_duration(wav_tmp)
        mp3_dur = _probe_duration(mp3_tmp)
        exp = plan["expected_duration_s"]
        _check(checks, "duration_wav", abs(wav_dur - exp) <= 0.1, f"{wav_dur:.3f}s vs planned {exp:.3f}s")
        _check(checks, "duration_mp3", abs(mp3_dur - wav_dur) <= 0.15, f"{mp3_dur:.3f}s vs wav {wav_dur:.3f}s")
        if plan.get("target_length_s") and not plan.get("note"):
            tgt = plan["target_length_s"]
            _check(checks, "target_length", abs(wav_dur - tgt) <= plan["bar_s"] + 0.1,
                   f"{wav_dur:.1f}s vs target {tgt:.1f}s (±1 bar)")
        for label, m in (("wav", wav_loud), ("mp3", mp3_loud)):
            _check(checks, f"loudness_{label}", abs(m["integrated_lufs"] - TARGET_LUFS) <= LUFS_TOLERANCE,
                   f"{m['integrated_lufs']:.2f} LUFS (target {TARGET_LUFS}±{LUFS_TOLERANCE})")
            _check(checks, f"true_peak_{label}", m["true_peak_dbtp"] <= TP_CEILING,
                   f"{m['true_peak_dbtp']:.2f} dBTP (ceiling {TP_CEILING})")
        mix_mono = _decode_mono(wav_tmp, ANALYSIS_SR)
        located = []
        for k, tr in enumerate(transitions):
            ov = tr["duration_s"]
            w0 = 0.55 * ov
            w1 = min(0.95 * ov, w0 + 4.0)
            seg_mono = _decode_mono(segs[k + 1], ANALYSIS_SR)
            ref = seg_mono[int(w0 * ANALYSIS_SR): int(w1 * ANALYSIS_SR)]
            expect = int(round((tr["start_s"] + w0) * ANALYSIS_SR))
            lag, corr = _locate(mix_mono, ref, expect, int(0.1 * ANALYSIS_SR), ANALYSIS_SR)
            ok = math.isfinite(lag) and abs(lag) <= 0.005 and corr >= 0.15
            located.append({"transition": k + 1, "expected_start_s": tr["start_s"],
                            "measured_offset_ms": round(lag * 1000, 2) if math.isfinite(lag) else None,
                            "correlation": round(corr, 3)})
            _check(checks, f"transition_{k + 1}_position", ok,
                   f"incoming track found {lag * 1000:+.1f} ms from planned {tr['start_s']:.3f}s (corr {corr:.2f})"
                   if math.isfinite(lag) else "could not measure")
            src_tr = next(t for t in tracks if t["index"] == tr["from"])
            grid_bars = (tr["out_source_s"] - src_tr["in_source_s"]) / src_tr["_bar_src"]
            _check(checks, f"transition_{k + 1}_on_downbeat", abs(grid_bars - round(grid_bars)) < 1e-3,
                   f"starts {round(grid_bars)} bars after the outgoing track's first downbeat")
        if all(t["tempo_matched"] for t in tracks) and len(mix_mono) > ANALYSIS_SR * 8:
            env = _onset_envelope(mix_mono)
            fe = ANALYSIS_SR / HOP
            b0, _ = _coarse_tempo(env, fe)
            per, _, _ = _beat_grid(mix_mono, ANALYSIS_SR, env, fe, b0)
            mix_bpm = 60.0 / per
            while mix_bpm < 80:
                mix_bpm *= 2
            while mix_bpm > 180:
                mix_bpm /= 2
            _check(checks, "tempo_matched", abs(mix_bpm - plan["master_bpm"]) <= 1.0,
                   f"mix tempo {mix_bpm:.2f} BPM vs master {plan['master_bpm']:.2f}")
        ok = all(c["ok"] for c in checks)
        public_tracks = [{k: v for k, v in t.items() if not k.startswith("_")} | {"start_hms": _hms(t["start_s"])}
                         for t in tracks]
        report = {
            "ok": ok,
            "files": {"wav": os.fspath(wav_final), "mp3": os.fspath(mp3_final),
                      "tracklist": os.fspath(json_final), "cue": os.fspath(cue_final)} if ok else {},
            "duration_s": round(wav_dur, 3),
            "duration_hms": _hms(wav_dur),
            "master_bpm": plan["master_bpm"], "style": plan["style"], "ordering": plan["ordering"],
            "stretch_method": method, "eq_swap": plan["eq_swap"],
            "loudness": {"wav": wav_loud, "mp3": mp3_loud},
            "tracks": public_tracks, "transitions": transitions, "transition_measurements": located,
            "validation": checks, "note": plan.get("note"),
            "created_utc": datetime.now(timezone.utc).isoformat(),
        }
        if not ok:
            failed = [c for c in checks if not c["ok"]]
            raise DJMixError("mix failed validation: " + "; ".join(f"{c['name']}: {c['detail']}" for c in failed),
                             report)
        shutil.move(os.fspath(wav_tmp), wav_final)
        shutil.move(os.fspath(mp3_tmp), mp3_final)
    json_final.write_text(json.dumps(report, indent=2), encoding="utf-8")
    cue = [f'TITLE "{stem}"', f'FILE "{wav_final.name}" WAVE']
    for t in public_tracks:
        frames = int(round(t["start_s"] * 75))
        cue += [f"  TRACK {t['index']:02d} AUDIO", f'    TITLE "{t["title"].replace(chr(34), "")}"',
                f"    INDEX 01 {frames // 4500:02d}:{frames // 75 % 60:02d}:{frames % 75:02d}"]
    cue_final.write_text("\n".join(cue) + "\n", encoding="utf-8")
    return report


# ----------------------------------------------------------------------------- tool handlers

def _paths_from(ctx, args: dict) -> list[Path]:
    raw = args.get("paths") or args.get("tracks") or []
    if isinstance(raw, str):
        raw = [raw]
    if not raw:
        raise ValueError("give at least one audio file in 'paths'")
    if len(raw) > MAX_TRACKS:
        raise ValueError(f"at most {MAX_TRACKS} tracks per mix")
    roots = _ctx_roots(ctx)
    return [validate_track_path(p, roots) for p in raw]


def _plan_from(ctx, args: dict) -> dict:
    paths = _paths_from(ctx, args)
    analyses = analyze_tracks(paths)
    return plan_mix(analyses, order=args.get("order"), harmonic=args.get("harmonic", True),
                    target_length_s=args.get("target_length_s"), style=args.get("style", "smooth"),
                    crossfade_bars=args.get("crossfade_bars"), crossfade_s=args.get("crossfade_seconds"),
                    eq_swap=args.get("eq_swap"), skip_intro_bars=int(args.get("skip_intro_bars", 0) or 0))


def _public_plan(plan: dict) -> dict:
    out = dict(plan)
    out["tracks"] = [{k: v for k, v in t.items() if not k.startswith("_")} for t in plan["tracks"]]
    return out


def _handle_analyze(ctx, args: dict) -> dict:
    res = analyze_tracks(_paths_from(ctx, args))
    for r in res:
        r["downbeats_s"] = r["downbeats_s"][:16]
    return {"ok": True, "tracks": res}


def _handle_plan(ctx, args: dict) -> dict:
    return {"ok": True, "plan": _public_plan(_plan_from(ctx, args))}


def _handle_render(ctx, args: dict) -> dict:
    plan = _plan_from(ctx, args)
    out_dir = _ctx_data_dir(ctx) / "media" / "dj_mixes" / datetime.now().strftime("%Y-%m-%d")
    try:
        return render_mix(plan, out_dir, args.get("output_name"))
    except DJMixError as exc:
        return {"ok": False, "error": str(exc), "validation": exc.report.get("validation", []),
                "note": "No mix file was saved because it did not pass verification."}


_TRACK_ARGS = {
    "paths": {"type": "array", "items": {"type": "string"},
              "description": "Audio files (mp3/wav/flac/m4a/ogg/...) inside the data folder or a folder the user approved."},
}
_MIX_ARGS = {
    **_TRACK_ARGS,
    "order": {"type": "array", "items": {"type": "integer"},
              "description": "Optional play order as 0-based indexes into paths. Omit for automatic harmonic (Camelot) + BPM ordering."},
    "harmonic": {"type": "boolean", "default": True, "description": "Auto-order by key/BPM when order is omitted; false keeps input order."},
    "target_length_s": {"type": "number", "description": "Desired mix length in seconds (tracks are trimmed on phrase boundaries)."},
    "style": {"type": "string", "enum": sorted(STYLES), "default": "smooth",
              "description": "smooth = 16-bar blends; club = 16-bar blends with bass swap EQ; radio = quick 4-bar blends."},
    "crossfade_bars": {"type": "integer", "minimum": 1, "maximum": 64, "description": "Transition length in bars (rounded to 1/2/4/8/16/32)."},
    "crossfade_seconds": {"type": "number", "description": "Alternative to crossfade_bars; converted to bars at the master tempo."},
    "eq_swap": {"type": "boolean", "description": "Low-cut the incoming track and swap the bass at the transition midpoint."},
    "skip_intro_bars": {"type": "integer", "minimum": 0, "default": 0, "description": "Bars to skip after each track's first downbeat."},
}

TOOLS = [
    {
        "name": "dj_analyze_tracks",
        "description": "Analyse songs locally (free): BPM, beat grid, downbeats, musical key + Camelot code, loudness (LUFS).",
        "parameters": {"type": "object", "properties": _TRACK_ARGS, "required": ["paths"]},
        "handler": _handle_analyze,
    },
    {
        "name": "dj_plan_mix",
        "description": "Plan a DJ mix without rendering: track order (harmonic/BPM), tempo ratios, phrase-aligned transition times, expected length.",
        "parameters": {"type": "object", "properties": _MIX_ARGS, "required": ["paths"]},
        "handler": _handle_plan,
    },
    {
        "name": "dj_render_mix",
        "description": ("Mix the user's songs into one finished DJ mix (free, local): beatmatched, phrase-aligned "
                        "equal-power crossfades, -14 LUFS master. Saves MP3 320k + WAV + tracklist JSON + CUE under "
                        "data/media/dj_mixes/<date>/ and only reports success if decode, length, loudness, peak, tempo "
                        "and transition-position checks pass. Use this when asked to 'mix the songs'."),
        "parameters": {"type": "object", "properties": {
            **_MIX_ARGS,
            "output_name": {"type": "string", "description": "Optional file name stem for the mix."},
        }, "required": ["paths"]},
        "handler": _handle_render,
    },
]

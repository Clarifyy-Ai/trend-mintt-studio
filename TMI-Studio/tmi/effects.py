"""Cinematic effects: FFmpeg filter-graph builders plus a render helper.

All builders are pure functions returning filter strings. ``apply_effects``
composes them into one ``-filter_complex`` graph, runs ffmpeg with an argument
list (never a shell) and validates the output with ffprobe.

Spec schema (all keys optional, unknown keys rejected)::

    {
      "resolution": [w, h],            # ints 16..7680; default: first clip's size
      "fps": 1..120,                   # default 30
      "crf": 0..51,                    # default 20
      "transitions": {"type": T, "duration": 0.05..5}   # or a list, one per junction
                                       # T in TRANSITIONS
      "speed_ramp": [{"start": s, "end": e, "speed": 0.25..4}, ...]  # seconds, non-overlapping
      "ken_burns": {"zoom": 1.0..2.0, "direction": "in"|"out"},
      "grade": {"preset": P, "intensity": 0..1},  # P in GRADE_PRESETS
      "lut": {"path": "x.cube", "intensity": 0..1},  # inside assets/luts or project
      "vignette": {"strength": 0..1},
      "grain": {"strength": 0..1},
      "letterbox": true | {"ratio": 1.0..3.0},   # true = 2.39
      "text": [ {"text": str, "style": S, "start": s>=0, "duration": >0,
                 "subtitle": str, "size": 8..300, "color": "white"|"#RRGGBB",
                 "position": "center"|"top"|"bottom", "fade": 0..5} ]
                                       # S in TEXT_STYLES
    }
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
import tempfile
import unicodedata
from pathlib import Path
from typing import Any, Iterable, Sequence

from tmi.paths import project_root

# Frozen builds keep assets beside the executable, not next to this module.
PROJECT_ROOT = project_root()
LUT_DIR = PROJECT_ROOT / "assets" / "luts"
FONT_DIR = PROJECT_ROOT / "assets" / "fonts"
TELUGU_FONT = FONT_DIR / "NotoSansTelugu-Regular.ttf"
TELUGU_FONT_BOLD = FONT_DIR / "NotoSansTelugu-Bold.ttf"
LATIN_FONT = FONT_DIR / "DejaVuSans.ttf"
LATIN_FONT_BOLD = FONT_DIR / "DejaVuSans-Bold.ttf"

TRANSITIONS = ("fade", "dissolve", "wipeleft", "wiperight", "slideup", "circleopen",
               "fadeblack", "smoothleft", "zoomin")
TEXT_STYLES = ("fade", "slide", "typewriter", "lower_third", "title")


class EffectsError(ValueError):
    """Invalid effect spec or failed render."""


# --------------------------------------------------------------------------- escaping

def escape_option_value(value: str) -> str:
    """Escape a value for the filter *option* level (key=value:key=value)."""
    return re.sub(r"([\\':])", r"\\\1", str(value))


def escape_graph_value(value: str) -> str:
    """Escape a value for both option and filtergraph level (two-level escaping)."""
    return re.sub(r"([\\',;\[\]])", r"\\\1", escape_option_value(value))


def escape_drawtext_text(text: str) -> str:
    """Escape literal text for drawtext ``text=`` (also neutralises % expansion)."""
    return escape_graph_value(str(text).replace("%", "%%").replace("\\", "\\\\"))


def filter_path(path: str | Path) -> str:
    """Quote a filesystem path for use as a filter option (Windows drive colons safe)."""
    p = str(Path(path).resolve()).replace("\\", "/")
    if "'" in p:
        raise EffectsError(f"path may not contain a single quote: {p}")
    return "'" + p.replace(":", "\\:") + "'"


def _num(x: float) -> str:
    s = f"{float(x):.4f}".rstrip("0").rstrip(".")
    return s if s not in ("-0", "") else "0"


# --------------------------------------------------------------------------- grading

GRADE_PRESETS: dict[str, str] = {
    "teal_orange": ("colorbalance=rs=-0.08:gs=0.02:bs=0.12:rm=0.06:gm=0.0:bm=-0.06:"
                    "rh=0.12:gh=0.04:bh=-0.10,eq=contrast=1.12:saturation=1.15"),
    "warm_documentary": ("colorbalance=rs=0.04:bs=-0.04:rm=0.08:gm=0.03:bm=-0.06:rh=0.05:bh=-0.04,"
                         "eq=contrast=1.05:saturation=1.08:gamma=1.03"),
    "cool_mystery": ("colorbalance=rs=-0.06:bs=0.10:rm=-0.05:bm=0.08:rh=-0.03:bh=0.05,"
                     "eq=contrast=1.10:brightness=-0.03:saturation=0.85"),
    "black_white": "hue=s=0,eq=contrast=1.15:gamma=0.98",
    "vintage_film": ("curves=preset=vintage,colorbalance=rs=0.04:bs=-0.03,"
                     "eq=contrast=0.95:saturation=0.80"),
    "high_contrast": "curves=preset=strong_contrast,eq=saturation=1.10",
}


def grade_filter(preset: str) -> str:
    if preset not in GRADE_PRESETS:
        raise EffectsError(f"unknown grade preset {preset!r}; choose from {sorted(GRADE_PRESETS)}")
    return GRADE_PRESETS[preset]


def blend_segment(in_label: str, out_label: str, effect: str, intensity: float, tag: str) -> str:
    """Apply ``effect`` blended over the original at ``intensity`` (0..1)."""
    if not 0.0 <= intensity <= 1.0:
        raise EffectsError("intensity must be within 0..1")
    if intensity >= 0.999:
        return f"[{in_label}]{effect}[{out_label}]"
    if intensity <= 0.001:
        return f"[{in_label}]null[{out_label}]"
    a, b, g = f"{tag}a", f"{tag}b", f"{tag}g"
    return (f"[{in_label}]format=yuv444p,split[{a}][{b}];[{b}]{effect},format=yuv444p[{g}];"
            f"[{a}][{g}]blend=all_mode=normal:all_opacity={_num(intensity)}[{out_label}]")


def validate_lut_path(path: str | Path) -> Path:
    p = Path(path)
    if not p.is_absolute():
        p = LUT_DIR / p
    p = p.resolve()
    if p.suffix.lower() != ".cube":
        raise EffectsError("LUT must be a .cube file")
    try:
        from tmi.paths import data_dir
        user_luts = (data_dir() / "luts").resolve()
    except Exception:
        user_luts = None
    allowed = p.is_relative_to(LUT_DIR.resolve()) or (user_luts is not None and p.is_relative_to(user_luts))
    if not allowed:
        raise EffectsError("LUT must live inside assets/luts or <data>/luts")
    if not p.is_file():
        raise EffectsError(f"LUT not found: {p}")
    return p


def lut_filter(path: str | Path) -> str:
    return f"lut3d=file={filter_path(validate_lut_path(path))}:interp=tetrahedral"


# ---- LUT generation ------------------------------------------------------------

def _clip01(v: float) -> float:
    return 0.0 if v < 0 else 1.0 if v > 1 else v


def _luma(r: float, g: float, b: float) -> float:
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _scurve(v: float, k: float) -> float:
    return _clip01(v + k * (v - 0.5) * (1 - abs(2 * v - 1)) * 2)


def _lut_teal_orange(r, g, b):
    y = _luma(r, g, b)
    t = _clip01((y - 0.15) / 0.7)
    tr, tb = (0.0, 0.45, 0.55), (1.0, 0.6, 0.3)
    tint = tuple(tr[i] * (1 - t) + tb[i] * t for i in range(3))
    out = [c * 0.82 + tint[i] * y * 0.18 + (c - y) * 0.1 for i, c in enumerate((r, g, b))]
    return tuple(_scurve(_clip01(c), 0.12) for c in out)


def _lut_warm(r, g, b):
    return (_clip01(r * 1.06 + 0.02), _clip01(g * 1.01 + 0.01), _clip01(b * 0.90))


def _lut_cool(r, g, b):
    y = _luma(r, g, b)
    return tuple(_scurve(_clip01(y + (c - y) * 0.8 + d), 0.08)
                 for c, d in ((r, -0.03), (g, 0.0), (b, 0.05)))


def _lut_bleach(r, g, b):
    y = _luma(r, g, b)
    return tuple(_scurve(_clip01(y * 0.55 + c * 0.45), 0.2) for c in (r, g, b))


def _lut_vintage(r, g, b):
    y = _luma(r, g, b)
    out = [y + (c - y) * 0.7 for c in (r, g, b)]
    out = [o * 0.88 + 0.06 for o in out]  # lifted blacks, rolled highlights
    return (_clip01(out[0] + 0.03), _clip01(out[1] + 0.01), _clip01(out[2] - 0.03))


LUT_GENERATORS = {
    "teal_orange": _lut_teal_orange,
    "warm_sunset": _lut_warm,
    "cool_night": _lut_cool,
    "bleach_bypass": _lut_bleach,
    "vintage_fade": _lut_vintage,
}


def write_cube(path: str | Path, fn, size: int = 17, title: str = "TMI LUT") -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f'TITLE "{title}"', f"LUT_3D_SIZE {size}", "DOMAIN_MIN 0.0 0.0 0.0",
             "DOMAIN_MAX 1.0 1.0 1.0"]
    n = size - 1
    for bi in range(size):  # red varies fastest
        for gi in range(size):
            for ri in range(size):
                r, g, b = fn(ri / n, gi / n, bi / n)
                lines.append(f"{r:.6f} {g:.6f} {b:.6f}")
    path.write_text("\n".join(lines) + "\n", encoding="ascii")
    return path


def generate_luts(directory: str | Path = LUT_DIR, size: int = 17) -> list[Path]:
    return [write_cube(Path(directory) / f"{name}.cube", fn, size, name)
            for name, fn in LUT_GENERATORS.items()]


def read_cube(path: str | Path) -> tuple[int, list[tuple[float, float, float]]]:
    """Parse a .cube file, raising EffectsError if malformed."""
    size, rows = 0, []
    for line in Path(path).read_text(encoding="ascii").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith(("TITLE", "DOMAIN")):
            continue
        if line.startswith("LUT_3D_SIZE"):
            size = int(line.split()[1])
            continue
        vals = tuple(float(v) for v in line.split())
        if len(vals) != 3 or not all(0.0 <= v <= 1.0 for v in vals):
            raise EffectsError(f"bad LUT row: {line}")
        rows.append(vals)
    if size < 2 or len(rows) != size ** 3:
        raise EffectsError("LUT size mismatch")
    return size, rows


# --------------------------------------------------------------------------- extras

def vignette_filter(strength: float = 0.5) -> str:
    angle = 0.2 + 0.6 * _check_range(strength, 0, 1, "vignette.strength")
    return f"vignette=angle={_num(angle)}"


def grain_filter(strength: float = 0.3) -> str:
    amount = int(round(4 + 26 * _check_range(strength, 0, 1, "grain.strength")))
    return f"noise=c0s={amount}:c0f=t+u:c1s=0:c2s=0"


def letterbox_filter(width: int, height: int, ratio: float = 2.39) -> str:
    bar_h = max(0, int(round((height - width / ratio) / 2)))
    bar_h -= bar_h % 2
    if bar_h <= 0:
        return "null"
    return (f"drawbox=x=0:y=0:w=iw:h={bar_h}:color=black:t=fill,"
            f"drawbox=x=0:y=ih-{bar_h}:w=iw:h={bar_h}:color=black:t=fill")


def ken_burns_filter(width: int, height: int, fps: int, duration: float,
                     zoom: float = 1.2, direction: str = "in") -> str:
    """Smooth (cosine-eased) zoompan over ``duration`` seconds; works on video or stills."""
    frames = max(2, int(round(duration * fps)))
    ease = f"(0.5-0.5*cos(PI*min(on/{frames - 1},1)))"
    dz = _num(zoom - 1)
    z = f"1+{dz}*{ease}" if direction == "in" else f"{_num(zoom)}-{dz}*{ease}"
    return (f"scale={width * 2}:{height * 2}:flags=lanczos,"
            f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:"
            f"s={width}x{height}:fps={fps}")


def speed_segments(ramp: Sequence[dict], duration: float) -> list[tuple[float, float, float]]:
    """Fill gaps at 1x so segments cover [0, duration]."""
    segs, cur = [], 0.0
    for seg in sorted(ramp, key=lambda s: s["start"]):
        s, e, sp = float(seg["start"]), min(float(seg["end"]), duration), float(seg["speed"])
        if s < cur - 1e-6:
            raise EffectsError("speed_ramp segments overlap")
        if s > cur + 1e-6:
            segs.append((cur, s, 1.0))
        if e > s:
            segs.append((s, e, sp))
        cur = max(cur, e)
    if cur < duration - 1e-6:
        segs.append((cur, duration, 1.0))
    return segs


def _atempo_chain(speed: float) -> str:
    parts = []
    while speed > 2.0:
        parts.append("atempo=2.0")
        speed /= 2.0
    while speed < 0.5:
        parts.append("atempo=0.5")
        speed /= 0.5
    parts.append(f"atempo={_num(speed)}")
    return ",".join(parts)


def speed_ramp_graph(in_v: str, out_v: str, segments, in_a: str | None = None,
                     out_a: str | None = None, tag: str = "sp") -> str:
    parts, vl, al = [], [], []
    n = len(segments)
    split_v = "".join(f"[{tag}v{i}]" for i in range(n))
    parts.append(f"[{in_v}]split={n}{split_v}" if n > 1 else f"[{in_v}]null{split_v}")
    if in_a:
        split_a = "".join(f"[{tag}a{i}]" for i in range(n))
        parts.append(f"[{in_a}]asplit={n}{split_a}" if n > 1 else f"[{in_a}]anull{split_a}")
    for i, (s, e, sp) in enumerate(segments):
        parts.append(f"[{tag}v{i}]trim=start={_num(s)}:end={_num(e)},"
                     f"setpts=(PTS-STARTPTS)/{_num(sp)}[{tag}V{i}]")
        vl.append(f"[{tag}V{i}]")
        if in_a:
            parts.append(f"[{tag}a{i}]atrim=start={_num(s)}:end={_num(e)},"
                         f"asetpts=PTS-STARTPTS,{_atempo_chain(sp)}[{tag}A{i}]")
            vl.append(f"[{tag}A{i}]")
    if in_a:
        parts.append("".join(vl) + f"concat=n={n}:v=1:a=1[{out_v}][{out_a}]")
    else:
        parts.append("".join(vl) + f"concat=n={n}:v=1:a=0[{out_v}]")
    return ";".join(parts)


# --------------------------------------------------------------------------- transitions

def xfade_offsets(durations: Sequence[float], transition_durations: Sequence[float]) -> list[float]:
    """Offset of each xfade, measured on the accumulated output timeline."""
    if len(transition_durations) != len(durations) - 1:
        raise EffectsError("need exactly one transition per clip junction")
    offsets, acc = [], durations[0]
    for i, td in enumerate(transition_durations):
        if td <= 0 or td >= min(durations[i], durations[i + 1]):
            raise EffectsError(f"transition {i} duration {td} too long for its clips")
        offsets.append(round(acc - td, 6))
        acc = acc - td + durations[i + 1]
    return offsets


def transitions_total_duration(durations, transition_durations) -> float:
    return sum(durations) - sum(transition_durations)


def transition_graph(durations: Sequence[float], transitions: Sequence[dict],
                     v_labels: Sequence[str], out_v: str, a_labels: Sequence[str] | None = None,
                     out_a: str | None = None) -> str:
    tds = [float(t["duration"]) for t in transitions]
    offs = xfade_offsets(durations, tds)
    parts, prev_v, prev_a = [], v_labels[0], a_labels[0] if a_labels else None
    for i, (t, off) in enumerate(zip(transitions, offs)):
        if t["type"] not in TRANSITIONS:
            raise EffectsError(f"unknown transition {t['type']!r}")
        last = i == len(offs) - 1
        nv = out_v if last else f"xv{i}"
        parts.append(f"[{prev_v}][{v_labels[i + 1]}]xfade=transition={t['type']}:"
                     f"duration={_num(tds[i])}:offset={_num(off)}[{nv}]")
        prev_v = nv
        if a_labels:
            na = out_a if last else f"xa{i}"
            parts.append(f"[{prev_a}][{a_labels[i + 1]}]acrossfade=d={_num(tds[i])}:c1=tri:c2=tri[{na}]")
            prev_a = na
    return ";".join(parts)


# --------------------------------------------------------------------------- text

def has_telugu(text: str) -> bool:
    return any("ఀ" <= ch <= "౿" for ch in text)


def font_for(text: str, bold: bool = False) -> Path:
    if has_telugu(text):
        return TELUGU_FONT_BOLD if bold and TELUGU_FONT_BOLD.exists() else TELUGU_FONT
    return LATIN_FONT_BOLD if bold and LATIN_FONT_BOLD.exists() else LATIN_FONT


def graphemes(text: str) -> list[str]:
    """Rough grapheme clusters (keeps Telugu conjuncts and vowel signs together)."""
    out: list[str] = []
    for ch in text:
        if out and (unicodedata.category(ch).startswith("M") or out[-1].endswith("్")
                    or ch in "‌‍"):
            out[-1] += ch
        else:
            out.append(ch)
    return out


def fade_alpha(start: float, end: float, fade: float) -> str:
    f = max(0.01, min(fade, (end - start) / 2))
    s, e, fs = _num(start), _num(end), _num(f)
    return (f"if(lt(t,{s}),0,if(lt(t,{s}+{fs}),(t-{s})/{fs},"
            f"if(lt(t,{e}-{fs}),1,if(lt(t,{e}),({e}-t)/{fs},0))))")


def drawtext_filter(textfile: str | Path, fontfile: str | Path, *, size: int, color: str,
                    x: str, y: str, start: float, end: float, alpha: str | None = None,
                    box: str | None = None) -> str:
    opts = [f"fontfile={filter_path(fontfile)}", f"textfile={filter_path(textfile)}",
            "expansion=none", f"fontsize={int(size)}", f"fontcolor={color}",
            f"x='{x}'", f"y='{y}'", f"enable='between(t,{_num(start)},{_num(end)})'",
            "shadowx=2:shadowy=2:shadowcolor=black@0.5"]
    if alpha:
        opts.append(f"alpha='{alpha}'")
    if box:
        opts.append(f"box=1:boxcolor={box}:boxborderw=12")
    return "drawtext=" + ":".join(opts)


def _write_text(workdir: Path, text: str, counter: list[int]) -> Path:
    counter[0] += 1
    p = workdir / f"text_{counter[0]:03d}.txt"
    p.write_text(text, encoding="utf-8")
    return p


def text_filters(item: dict, width: int, height: int, workdir: Path,
                 counter: list[int] | None = None) -> list[str]:
    """Return a list of drawtext filters (to be chained with ',') for one text item."""
    counter = counter if counter is not None else [0]
    text, style = item["text"], item.get("style", "fade")
    start = float(item.get("start", 0.0))
    end = start + float(item.get("duration", 3.0))
    size = int(item.get("size", max(12, height // 12)))
    color = item.get("color", "white")
    fade = float(item.get("fade", 0.5))
    pos = item.get("position", "center" if style == "title" else "bottom")
    y = {"center": "(h-text_h)/2", "top": "h*0.08", "bottom": "h*0.82-text_h"}[pos]
    font = font_for(text, bold=style in ("title", "lower_third"))
    alpha = fade_alpha(start, end, fade)
    if style in ("fade", "title"):
        return [drawtext_filter(_write_text(workdir, text, counter), font, size=size, color=color,
                                x="(w-text_w)/2", y=y, start=start, end=end, alpha=alpha)]
    if style == "slide":
        d = _num(max(0.05, fade))
        x = f"(w-text_w)/2-(w)*(1-min((t-{_num(start)})/{d},1))^3"
        return [drawtext_filter(_write_text(workdir, text, counter), font, size=size, color=color,
                                x=x, y=y, start=start, end=end, alpha=alpha)]
    if style == "typewriter":
        clusters = graphemes(text)
        type_time = min(end - start, max(0.4, (end - start) * 0.6))
        step = type_time / len(clusters)
        out = []
        for i in range(1, len(clusters) + 1):
            s = start + (i - 1) * step
            e = start + i * step if i < len(clusters) else end
            out.append(drawtext_filter(_write_text(workdir, "".join(clusters[:i]), counter), font,
                                       size=size, color=color, x="(w-text_w)/2",
                                       y=y, start=s, end=e - 1e-3 if i < len(clusters) else e))
        return out
    if style == "lower_third":
        bar_y = int(height * 0.72)
        bar_h = int(height * 0.2)
        d = _num(max(0.05, fade))
        x = f"w*0.06-(w*0.6)*(1-min((t-{_num(start)})/{d},1))^3"
        res = [f"drawbox=x=0:y={bar_y}:w=iw*0.7:h={bar_h}:color=black@0.55:t=fill:"
               f"enable='between(t,{_num(start)},{_num(end)})'",
               drawtext_filter(_write_text(workdir, text, counter), font, size=size, color=color,
                               x=x, y=str(bar_y + int(bar_h * 0.1)), start=start, end=end, alpha=alpha)]
        sub = item.get("subtitle")
        if sub:
            res.append(drawtext_filter(_write_text(workdir, sub, counter), font_for(sub),
                                       size=max(8, int(size * 0.6)), color="0xDDDDDD", x=x,
                                       y=str(bar_y + int(bar_h * 0.6)), start=start, end=end,
                                       alpha=alpha))
        return res
    raise EffectsError(f"unknown text style {style!r}")


# --------------------------------------------------------------------------- spec validation

def _check_range(v: Any, lo: float, hi: float, name: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
        raise EffectsError(f"{name} must be a number in [{lo}, {hi}], got {v!r}")
    return float(v)


def _check_keys(d: Any, allowed: Iterable[str], name: str, required: Iterable[str] = ()) -> None:
    if not isinstance(d, dict):
        raise EffectsError(f"{name} must be an object")
    unknown = set(d) - set(allowed)
    if unknown:
        raise EffectsError(f"unknown keys in {name}: {sorted(unknown)}")
    missing = set(required) - set(d)
    if missing:
        raise EffectsError(f"missing keys in {name}: {sorted(missing)}")


SPEC_KEYS = ("resolution", "fps", "crf", "transitions", "speed_ramp", "ken_burns", "grade",
             "lut", "vignette", "grain", "letterbox", "text")


def validate_spec(spec: dict, n_clips: int = 1) -> dict:
    _check_keys(spec, SPEC_KEYS, "spec")
    s = dict(spec)
    if "resolution" in s:
        r = s["resolution"]
        if not (isinstance(r, (list, tuple)) and len(r) == 2
                and all(isinstance(v, int) and 16 <= v <= 7680 for v in r)):
            raise EffectsError("resolution must be [w, h] ints in 16..7680")
        if r[0] % 2 or r[1] % 2:
            raise EffectsError("resolution must be even")
    if "fps" in s:
        _check_range(s["fps"], 1, 120, "fps")
    if "crf" in s:
        _check_range(s["crf"], 0, 51, "crf")
    if "transitions" in s:
        t = s["transitions"]
        ts = t if isinstance(t, list) else [t] * max(0, n_clips - 1)
        if len(ts) != n_clips - 1:
            raise EffectsError("transitions needs one entry per clip junction")
        for i, tr in enumerate(ts):
            _check_keys(tr, ("type", "duration"), f"transitions[{i}]", ("type", "duration"))
            if tr["type"] not in TRANSITIONS:
                raise EffectsError(f"unknown transition {tr['type']!r}")
            _check_range(tr["duration"], 0.05, 5, "transition duration")
        s["transitions"] = ts
    elif n_clips > 1:
        s["transitions"] = [{"type": "fade", "duration": 0.5}] * (n_clips - 1)
    if "speed_ramp" in s:
        if not isinstance(s["speed_ramp"], list) or not s["speed_ramp"]:
            raise EffectsError("speed_ramp must be a non-empty list")
        for i, seg in enumerate(s["speed_ramp"]):
            _check_keys(seg, ("start", "end", "speed"), f"speed_ramp[{i}]", ("start", "end", "speed"))
            _check_range(seg["start"], 0, 86400, "speed_ramp.start")
            _check_range(seg["end"], 0, 86400, "speed_ramp.end")
            _check_range(seg["speed"], 0.25, 4, "speed_ramp.speed")
            if seg["end"] <= seg["start"]:
                raise EffectsError("speed_ramp end must be after start")
    if "ken_burns" in s:
        _check_keys(s["ken_burns"], ("zoom", "direction"), "ken_burns")
        _check_range(s["ken_burns"].get("zoom", 1.2), 1.0, 2.0, "ken_burns.zoom")
        if s["ken_burns"].get("direction", "in") not in ("in", "out"):
            raise EffectsError("ken_burns.direction must be in|out")
    if "grade" in s:
        _check_keys(s["grade"], ("preset", "intensity"), "grade", ("preset",))
        grade_filter(s["grade"]["preset"])
        _check_range(s["grade"].get("intensity", 1.0), 0, 1, "grade.intensity")
    if "lut" in s:
        _check_keys(s["lut"], ("path", "intensity"), "lut", ("path",))
        validate_lut_path(s["lut"]["path"])
        _check_range(s["lut"].get("intensity", 1.0), 0, 1, "lut.intensity")
    for k in ("vignette", "grain"):
        if k in s:
            _check_keys(s[k], ("strength",), k)
            _check_range(s[k].get("strength", 0.5), 0, 1, f"{k}.strength")
    if "letterbox" in s:
        lb = s["letterbox"]
        if lb is True:
            pass
        elif lb is False:
            del s["letterbox"]
        else:
            _check_keys(lb, ("ratio",), "letterbox")
            _check_range(lb.get("ratio", 2.39), 1.0, 3.0, "letterbox.ratio")
    if "text" in s:
        if not isinstance(s["text"], list):
            raise EffectsError("text must be a list")
        for i, it in enumerate(s["text"]):
            _check_keys(it, ("text", "style", "start", "duration", "subtitle", "size", "color",
                             "position", "fade"), f"text[{i}]", ("text",))
            if not isinstance(it["text"], str) or not it["text"].strip() or len(it["text"]) > 500:
                raise EffectsError("text must be a non-empty string up to 500 chars")
            if it.get("style", "fade") not in TEXT_STYLES:
                raise EffectsError(f"unknown text style {it.get('style')!r}")
            _check_range(it.get("start", 0), 0, 86400, "text.start")
            _check_range(it.get("duration", 3), 0.05, 86400, "text.duration")
            _check_range(it.get("size", 24), 8, 300, "text.size")
            _check_range(it.get("fade", 0.5), 0, 5, "text.fade")
            if it.get("position", "center") not in ("center", "top", "bottom"):
                raise EffectsError("text.position must be center|top|bottom")
            if not re.fullmatch(r"[a-zA-Z]+(@[01](\.\d+)?)?|#[0-9a-fA-F]{6}|0x[0-9a-fA-F]{6}",
                                str(it.get("color", "white"))):
                raise EffectsError("text.color must be a name or #RRGGBB")
            if "subtitle" in it and not isinstance(it["subtitle"], str):
                raise EffectsError("text.subtitle must be a string")
    return s


# --------------------------------------------------------------------------- probing / running

def probe(path: str | Path) -> dict:
    """Return {'duration', 'width', 'height', 'has_audio', 'has_video'} via ffprobe."""
    cmd = ["ffprobe", "-v", "error", "-show_entries",
           "format=duration:stream=codec_type,width,height", "-of", "json", str(path)]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if res.returncode != 0:
        raise EffectsError(f"ffprobe failed for {path}: {res.stderr.strip()[-400:]}")
    data = json.loads(res.stdout or "{}")
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), {})
    return {"duration": float(data.get("format", {}).get("duration", 0) or 0),
            "width": int(v.get("width", 0) or 0), "height": int(v.get("height", 0) or 0),
            "has_video": bool(v), "has_audio": any(s.get("codec_type") == "audio" for s in streams)}


def run_ffmpeg(args: Sequence[str], timeout: float = 600) -> None:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise EffectsError("ffmpeg not found on PATH")
    res = subprocess.run([exe, "-hide_banner", "-nostdin", "-y", *args], capture_output=True,
                         text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if res.returncode != 0:
        raise EffectsError(f"ffmpeg failed: {res.stderr.strip()[-1500:]}")


def verify_output(path: str | Path, expected_duration: float | None = None,
                  tolerance: float = 0.25) -> dict:
    info = probe(path)
    if not info["has_video"] or info["duration"] <= 0:
        raise EffectsError(f"output has no decodable video: {path}")
    if expected_duration is not None and abs(info["duration"] - expected_duration) > tolerance:
        raise EffectsError(f"output duration {info['duration']:.2f}s != expected "
                           f"{expected_duration:.2f}s")
    return info


# --------------------------------------------------------------------------- composition

def build_graph(clips: Sequence[dict], spec: dict, workdir: Path) -> tuple[str, bool, float]:
    """Build the full filter_complex. ``clips`` are probe() dicts. Returns
    (graph, has_audio, expected_duration). Output labels are [vout] and [aout]."""
    spec = validate_spec(spec, len(clips))
    w, h = spec.get("resolution") or (clips[0]["width"] - clips[0]["width"] % 2,
                                      clips[0]["height"] - clips[0]["height"] % 2)
    fps = int(spec.get("fps", 30))
    use_audio = all(c["has_audio"] for c in clips)
    parts: list[str] = []
    for i in range(len(clips)):
        parts.append(f"[{i}:v]scale={w}:{h}:force_original_aspect_ratio=decrease,"
                     f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps},format=yuv420p,"
                     f"settb=1/{fps * 1000}[n{i}]")
        if use_audio:
            parts.append(f"[{i}:a]aresample=48000,aformat=sample_fmts=fltp:"
                         f"channel_layouts=stereo[na{i}]")
    durs = [c["duration"] for c in clips]
    if len(clips) > 1:
        parts.append(transition_graph(durs, spec["transitions"], [f"n{i}" for i in range(len(clips))],
                                      "s0", [f"na{i}" for i in range(len(clips))] if use_audio else None,
                                      "a0" if use_audio else None))
        duration = transitions_total_duration(durs, [t["duration"] for t in spec["transitions"]])
    else:
        parts.append("[n0]null[s0]")
        if use_audio:
            parts.append("[na0]anull[a0]")
        duration = durs[0]
    v, a = "s0", "a0" if use_audio else None
    if "speed_ramp" in spec:
        segs = speed_segments(spec["speed_ramp"], duration)
        parts.append(speed_ramp_graph(v, "s1", segs, a, "a1" if a else None))
        v, a = "s1", ("a1" if a else None)
        duration = sum((e - s) / sp for s, e, sp in segs)
    chain: list[str] = []
    if "ken_burns" in spec:
        kb = spec["ken_burns"]
        chain.append(ken_burns_filter(w, h, fps, duration, kb.get("zoom", 1.2),
                                      kb.get("direction", "in")))
    if chain:
        parts.append(f"[{v}]{','.join(chain)}[s2]")
        v = "s2"
    if "grade" in spec:
        g = spec["grade"]
        parts.append(blend_segment(v, "s3", grade_filter(g["preset"]), g.get("intensity", 1.0), "gr"))
        v = "s3"
    if "lut" in spec:
        lt = spec["lut"]
        parts.append(blend_segment(v, "s4", lut_filter(lt["path"]), lt.get("intensity", 1.0), "lt"))
        v = "s4"
    post: list[str] = []
    if "vignette" in spec:
        post.append(vignette_filter(spec["vignette"].get("strength", 0.5)))
    if "grain" in spec:
        post.append(grain_filter(spec["grain"].get("strength", 0.3)))
    if "letterbox" in spec:
        lb = spec["letterbox"]
        post.append(letterbox_filter(w, h, 2.39 if lb is True else lb.get("ratio", 2.39)))
    counter = [0]
    for item in spec.get("text", []):
        post.extend(text_filters(item, w, h, workdir, counter))
    post.append("format=yuv420p")
    parts.append(f"[{v}]{','.join(post)}[vout]")
    if a:
        parts.append(f"[{a}]anull[aout]")
    return ";".join(parts), bool(a), duration


def apply_effects(input: str | Path | Sequence[str | Path], output: str | Path, spec: dict,
                  *, timeout: float = 1800) -> dict:
    """Render ``input`` (a path or list of clips joined by transitions) to ``output``.
    Returns verify_output() info plus 'expected_duration'."""
    inputs = [input] if isinstance(input, (str, Path)) else list(input)
    if not inputs:
        raise EffectsError("no input clips")
    for p in inputs:
        if not Path(p).is_file():
            raise EffectsError(f"input not found: {p}")
    validate_spec(spec, len(inputs))
    clips = [probe(p) for p in inputs]
    if not all(c["has_video"] for c in clips):
        raise EffectsError("every input needs a video stream")
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tmi_fx_") as td:
        graph, has_audio, expected = build_graph(clips, spec, Path(td))
        args: list[str] = []
        for p in inputs:
            args += ["-i", str(p)]
        args += ["-filter_complex", graph, "-map", "[vout]"]
        if has_audio:
            args += ["-map", "[aout]", "-c:a", "aac", "-b:a", "160k"]
        else:
            args += ["-an"]
        args += ["-c:v", "libx264", "-preset", "medium", "-crf", str(int(spec.get("crf", 20))),
                 "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-t", f"{expected:.3f}",
                 str(output)]
        run_ffmpeg(args, timeout=timeout)
    info = verify_output(output, expected, tolerance=max(0.25, expected * 0.05))
    info["expected_duration"] = expected
    return info


__all__ = [
    "EffectsError", "TRANSITIONS", "TEXT_STYLES", "GRADE_PRESETS", "LUT_DIR", "TELUGU_FONT",
    "escape_option_value", "escape_graph_value", "escape_drawtext_text", "filter_path",
    "grade_filter", "blend_segment", "validate_lut_path", "lut_filter", "write_cube",
    "generate_luts", "read_cube", "vignette_filter", "grain_filter", "letterbox_filter",
    "ken_burns_filter", "speed_segments", "speed_ramp_graph", "xfade_offsets",
    "transitions_total_duration", "transition_graph", "has_telugu", "font_for", "graphemes",
    "fade_alpha", "drawtext_filter", "text_filters", "validate_spec", "probe", "run_ffmpeg",
    "verify_output", "build_graph", "apply_effects",
]

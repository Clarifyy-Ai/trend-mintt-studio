"""Visual timeline editor model + renderer.

Timelines live in ``<data_dir>/timelines/<id>.json`` (atomic writes) with an undo/redo
history (cap 50). Media paths are stored relative to the data dir and must sit inside an
allowed media folder; the browser can never point the renderer at arbitrary disk paths.

render() pipeline: accurate trim of each clip -> effects.apply_effects (transitions, text,
look) -> optional mix_with_music + replace_audio_in_video -> final delivery encode via
tmi.encoders (GPU with CPU fallback) -> video_qc / validate_profile_output. Outputs are
versioned as ``<data_dir>/media/timeline/<id>/vNNN.mp4`` with a JSON sidecar.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from tmi import effects

HISTORY_CAP = 50
MEDIA_ROOTS = {"episodes", "video_projects", "chat_files", "input_center", "universal_outputs", "media"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".m4v"}
AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}
OUTPUT_PRESETS = {
    # name: (width, height, encoders profile or None)
    "youtube_1080p": (1920, 1080, "youtube_1080p"),
    "shorts_1080x1920": (1080, 1920, "shorts_1080x1920"),
    "4k": (3840, 2160, "4k"),
    "hdr10": (3840, 2160, "hdr10"),
    "draft_360p": (640, 360, None),  # quick preview, no delivery encode
}
_ID = re.compile(r"^[a-z0-9]{6,32}$")
_LOCK = threading.Lock()


class TimelineError(ValueError):
    pass


# --------------------------------------------------------------------------- storage

def _dir(data_dir: Path) -> Path:
    return Path(data_dir) / "timelines"


def _path(data_dir: Path, tid: str) -> Path:
    if not isinstance(tid, str) or not _ID.fullmatch(tid):
        raise TimelineError("Invalid timeline id")
    return _dir(data_dir) / f"{tid}.json"


def _atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _new_state(name: str) -> dict:
    return {
        "name": (name or "Untitled timeline")[:120],
        "clips": [],          # [{id, path, in, out, source_duration}]
        "transitions": [],    # one per junction: None or {type, duration}
        "texts": [],          # [{id, text, start, duration, style, position, size, color}]
        "music": None,        # {path, license, duck_db, gain_db}
        "look": {},           # grade/lut/vignette/grain/letterbox (effects spec subset)
        "output": {"preset": "youtube_1080p", "fps": 30, "use_gpu": True},
    }


def create(data_dir: Path, name: str = "") -> dict:
    tid = uuid.uuid4().hex[:12]
    doc = {"id": tid, "created_at": time.time(), "updated_at": time.time(),
           "state": _new_state(name), "past": [], "future": []}
    _atomic_write(_path(data_dir, tid), doc)
    return view(doc)


def load(data_dir: Path, tid: str) -> dict:
    p = _path(data_dir, tid)
    if not p.is_file():
        raise KeyError(tid)
    return json.loads(p.read_text(encoding="utf-8"))


def list_timelines(data_dir: Path) -> list[dict]:
    out = []
    for p in sorted(_dir(data_dir).glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            out.append({"id": d["id"], "name": d["state"]["name"], "updated_at": d.get("updated_at"),
                        "clips": len(d["state"]["clips"]), "duration": duration(d["state"])})
        except (OSError, ValueError, KeyError):
            continue
    return out


def delete(data_dir: Path, tid: str) -> None:
    p = _path(data_dir, tid)
    if p.is_file():
        p.unlink()


def view(doc: dict) -> dict:
    return {"id": doc["id"], "state": doc["state"], "duration": duration(doc["state"]),
            "can_undo": bool(doc["past"]), "can_redo": bool(doc["future"]),
            "updated_at": doc.get("updated_at")}


# --------------------------------------------------------------------------- path validation

def resolve_media(data_dir: Path, rel: str, kinds: set[str]) -> Path:
    """Resolve a browser-supplied media path; it must be inside an allowed data-dir folder."""
    if not isinstance(rel, str) or not rel.strip() or "\x00" in rel:
        raise TimelineError("Media path required")
    root = Path(data_dir).resolve()
    candidate = Path(rel)
    target = (candidate if candidate.is_absolute() else root / candidate).resolve()
    try:
        parts = target.relative_to(root).parts
    except ValueError:
        raise TimelineError("Media must be inside the studio data folder") from None
    if not parts or parts[0] not in MEDIA_ROOTS:
        raise TimelineError("Media must come from the media bin")
    if target.suffix.lower() not in kinds:
        raise TimelineError(f"Unsupported file type {target.suffix}")
    if not target.is_file():
        raise TimelineError("Media file not found")
    return target


def _rel(data_dir: Path, p: Path) -> str:
    return p.resolve().relative_to(Path(data_dir).resolve()).as_posix()


# --------------------------------------------------------------------------- ops

def duration(state: dict) -> float:
    total = sum(c["out"] - c["in"] for c in state["clips"])
    total -= sum(t["duration"] for t in state["transitions"] if t)
    return round(max(0.0, total), 3)


def _num(v, lo, hi, name) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        raise TimelineError(f"{name} must be a number") from None
    if not (lo <= f <= hi):
        raise TimelineError(f"{name} must be in {lo}..{hi}")
    return f


def _find(items: list, item_id: str) -> int:
    for i, it in enumerate(items):
        if it["id"] == item_id:
            return i
    raise TimelineError("Unknown item")


def _probe_duration(path: Path) -> float:
    try:
        return float(effects.probe(path)["duration"])
    except Exception as exc:  # noqa: BLE001
        raise TimelineError(f"Could not read media: {exc}") from None


def _sync_transitions(s: dict) -> None:
    n = max(0, len(s["clips"]) - 1)
    t = s["transitions"][:n]
    s["transitions"] = t + [None] * (n - len(t))


def _check_transitions(s: dict) -> None:
    for i, t in enumerate(s["transitions"]):
        if not t:
            continue
        a, b = s["clips"][i], s["clips"][i + 1]
        if t["duration"] >= min(a["out"] - a["in"], b["out"] - b["in"]):
            raise TimelineError("Transition is longer than an adjacent clip")


def apply_op(data_dir: Path, state: dict, op: dict) -> dict:
    """Return a new state with ``op`` applied (pure apart from probing media)."""
    s = copy.deepcopy(state)
    kind = op.get("op")
    if kind == "add_clip":
        src = resolve_media(data_dir, op.get("path"), VIDEO_EXT)
        dur = _probe_duration(src)
        cin = _num(op.get("in", 0), 0, dur, "in")
        cout = _num(op.get("out", dur), 0, dur, "out") if op.get("out") is not None else dur
        if cout - cin < 0.1:
            raise TimelineError("Clip must be at least 0.1s")
        clip = {"id": uuid.uuid4().hex[:8], "path": _rel(data_dir, src), "in": round(cin, 3),
                "out": round(cout, 3), "source_duration": round(dur, 3)}
        idx = op.get("index")
        idx = len(s["clips"]) if idx is None else int(_num(idx, 0, len(s["clips"]), "index"))
        s["clips"].insert(idx, clip)
        if len(s["clips"]) > 1:
            s["transitions"].insert(max(0, idx - 1), None)
        _sync_transitions(s)
    elif kind == "move_clip":
        i = _find(s["clips"], op.get("clip_id"))
        to = int(_num(op.get("index"), 0, len(s["clips"]) - 1, "index"))
        s["clips"].insert(to, s["clips"].pop(i))
    elif kind == "trim_clip":
        c = s["clips"][_find(s["clips"], op.get("clip_id"))]
        cin = _num(op.get("in", c["in"]), 0, c["source_duration"], "in")
        cout = _num(op.get("out", c["out"]), 0, c["source_duration"], "out")
        if cout - cin < 0.1:
            raise TimelineError("Clip must be at least 0.1s")
        c["in"], c["out"] = round(cin, 3), round(cout, 3)
    elif kind == "remove_clip":
        i = _find(s["clips"], op.get("clip_id"))
        s["clips"].pop(i)
        if s["transitions"]:
            s["transitions"].pop(min(i, len(s["transitions"]) - 1))
        _sync_transitions(s)
    elif kind == "set_transition":
        i = int(_num(op.get("index"), 0, max(0, len(s["clips"]) - 2), "index"))
        if len(s["clips"]) < 2:
            raise TimelineError("Need two clips for a transition")
        t = op.get("transition")
        if t:
            if t.get("type") not in effects.TRANSITIONS:
                raise TimelineError("Unknown transition type")
            t = {"type": t["type"], "duration": round(_num(t.get("duration", 0.5), 0.05, 5, "duration"), 3)}
        s["transitions"][i] = t or None
    elif kind in ("add_text", "update_text"):
        if kind == "add_text":
            item = {"id": uuid.uuid4().hex[:8], "text": "", "start": 0.0, "duration": 3.0,
                    "style": "fade", "position": "bottom", "size": 48, "color": "white"}
            s["texts"].append(item)
        else:
            item = s["texts"][_find(s["texts"], op.get("text_id"))]
        for key in ("text", "start", "duration", "style", "position", "size", "color"):
            if key in op:
                item[key] = op[key]
        _validate_text(item)
    elif kind == "remove_text":
        s["texts"].pop(_find(s["texts"], op.get("text_id")))
    elif kind == "set_music":
        lic = str(op.get("license") or "").strip()
        if not lic:
            raise TimelineError("A music license is required (e.g. 'own' or 'royalty-free: <source>')")
        src = resolve_media(data_dir, op.get("path"), AUDIO_EXT | VIDEO_EXT)
        s["music"] = {"path": _rel(data_dir, src), "license": lic[:300],
                      "duck_db": _num(op.get("duck_db", -12), -40, 0, "duck_db"),
                      "gain_db": _num(op.get("gain_db", -18), -40, 0, "gain_db")}
    elif kind == "remove_music":
        s["music"] = None
    elif kind == "set_look":
        look = {k: v for k, v in (op.get("look") or {}).items() if v not in (None, "", False)}
        if "lut" in look and isinstance(look["lut"], dict):
            name = Path(str(look["lut"].get("path", ""))).name
            look["lut"] = {"path": name, "intensity": look["lut"].get("intensity", 1.0)}
        allowed = {"grade", "lut", "vignette", "grain", "letterbox"}
        if set(look) - allowed:
            raise TimelineError("Unknown look setting")
        try:
            effects.validate_spec(_look_spec(look))
        except effects.EffectsError as exc:
            raise TimelineError(str(exc)) from None
        s["look"] = look
    elif kind == "set_output":
        out = dict(s["output"])
        if "preset" in op:
            if op["preset"] not in OUTPUT_PRESETS:
                raise TimelineError("Unknown output preset")
            out["preset"] = op["preset"]
        if "fps" in op:
            out["fps"] = int(_num(op["fps"], 12, 60, "fps"))
        if "use_gpu" in op:
            out["use_gpu"] = bool(op["use_gpu"])
        s["output"] = out
    elif kind == "rename":
        s["name"] = str(op.get("name") or "Untitled timeline")[:120]
    else:
        raise TimelineError(f"Unknown op {kind!r}")
    _check_transitions(s)
    return s


def _validate_text(item: dict) -> None:
    if not isinstance(item["text"], str) or len(item["text"]) > 500:
        raise TimelineError("Text must be up to 500 characters")
    item["start"] = round(_num(item["start"], 0, 86400, "start"), 3)
    item["duration"] = round(_num(item["duration"], 0.1, 86400, "duration"), 3)
    item["size"] = int(_num(item["size"], 8, 300, "size"))
    if item["style"] not in effects.TEXT_STYLES:
        raise TimelineError("Unknown text style")
    if item["position"] not in ("center", "top", "bottom"):
        raise TimelineError("position must be center|top|bottom")
    if not re.fullmatch(r"[a-zA-Z]+|#[0-9a-fA-F]{6}", str(item["color"])):
        raise TimelineError("color must be a name or #RRGGBB")


def _look_spec(look: dict) -> dict:
    spec = copy.deepcopy(look)
    if "lut" in spec:
        spec["lut"]["path"] = str(effects.LUT_DIR / Path(spec["lut"]["path"]).name)
    return spec


def mutate(data_dir: Path, tid: str, op: dict) -> dict:
    with _LOCK:
        doc = load(data_dir, tid)
        if op.get("op") == "undo":
            if not doc["past"]:
                raise TimelineError("Nothing to undo")
            doc["future"].append(doc["state"])
            doc["state"] = doc["past"].pop()
        elif op.get("op") == "redo":
            if not doc["future"]:
                raise TimelineError("Nothing to redo")
            doc["past"].append(doc["state"])
            doc["state"] = doc["future"].pop()
        else:
            new = apply_op(data_dir, doc["state"], op)
            doc["past"] = (doc["past"] + [doc["state"]])[-HISTORY_CAP:]
            doc["future"] = []
            doc["state"] = new
        doc["updated_at"] = time.time()
        _atomic_write(_path(data_dir, tid), doc)
        return view(doc)


def luts() -> list[str]:
    return sorted(p.name for p in effects.LUT_DIR.glob("*.cube"))


# --------------------------------------------------------------------------- render

def _ffmpeg(args: list[str], timeout: float = 1800) -> None:
    kw = {"capture_output": True, "timeout": timeout}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    done = subprocess.run(["ffmpeg", "-hide_banner", "-y", *args], **kw)
    if done.returncode != 0:
        raise TimelineError(done.stderr.decode("utf-8", "replace")[-1200:] or "ffmpeg failed")


def build_spec(state: dict) -> dict:
    w, h, _ = OUTPUT_PRESETS[state["output"]["preset"]]
    spec: dict = {"resolution": [w, h], "fps": int(state["output"].get("fps", 30))}
    if len(state["clips"]) > 1:
        # A junction without a chosen transition becomes a near-cut (shortest xfade allowed).
        spec["transitions"] = [t or {"type": "fade", "duration": 0.05} for t in state["transitions"]]
    texts = [{k: t[k] for k in ("text", "start", "duration", "style", "position", "size", "color")}
             for t in state["texts"] if t["text"].strip()]
    if texts:
        spec["text"] = texts
    spec.update(_look_spec(state.get("look") or {}))
    return spec


def expected_duration(state: dict) -> float:
    total = sum(c["out"] - c["in"] for c in state["clips"])
    spec_t = build_spec(state).get("transitions", [])
    return round(total - sum(t["duration"] for t in spec_t), 3)


def _next_version(folder: Path) -> Path:
    nums = [int(m.group(1)) for p in folder.glob("v*.mp4") if (m := re.fullmatch(r"v(\d{3})\.mp4", p.name))]
    return folder / f"v{(max(nums) + 1 if nums else 1):03d}.mp4"


def render(data_dir: Path, tid: str, *, progress: Callable[[int, int, str], None] | None = None) -> dict:
    """Render a timeline. ``progress(done, total, msg)`` may raise to cancel between steps."""
    from tmi import audio_mix, video_qc

    data_dir = Path(data_dir)
    state = load(data_dir, tid)["state"]
    if not state["clips"]:
        raise TimelineError("Add at least one clip before rendering")
    preset = state["output"]["preset"]
    _, _, profile = OUTPUT_PRESETS[preset]
    steps = len(state["clips"]) + 4
    step = [0]

    def tick(msg: str) -> None:
        step[0] += 1
        if progress:
            progress(min(step[0], steps - 1), steps, msg)

    out_dir = data_dir / "media" / "timeline" / tid
    out_dir.mkdir(parents=True, exist_ok=True)
    output = _next_version(out_dir)
    with tempfile.TemporaryDirectory(prefix="tmi_tl_") as td:
        work = Path(td)
        trimmed = []
        for i, clip in enumerate(state["clips"]):
            tick(f"Trimming clip {i + 1}/{len(state['clips'])}")
            src = resolve_media(data_dir, clip["path"], VIDEO_EXT)
            dst = work / f"clip{i:03d}.mp4"
            dur = clip["out"] - clip["in"]
            has_audio = effects.probe(src)["has_audio"]
            args = ["-ss", f"{clip['in']:.3f}", "-i", str(src)]
            if not has_audio:  # uniform audio so transitions keep a soundtrack
                args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
            args += ["-t", f"{dur:.3f}", "-map", "0:v:0", "-map", "0:a:0" if has_audio else "1:a:0",
                     "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p",
                     "-c:a", "aac", "-ar", "48000", "-ac", "2", str(dst)]
            _ffmpeg(args)
            trimmed.append(dst)
        tick("Applying transitions, text and look")
        spec = build_spec(state)
        fx_out = work / "fx.mp4"
        try:
            effects.apply_effects(trimmed, fx_out, spec)
        except effects.EffectsError as exc:
            raise TimelineError(str(exc)) from None
        current = fx_out
        tick("Mixing music" if state.get("music") else "Preparing audio")
        music_report = None
        audio_report = None
        if state.get("music"):
            m = state["music"]
            music = resolve_media(data_dir, m["path"], AUDIO_EXT | VIDEO_EXT)
            narration = work / "narration.wav"
            _ffmpeg(["-i", str(current), "-vn", "-ac", "2", "-ar", "48000", str(narration)])
            mixed = work / "mixed.m4a"
            music_report = audio_mix.mix_with_music(narration, music, mixed, music_license=m["license"],
                                                    duck_db=float(m["duck_db"]), music_gain_db=float(m["gain_db"]))
            muxed = work / "muxed.mp4"
            _ffmpeg(["-i", str(current), "-i", str(mixed), "-map", "0:v:0", "-map", "1:a:0",
                     "-c:v", "copy", "-c:a", "copy", "-shortest", str(muxed)])
            current = muxed
        else:
            from tmi.errors import RenderError
            from tmi.media import AudioMastering, master_audio

            measured = audio_mix.measure_loudness(current)
            if measured["integrated_lufs"] == float("-inf"):
                audio_report = {"status": "silent", "detail": "No audible source audio to master"}
            else:
                mastered = work / "mastered.wav"
                # Leave AAC encoding headroom so the delivered true peak stays <= -1.5 dBTP.
                try:
                    master_audio(current, mastered, AudioMastering(playback_speed=1.0, true_peak_dbtp=-2.0))
                except RenderError as exc:
                    if "missed the integrated loudness target" not in str(exc):
                        raise
                    # Brief peaks can make -14 LUFS impossible under the peak ceiling.
                    # Keep a playable export and mark the measured result for review.
                    _ffmpeg(["-i", str(current), "-vn", "-af",
                             "loudnorm=I=-14:TP=-2:LRA=11:linear=false", "-ar", "48000",
                             "-ac", "2", "-c:a", "pcm_s24le", str(mastered)])
                muxed = work / "muxed.mp4"
                audio_mix.replace_audio_in_video(current, mastered, muxed)
                current = muxed
        tick("Encoding delivery file")
        encoder_used = "libx264 (draft)"
        partial = output.with_name(output.stem + ".partial.mp4")
        if profile is None:
            shutil.copyfile(current, partial)
        else:
            from tmi import encoders
            detected = encoders.detect_encoders(data_dir)

            def build(enc_args: list[str]) -> list[str]:
                vf = encoders.scale_filter(profile)
                return ["-i", str(current), *(["-vf", vf] if vf else []), *enc_args,
                        "-c:a", "copy", "-movflags", "+faststart", str(partial)]

            try:
                used = encoders.run_with_fallback(build, profile, _ffmpeg,
                                                  prefer_gpu=bool(state["output"].get("use_gpu", True)),
                                                  detected=detected)
            except encoders.EncoderError as exc:
                raise TimelineError(f"{preset.upper()} is not supported on this machine: {exc}") from None
            encoder_used = used[used.index("-c:v") + 1] if "-c:v" in used else "unknown"
        tick("Checking output")
        w, h, _ = OUTPUT_PRESETS[preset]
        exp = expected_duration(state)
        try:
            qc = video_qc.validate_video(partial, expected_duration_s=exp, expected_width=w, expected_height=h,
                                         require_audio=True, duration_tolerance_s=max(0.35, exp * 0.05))
            final_loudness = audio_mix.measure_loudness(partial)
            if final_loudness["integrated_lufs"] != float("-inf"):
                audio_passed = (abs(final_loudness["integrated_lufs"] - audio_mix.TARGET_LUFS)
                                <= audio_mix.LUFS_TOLERANCE
                                and final_loudness["true_peak_dbtp"] <= audio_mix.TARGET_TP)
                audio_report = {"status": "passed" if audio_passed else "needs_review",
                                "loudness": final_loudness,
                                "detail": "Audio meets delivery targets" if audio_passed
                                else "Audio needs level review before publishing"}
            profile_qc = None
            if profile in ("4k", "hdr10"):
                from tmi import encoders
                profile_qc = encoders.validate_profile_output(partial, profile)
                if not profile_qc["ok"]:
                    raise TimelineError("Output profile validation failed: " + "; ".join(profile_qc["errors"]))
            os.replace(partial, output)
            qc["path"] = str(output)
        except Exception:
            partial.unlink(missing_ok=True)
            raise
    record = {"timeline_id": tid, "version": output.stem, "path": _rel(data_dir, output),
              "url": "/media/" + _rel(data_dir, output), "preset": preset, "encoder": encoder_used,
              "expected_duration": exp,
              "qc_passed": bool(qc.get("passed")) and (audio_report or {}).get("status") != "needs_review",
              "qc": qc,
              "profile_qc": profile_qc,
              "music_license": (state.get("music") or {}).get("license"),
              "music_report": {k: v for k, v in (music_report or {}).items() if isinstance(v, (str, int, float))},
              "audio_report": audio_report,
              "rendered_at": time.time(), "timeline": state}
    try:
        _atomic_write(output.with_suffix(".json"), record)
    except Exception:
        output.unlink(missing_ok=True)
        raise
    if progress:
        progress(steps, steps, "Done")
    return {k: record[k] for k in ("timeline_id", "version", "path", "url", "preset", "encoder",
                                   "expected_duration", "qc_passed", "audio_report")}


def renders(data_dir: Path, tid: str) -> list[dict]:
    _path(data_dir, tid)
    folder = Path(data_dir) / "media" / "timeline" / tid
    out = []
    for p in sorted(folder.glob("v*.mp4")):
        rel = _rel(data_dir, p)
        out.append({"version": p.stem, "path": rel, "url": "/media/" + rel})
    return out

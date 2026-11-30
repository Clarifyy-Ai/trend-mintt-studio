"""DJ mixing engine: synthetic click tracks at known BPMs/keys rendered with FFmpeg."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tmi.tools import dj_mix

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                                reason="ffmpeg/ffprobe not on PATH")

OFFSET = 1.3  # leading silence before the first downbeat
# (name, bpm, triad + bass in Hz, expected Camelot)
SPECS = [
    ("c_major_120", 120.0, (261.63, 329.63, 392.00, 130.81), "8B"),
    ("fsharp_major_124", 124.0, (369.99, 466.16, 554.37, 185.00), "2B"),
    ("g_major_128", 128.0, (196.00, 246.94, 293.66, 98.00), "9B"),
]


def make_track(path: Path, bpm: float, freqs, seconds: float = 60.0, offset: float = OFFSET) -> Path:
    p = 60.0 / bpm
    f1, f2, f3, fb = freqs
    T = f"(t-{offset})"
    expr = (
        f"0.6*gte(t,{offset})*("
        f"0.5*sin(2*PI*50*{T})*exp(-25*mod({T},{p}))*(1+lt(mod({T},{4 * p}),{p}))"
        f"+0.35*(2*random(0)-1)*exp(-150*mod({T},{p}))*(1+lt(mod({T},{4 * p}),{p}))"
        f"+0.07*(sin(2*PI*{f1}*{T})+sin(2*PI*{f2}*{T})+sin(2*PI*{f3}*{T}))+0.09*sin(2*PI*{fb}*{T}))"
    )
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                    f"aevalsrc='{expr}':s=44100:d={seconds}", "-ac", "2", "-c:a", "pcm_s16le", str(path)],
                   check=True, capture_output=True)
    return path


@pytest.fixture(scope="module")
def library(tmp_path_factory):
    root = tmp_path_factory.mktemp("djdata")
    music = root / "music"
    music.mkdir()
    paths = {name: make_track(music / f"{name}.wav", bpm, freqs) for name, bpm, freqs, _ in SPECS}
    return root, paths


@pytest.fixture(scope="module")
def analyses(library):
    _, paths = library
    return {name: dj_mix.analyze_track(p) for name, p in paths.items()}


def test_bpm_detection_within_one_bpm(analyses):
    for name, bpm, _, _ in SPECS:
        assert abs(analyses[name]["bpm"] - bpm) <= 1.0, (name, analyses[name]["bpm"])
        assert abs(analyses[name]["bpm"] - bpm) <= 0.1  # in practice far tighter than the requirement


def test_first_downbeat_after_silence(analyses):
    for name, *_ in SPECS:
        a = analyses[name]
        assert a["first_sound_s"] >= OFFSET - 0.06
        assert abs(a["first_downbeat_s"] - OFFSET) <= 0.015, (name, a["first_downbeat_s"])
        bar = 4 * a["beat_period_s"]
        assert all(abs((d - OFFSET) / bar - round((d - OFFSET) / bar)) < 0.02 for d in a["downbeats_s"][:10])


def test_key_estimate_and_camelot(analyses):
    for name, _, _, cam in SPECS:
        assert analyses[name]["camelot"] == cam, (name, analyses[name]["key"])
    assert dj_mix.camelot(9, "minor") == "8A"
    assert dj_mix.camelot(0, "major") == "8B"
    assert dj_mix.camelot(4, "minor") == "9A"
    assert dj_mix.camelot_distance("8A", "8B") == 1
    assert dj_mix.camelot_distance("12B", "1B") == 1
    assert dj_mix.camelot_distance("8B", "2B") == 6


def test_loudness_measured(analyses):
    for name, *_ in SPECS:
        assert -40 < analyses[name]["loudness_lufs"] < 0


def test_harmonic_ordering_keeps_compatible_keys_adjacent(analyses):
    names = [s[0] for s in SPECS]
    order = dj_mix.harmonic_order([analyses[n] for n in names])
    played = [names[i] for i in order]
    assert abs(played.index("c_major_120") - played.index("g_major_128")) == 1
    assert sorted(order) == [0, 1, 2]


def test_plan_tempo_match_and_downbeat_transitions(analyses):
    names = [s[0] for s in SPECS]
    alist = [analyses[n] for n in names]
    plan = dj_mix.plan_mix(alist, order=[0, 2, 1], style="smooth", crossfade_bars=8)
    master = plan["master_bpm"]
    assert abs(master - 120.0) <= 0.1
    bar = plan["bar_s"]
    for t in plan["tracks"]:
        assert t["tempo_matched"]
        assert abs(t["bpm_played"] - master) < 1e-6
        assert abs(t["tempo_ratio"] - master / t["bpm_original"]) < 1e-6
    for tr in plan["transitions"]:
        assert tr["bars"] == 8
        assert abs(tr["start_s"] / bar - round(tr["start_s"] / bar)) < 1e-6  # on the master bar grid
        src = next(a for a in alist if a["title"] == plan["tracks"][tr["from"] - 1]["title"])
        assert min(abs(d - tr["out_source_s"]) for d in src["downbeats_s"]) < 0.01  # outgoing downbeat
        # phrase aligned: transition starts a multiple of 8 bars after the outgoing in-point
        rec = plan["tracks"][tr["from"] - 1]
        assert round((tr["out_source_s"] - rec["in_source_s"]) / (4 * src["beat_period_s"])) % 8 == 0
    assert abs(plan["tracks"][0]["in_source_s"] - OFFSET) < 0.015  # leading silence trimmed


def test_plan_target_length_and_validation_errors(analyses):
    alist = [analyses[s[0]] for s in SPECS]
    plan = dj_mix.plan_mix(alist, target_length_s=90, style="radio")
    assert abs(plan["expected_duration_s"] - 90) <= plan["bar_s"]
    with pytest.raises(ValueError):
        dj_mix.plan_mix(alist, order=[0, 0, 1])
    with pytest.raises(ValueError):
        dj_mix.plan_mix(alist, style="trance")
    with pytest.raises(ValueError):
        dj_mix.plan_mix(alist, target_length_s=5)


def test_out_of_range_tempo_not_stretched(analyses):
    a = dict(analyses["c_major_120"])
    b = dict(analyses["g_major_128"], bpm=150.0, beat_period_s=0.4)
    plan = dj_mix.plan_mix([a, b], order=[0, 1])
    assert plan["tracks"][1]["tempo_matched"] is False
    assert plan["tracks"][1]["tempo_ratio"] == 1.0
    assert plan["transitions"][0]["bars"] <= 2 and plan["transitions"][0]["beatmatched"] is False


def test_path_validation(library, tmp_path):
    root, paths = library
    roots = [root.resolve()]
    ok = dj_mix.validate_track_path(paths["c_major_120"], roots)
    assert ok.name == "c_major_120.wav"
    outside = make_track(tmp_path / "outside.wav", 120, SPECS[0][2], seconds=2)
    with pytest.raises(ValueError, match="outside"):
        dj_mix.validate_track_path(outside, roots)
    assert dj_mix.validate_track_path(outside, roots + [tmp_path.resolve()]) == outside.resolve()
    with pytest.raises(ValueError, match="unsupported"):
        dj_mix.validate_track_path(root / "notes.txt", roots)
    with pytest.raises(ValueError, match="not found"):
        dj_mix.validate_track_path(root / "music" / "missing.mp3", roots)
    with pytest.raises(ValueError, match="outside"):
        dj_mix.validate_track_path(root / ".." / "elsewhere.mp3", roots)
    handler = {t["name"]: t for t in dj_mix.TOOLS}["dj_analyze_tracks"]["handler"]
    with pytest.raises(ValueError):
        handler({"data_dir": str(root)}, {"paths": [str(outside)]})


def test_tools_registry_shape():
    names = [t["name"] for t in dj_mix.TOOLS]
    assert names == ["dj_analyze_tracks", "dj_plan_mix", "dj_render_mix"]
    for t in dj_mix.TOOLS:
        assert callable(t["handler"]) and t["description"]
        assert t["parameters"]["type"] == "object" and "paths" in t["parameters"]["required"]


def test_render_mix_end_to_end(library, analyses):
    root, paths = library
    tools = {t["name"]: t["handler"] for t in dj_mix.TOOLS}
    ctx = {"data_dir": str(root)}
    args = {"paths": [str(paths[s[0]]) for s in SPECS], "target_length_s": 100, "style": "club",
            "crossfade_bars": 8, "output_name": "test mix"}
    plan = tools["dj_plan_mix"](ctx, args)["plan"]
    report = tools["dj_render_mix"](ctx, args)
    assert report["ok"], report
    files = report["files"]
    for key in ("wav", "mp3", "tracklist", "cue"):
        assert Path(files[key]).is_file()
    assert Path(files["wav"]).name == "test-mix.wav"
    assert Path(files["wav"]).is_relative_to(root / "media" / "dj_mixes")
    assert abs(report["duration_s"] - 100) <= plan["bar_s"] + 0.1
    for fmt in ("wav", "mp3"):
        loud = report["loudness"][fmt]
        assert abs(loud["integrated_lufs"] + 14) <= 1.0
        assert loud["true_peak_dbtp"] <= -1.0
    assert all(c["ok"] for c in report["validation"])
    assert {c["name"] for c in report["validation"]} >= {
        "decode_wav", "decode_mp3", "duration_wav", "loudness_wav", "true_peak_mp3",
        "transition_1_position", "transition_2_on_downbeat", "tempo_matched"}
    for m in report["transition_measurements"]:
        assert abs(m["measured_offset_ms"]) <= 5
    # tracklist accuracy: matches the plan and the rendered audio's tempo
    saved = json.loads(Path(files["tracklist"]).read_text(encoding="utf-8"))
    assert [t["title"] for t in saved["tracks"]] == [t["title"] for t in plan["tracks"]]
    for got, want in zip(saved["tracks"], plan["tracks"]):
        assert abs(got["start_s"] - want["start_s"]) < 1e-6
        assert got["camelot"] and got["bpm_original"]
    assert saved["transitions"][0]["eq_swap"] is True
    mixed = dj_mix.analyze_track(files["wav"])
    assert abs(mixed["bpm"] - plan["master_bpm"]) <= 1.0
    cue = Path(files["cue"]).read_text(encoding="utf-8")
    assert cue.count("TRACK ") == 3 and "INDEX 01 00:00:00" in cue


def test_render_refuses_unverified_mix(library, monkeypatch):
    root, paths = library
    monkeypatch.setattr(dj_mix, "_locate", lambda *a, **k: (0.08, 0.9))  # pretend transition is 80 ms off
    handler = {t["name"]: t["handler"] for t in dj_mix.TOOLS}["dj_render_mix"]
    out = handler({"data_dir": str(root)}, {"paths": [str(paths["c_major_120"]), str(paths["g_major_128"])],
                                            "target_length_s": 30, "style": "radio", "output_name": "bad"})
    assert out["ok"] is False and "transition_1_position" in out["error"]
    assert not list((root / "media" / "dj_mixes").rglob("bad.*"))

import shutil
import subprocess

import pytest

from tmi import effects as fx

HAVE_FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg not available")


def make_clip(path, dur=2.0, src="testsrc", audio=True, freq=440):
    args = ["ffmpeg", "-hide_banner", "-y", "-f", "lavfi", "-i",
            f"{src}=size=320x180:rate=30:duration={dur}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency={freq}:duration={dur}"]
    args += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-shortest"]
    args += ["-c:a", "aac"] if audio else []
    args.append(str(path))
    subprocess.run(args, check=True, capture_output=True)
    return path


# ---------------------------------------------------------------- pure builders

def test_grade_presets_present():
    for name in ("teal_orange", "warm_documentary", "cool_mystery", "black_white",
                 "vintage_film", "high_contrast"):
        assert fx.grade_filter(name)
    assert "colorbalance" in fx.grade_filter("teal_orange")
    with pytest.raises(fx.EffectsError):
        fx.grade_filter("nope")


def test_blend_segment_intensity():
    full = fx.blend_segment("a", "b", "eq=contrast=1.2", 1.0, "g")
    assert full == "[a]eq=contrast=1.2[b]"
    half = fx.blend_segment("a", "b", "eq=contrast=1.2", 0.5, "g")
    assert "split" in half and "all_opacity=0.5" in half
    with pytest.raises(fx.EffectsError):
        fx.blend_segment("a", "b", "null", 1.5, "g")


def test_xfade_offsets_math():
    assert fx.xfade_offsets([3, 3], [1]) == [2]
    assert fx.xfade_offsets([4, 3, 5], [1, 0.5]) == [3, 5.5]
    assert fx.transitions_total_duration([4, 3, 5], [1, 0.5]) == 10.5
    with pytest.raises(fx.EffectsError):
        fx.xfade_offsets([1, 3], [1])
    with pytest.raises(fx.EffectsError):
        fx.xfade_offsets([3, 3], [])


def test_transition_graph_with_audio():
    g = fx.transition_graph([3, 3, 3], [{"type": "wipeleft", "duration": 1},
                                        {"type": "circleopen", "duration": 0.5}],
                            ["v0", "v1", "v2"], "vo", ["a0", "a1", "a2"], "ao")
    assert "xfade=transition=wipeleft:duration=1:offset=2[xv0]" in g
    assert "[xv0][v2]xfade=transition=circleopen:duration=0.5:offset=4.5[vo]" in g
    assert "acrossfade=d=1" in g and g.endswith("[ao]")


def test_escaping():
    assert fx.escape_option_value("a:b'c\\") == "a\\:b\\'c\\\\"
    assert fx.escape_graph_value("x,y;[z]") == "x\\,y\\;\\[z\\]"
    assert "%%" in fx.escape_drawtext_text("100%")
    p = fx.filter_path(fx.TELUGU_FONT)
    assert p.startswith("'") and "\\:" in p and "\\\\" not in p


def test_extras():
    assert fx.vignette_filter(0).startswith("vignette=")
    assert "noise=" in fx.grain_filter(0.5)
    lb = fx.letterbox_filter(1920, 1080, 2.39)
    assert lb.count("drawbox") == 2 and "h=138" in lb
    assert fx.letterbox_filter(320, 180, 1.5) == "null"
    kb = fx.ken_burns_filter(320, 180, 30, 3, 1.3)
    assert "zoompan" in kb and "cos(PI" in kb and "s=320x180" in kb


def test_speed_segments_and_graph():
    segs = fx.speed_segments([{"start": 1, "end": 2, "speed": 2}], 3)
    assert segs == [(0.0, 1.0, 1.0), (1.0, 2.0, 2.0), (2.0, 3.0, 1.0)]
    g = fx.speed_ramp_graph("i", "o", segs, "ia", "oa")
    assert "split=3" in g and "setpts=(PTS-STARTPTS)/2" in g and "concat=n=3:v=1:a=1" in g
    assert "atempo=2.0,atempo=2" in fx.speed_ramp_graph("i", "o", [(0, 1, 4)], "a", "b")


def test_text_filters_and_telugu(tmp_path):
    assert fx.TELUGU_FONT.exists()
    assert fx.font_for("నమస్కారం") .name.startswith("NotoSansTelugu")
    assert fx.font_for("hello").name.startswith("DejaVu")
    g = fx.graphemes("నమస్కారం")
    assert "".join(g) == "నమస్కారం" and len(g) < len("నమస్కారం")
    f = fx.text_filters({"text": "it's 50%: ok", "style": "fade", "start": 0.5, "duration": 2},
                        320, 180, tmp_path)
    assert len(f) == 1 and "textfile=" in f[0] and "expansion=none" in f[0]
    assert (tmp_path / "text_001.txt").read_text(encoding="utf-8") == "it's 50%: ok"
    tw = fx.text_filters({"text": "abc", "style": "typewriter", "duration": 2}, 320, 180, tmp_path)
    assert len(tw) == 3
    lt = fx.text_filters({"text": "Name", "subtitle": "Role", "style": "lower_third"},
                         320, 180, tmp_path)
    assert lt[0].startswith("drawbox") and len(lt) == 3


def test_spec_validation():
    with pytest.raises(fx.EffectsError):
        fx.validate_spec({"bogus": 1})
    with pytest.raises(fx.EffectsError):
        fx.validate_spec({"grade": {"preset": "teal_orange", "intensity": 2}})
    with pytest.raises(fx.EffectsError):
        fx.validate_spec({"grade": {"preset": "teal_orange", "extra": 1}})
    with pytest.raises(fx.EffectsError):
        fx.validate_spec({"transitions": {"type": "spin", "duration": 1}}, 2)
    with pytest.raises(fx.EffectsError):
        fx.validate_spec({"text": [{"text": "x", "style": "wobble"}]})
    with pytest.raises(fx.EffectsError):
        fx.validate_spec({"lut": {"path": "../../../etc/x.cube"}})
    ok = fx.validate_spec({"transitions": {"type": "dissolve", "duration": 0.5}}, 3)
    assert len(ok["transitions"]) == 2


def test_lut_files_valid():
    cubes = sorted(fx.LUT_DIR.glob("*.cube"))
    assert 4 <= len(cubes) <= 6
    for c in cubes:
        size, rows = fx.read_cube(c)
        assert size in (17, 33) and len(rows) == size ** 3
        assert c.stat().st_size < 1_000_000
        assert fx.validate_lut_path(c.name) == c.resolve()


def test_lut_path_rejects_outside(tmp_path):
    outside = tmp_path / "x.cube"
    fx.write_cube(outside, lambda r, g, b: (r, g, b), 2)
    with pytest.raises(fx.EffectsError):
        fx.validate_lut_path(outside)


# ---------------------------------------------------------------- real renders

@needs_ffmpeg
def test_render_grade_and_lut(tmp_path):
    src = make_clip(tmp_path / "a.mp4", 2.0)
    out = tmp_path / "graded.mp4"
    info = fx.apply_effects(src, out, {
        "grade": {"preset": "teal_orange", "intensity": 0.7},
        "lut": {"path": "teal_orange.cube", "intensity": 1.0},
        "vignette": {"strength": 0.5}, "grain": {"strength": 0.2}, "letterbox": True,
    })
    assert info["has_audio"] and abs(info["duration"] - 2.0) < 0.2
    assert (info["width"], info["height"]) == (320, 180)


@needs_ffmpeg
def test_render_two_clip_transition(tmp_path):
    a = make_clip(tmp_path / "a.mp4", 2.0)
    b = make_clip(tmp_path / "b.mp4", 2.0, src="smptebars", freq=660)
    out = tmp_path / "x.mp4"
    info = fx.apply_effects([a, b], out, {"transitions": {"type": "smoothleft", "duration": 0.5}})
    assert abs(info["duration"] - 3.5) < 0.2 and info["has_audio"]


@needs_ffmpeg
def test_render_animated_telugu_text(tmp_path):
    src = make_clip(tmp_path / "a.mp4", 3.0, audio=False)
    out = tmp_path / "t.mp4"
    info = fx.apply_effects(src, out, {
        "text": [
            {"text": "నమస్కారం", "style": "typewriter", "start": 0, "duration": 1.5},
            {"text": "తెలుగు వార్తలు", "subtitle": "It's 100%: live", "style": "lower_third",
             "start": 1.0, "duration": 2.0, "size": 18},
            {"text": "Title: 'quoted'", "style": "slide", "start": 0.2, "duration": 2.5},
        ],
        "ken_burns": {"zoom": 1.2},
        "speed_ramp": [{"start": 1.0, "end": 2.0, "speed": 2.0}],
    })
    assert not info["has_audio"] and abs(info["duration"] - 2.5) < 0.2

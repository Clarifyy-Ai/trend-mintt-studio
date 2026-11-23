import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tmi import audio_mix
from tmi.errors import RenderError

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                                reason="ffmpeg/ffprobe required")


def _ff(*args):
    subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args], check=True)


@pytest.fixture
def media(tmp_path):
    nar = tmp_path / "nar.wav"
    # speech (440 Hz) during [0,2) and [4,6), silence otherwise; 8 s total
    _ff("-f", "lavfi", "-i", "aevalsrc='0.5*sin(2*PI*440*t)*lt(mod(t,4),2)':s=48000:d=8", nar)
    mus = tmp_path / "music.wav"
    _ff("-f", "lavfi", "-i", "anoisesrc=d=3:c=pink:a=0.5:r=48000", mus)
    sfx = tmp_path / "sfx.wav"
    _ff("-f", "lavfi", "-i", "sine=f=3000:d=0.3:r=48000", sfx)
    return tmp_path, nar, mus, sfx


def _rms_db(path, start, end, highpass=None, lowpass=None):
    chain = f"atrim={start}:{end}"
    if highpass:
        chain += f",highpass=f={highpass},highpass=f={highpass},highpass=f={highpass}"
    if lowpass:
        chain += f",lowpass=f={lowpass},lowpass=f={lowpass}"
    chain += ",astats=measure_perchannel=none"
    out = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", chain, "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    vals = re.findall(r"RMS level dB:\s*(-?[\d.]+|-inf)", out)
    return float(vals[-1]) if vals and vals[-1] != "-inf" else -200.0


def _dur(path):
    return float(json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_format", "-of", "json", str(path)],
                                           capture_output=True, text=True).stdout)["format"]["duration"])


@pytest.mark.parametrize("sidechain", [True, False])
def test_music_ducked_under_speech_and_loudness(media, sidechain):
    tmp, nar, mus, _ = media
    out = tmp / f"mix_{sidechain}.wav"
    rep = audio_mix.mix_with_music(nar, mus, out, music_license="own", fade_in=0, fade_out=0,
                                   use_sidechain=sidechain)
    # isolate the noise bed above the 440 Hz tone
    speech = _rms_db(out, 4.5, 5.8, highpass=4000)
    gap = _rms_db(out, 2.7, 3.8, highpass=4000)
    assert gap - speech > 6, (speech, gap)
    loud = rep["loudness"]
    assert abs(loud["integrated_lufs"] - -14) <= 1.0
    assert loud["true_peak_dbtp"] <= -1.0
    side = json.loads(Path(rep["sidecar"]).read_text(encoding="utf-8"))
    assert side["music_license"] == "own"


def test_music_looped_and_trimmed_to_narration(media):
    tmp, nar, mus, _ = media
    out = tmp / "mix.m4a"
    audio_mix.mix_with_music(nar, mus, out, music_license="royalty-free: test")
    assert abs(_dur(out) - 8.0) < 0.15
    # 3 s music: looped version still has music in the 6.6-7.6 gap, non-looped is silent there
    looped, single = tmp / "looped.wav", tmp / "single.wav"
    audio_mix.mix_with_music(nar, mus, looped, music_license="own", fade_out=0)
    audio_mix.mix_with_music(nar, mus, single, music_license="own", fade_out=0, loop_music=False)
    assert _rms_db(looped, 6.6, 7.6, highpass=4000) - _rms_db(single, 6.6, 7.6, highpass=4000) > 20
    # trim: long music trimmed to narration length
    long_mus = tmp / "long.wav"
    _ff("-f", "lavfi", "-i", "anoisesrc=d=20:r=48000", long_mus)
    out2 = tmp / "mix2.wav"
    audio_mix.mix_with_music(nar, long_mus, out2, music_license="own", loop_music=False)
    assert abs(_dur(out2) - 8.0) < 0.1


def test_sfx_placement(media):
    tmp, nar, mus, sfx = media
    out = tmp / "sfx_mix.wav"
    audio_mix.mix_with_music(nar, mus, out, music_license="own", music_gain_db=-60,
                             sfx=[(sfx, 2.5, 0.0)], fade_in=0, fade_out=0)
    at = _rms_db(out, 2.55, 2.75, highpass=2500, lowpass=3500)
    before = _rms_db(out, 2.05, 2.4, highpass=2500, lowpass=3500)
    assert at - before > 20, (at, before)


def test_license_required(media):
    tmp, nar, mus, _ = media
    with pytest.raises(RenderError, match="music_license"):
        audio_mix.mix_with_music(nar, mus, tmp / "x.wav", music_license="  ")
    assert not (tmp / "x.wav").exists()


def test_music_validation(media, tmp_path):
    tmp, nar, _, _ = media
    with pytest.raises(RenderError, match="missing"):
        audio_mix.mix_with_music(nar, tmp / "nope.mp3", tmp / "x.wav", music_license="own")
    vid_only = tmp / "noaudio.mp4"
    _ff("-f", "lavfi", "-i", "color=c=black:s=64x64:d=1", "-c:v", "libx264", vid_only)
    with pytest.raises(RenderError, match="no audio stream"):
        audio_mix.mix_with_music(nar, vid_only, tmp / "x.wav", music_license="own")


def test_verify_loudness_fails_clearly():
    with pytest.raises(RenderError, match="integrated loudness"):
        audio_mix.verify_loudness({"integrated_lufs": -20.0, "true_peak_dbtp": -2.0})
    with pytest.raises(RenderError, match="true peak"):
        audio_mix.verify_loudness({"integrated_lufs": -14.0, "true_peak_dbtp": -0.5})


def test_replace_audio_in_video_keeps_video(media):
    tmp, nar, mus, _ = media
    mixed = tmp / "mixed.m4a"
    audio_mix.mix_with_music(nar, mus, mixed, music_license="own")
    vid = tmp / "v.mp4"
    _ff("-f", "lavfi", "-i", "testsrc=s=128x72:d=8:r=25", "-f", "lavfi", "-i", "sine=d=8",
        "-c:v", "libx264", "-c:a", "aac", "-shortest", vid)
    out = tmp / "out.mp4"
    rep = audio_mix.replace_audio_in_video(vid, mixed, out)
    assert sorted(rep["streams"]) == ["audio", "video"]
    probe = lambda p: json.loads(subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json", str(p)],
        capture_output=True, text=True).stdout)["streams"][0]
    a, b = probe(vid), probe(out)
    assert (a["codec_name"], a["width"], a["nb_frames"]) == (b["codec_name"], b["width"], b["nb_frames"])

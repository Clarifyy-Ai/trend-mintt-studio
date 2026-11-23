import json
import os
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from tmi import encoders as E

ENCODERS_OUT = b"""Encoders:
 V..... = Video
 ------
 V....D libx264              libx264 H.264
 V....D h264_nvenc           NVIDIA NVENC
 V....D h264_amf             AMD AMF
 V....D libx265              libx265 HEVC
 V....D hevc_nvenc           NVIDIA NVENC hevc
 A....D aac                  AAC
"""


def fake_runner(working):
    calls = []

    def run(cmd, timeout=30):
        calls.append(cmd)
        if "-version" in cmd:
            return SimpleNamespace(returncode=0, stdout=b"ffmpeg version 7.1-test\n", stderr=b"")
        if "-encoders" in cmd:
            return SimpleNamespace(returncode=0, stdout=ENCODERS_OUT, stderr=b"")
        name = cmd[cmd.index("-c:v") + 1]
        ok = name in working and not ("p010le" in cmd and name == "h264_nvenc")
        return SimpleNamespace(returncode=0 if ok else 1, stdout=b"", stderr=b"")
    run.calls = calls
    return run


def test_detect_filters_by_real_test_encode_and_caches(tmp_path):
    run = fake_runner({"libx264", "libx265", "hevc_nvenc"})  # h264_nvenc/amf listed but broken
    result = E.detect_encoders(tmp_path, runner=run)
    assert result["available"]["h264"] == ["libx264"]
    assert result["available"]["hevc"] == ["hevc_nvenc", "libx265"]
    assert "hevc_nvenc" in result["ten_bit"] and "libx265" in result["ten_bit"]
    cached = json.loads((tmp_path / "encoders.json").read_text())
    assert cached["ffmpeg_version"] == "ffmpeg version 7.1-test"
    n = len(run.calls)
    E.detect_encoders(tmp_path, runner=run)
    assert len(run.calls) == n + 1  # only the version probe
    E.detect_encoders(tmp_path, runner=run, refresh=True)
    assert len(run.calls) > n + 2


CPU_ONLY = {"available": {"h264": ["libx264"], "hevc": ["libx265"]}, "ten_bit": ["libx265"]}
ALL = {"available": {"h264": ["h264_nvenc", "h264_qsv", "h264_amf", "libx264"],
                     "hevc": ["hevc_nvenc", "hevc_qsv", "hevc_amf", "libx265"]},
       "ten_bit": ["hevc_nvenc", "hevc_qsv", "hevc_amf", "libx265"]}


def test_cpu_default_identical_to_historic():
    hist = ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p"]
    assert E.encoder_args("youtube_1080p", detected=CPU_ONLY) == hist
    assert E.encoder_args("youtube_1080p", prefer_gpu=False, detected=ALL) == hist
    assert E.encoder_args("shorts_1080x1920", detected=CPU_ONLY) == hist


@pytest.mark.parametrize("enc,expect", [
    ("h264_nvenc", ["-cq", "19", "-preset", "p5"]),
    ("h264_qsv", ["-global_quality", "20"]),
    ("h264_amf", ["-qp_i", "20", "-qp_p", "20"]),
])
def test_gpu_h264_args(enc, expect):
    det = {"available": {"h264": [enc, "libx264"], "hevc": ["libx265"]}, "ten_bit": []}
    args = E.encoder_args("youtube_1080p", prefer_gpu=True, detected=det)
    assert args[args.index("-c:v") + 1] == enc
    for a, b in zip(expect[::2], expect[1::2]):
        assert args[args.index(a) + 1] == b


def test_4k_prefers_hevc_10bit():
    args = E.encoder_args("4k", prefer_gpu=True, detected=ALL)
    assert args[1] == "hevc_nvenc" and "main10" in args
    cpu = E.encoder_args("4k", prefer_gpu=False, detected=CPU_ONLY)
    assert cpu[1] == "libx265" and "yuv420p10le" in cpu


def test_hdr10_x265_args():
    args = E.encoder_args("hdr10", prefer_gpu=False, detected=CPU_ONLY)
    params = args[args.index("-x265-params") + 1]
    assert "master-display=" in params and "max-cll=1000,400" in params
    assert "transfer=smpte2084" in params
    for flag, val in [("-color_primaries", "bt2020"), ("-color_trc", "smpte2084"),
                      ("-colorspace", "bt2020nc"), ("-pix_fmt", "yuv420p10le")]:
        assert args[args.index(flag) + 1] == val


def test_hdr10_unsupported_encoder_errors():
    with pytest.raises(E.EncoderError):
        E.encoder_args("hdr10", encoder="hevc_amf")
    with pytest.raises(E.EncoderError):
        E.encoder_args("hdr10", prefer_gpu=False,
                       detected={"available": {"hevc": ["libx265"]}, "ten_bit": []})
    # Only QSV available on GPU -> picks libx265 for HDR rather than faking it.
    det = {"available": {"hevc": ["hevc_qsv", "libx265"]}, "ten_bit": ["hevc_qsv", "libx265"]}
    assert E.encoder_args("hdr10", prefer_gpu=True, detected=det)[1] == "libx265"


def test_fallback_to_cpu_on_gpu_failure():
    seen = []

    def execute(cmd):
        seen.append(cmd)
        if "h264_nvenc" in cmd:
            raise RuntimeError("nvenc: out of memory")

    used = E.run_with_fallback(lambda a: ["ffmpeg", *a, "out.mp4"], "youtube_1080p", execute,
                               prefer_gpu=True, detected=ALL)
    assert used[1] == "libx264" and len(seen) == 2


def test_cpu_failure_not_retried():
    def execute(cmd):
        raise RuntimeError("boom")
    with pytest.raises(RuntimeError):
        E.run_with_fallback(lambda a: a, "youtube_1080p", execute, prefer_gpu=False)


def test_validate_profile_output_mocked():
    def run(cmd, timeout=30):
        data = {"streams": [{"width": 3840, "height": 2160, "pix_fmt": "yuv420p",
                             "color_transfer": "bt709", "color_primaries": "bt709"}]}
        return SimpleNamespace(returncode=0, stdout=json.dumps(data).encode())
    assert E.validate_profile_output("x", "4k", runner=run)["ok"]
    bad = E.validate_profile_output("x", "hdr10", runner=run)
    assert not bad["ok"] and len(bad["errors"]) == 3


needs_ffmpeg = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg missing")


def _encode(tmp_path, profile, name):
    out = tmp_path / name
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
           "testsrc=size=3840x2160:rate=10:duration=0.5",
           *E.encoder_args(profile, prefer_gpu=False, detected=CPU_ONLY)]
    cmd[cmd.index("medium")] = "ultrafast"
    subprocess.run([*cmd, str(out)], check=True, capture_output=True, timeout=180)
    return out


@needs_ffmpeg
def test_real_cpu_4k_encode(tmp_path):
    out = _encode(tmp_path, "4k", "4k.mp4")
    assert E.validate_profile_output(out, "4k")["ok"]


@needs_ffmpeg
def test_real_cpu_hdr10_encode(tmp_path):
    out = _encode(tmp_path, "hdr10", "hdr.mp4")
    report = E.validate_profile_output(out, "hdr10")
    assert report["ok"], report


@pytest.mark.skipif(os.environ.get("TMI_TEST_GPU") != "1", reason="GPU tests opt-in (TMI_TEST_GPU=1)")
def test_real_gpu_detection(tmp_path):
    result = E.detect_encoders(tmp_path, refresh=True)
    assert result["available"]["h264"]

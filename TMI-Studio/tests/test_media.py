import json

import pytest

from tmi.errors import RenderError
from tmi.media import (
    AudioMastering,
    SubtitleCue,
    atomic_output_path,
    narration_cues_from_alignment,
    parse_loudnorm_json,
    raqm_available,
    require_raqm,
    validate_media_probe,
    write_ass,
    write_srt,
)


def test_episode_001_audio_mastering_contract():
    config = AudioMastering()
    assert "atempo=1.05" in config.filter()
    assert "I=-14.0" in config.filter()
    assert "TP=-1.5" in config.filter()


def test_telugu_subtitle_files_and_vertical_safe_zone(tmp_path):
    cues = [SubtitleCue(0, 1.234, "జగన్నాథ ఆలయం")]
    srt = tmp_path / "subtitles.te.srt"
    ass = tmp_path / "subtitles.te.ass"
    write_srt(cues, srt)
    write_ass(cues, ass, vertical=True)
    assert "00:00:00,000 --> 00:00:01,234" in srt.read_text(encoding="utf-8-sig")
    text = ass.read_text(encoding="utf-8-sig")
    assert "PlayResX: 1080" in text and "PlayResY: 1920" in text
    assert ",70,135,520,1" in text
    assert "Noto Sans Telugu" in text


def test_only_provider_alignment_is_exact():
    cues = narration_cues_from_alignment([
        {"start_s": 1, "end_s": 2, "text": "మిస్టరీ", "timing_kind": "provider_word"}
    ])
    assert cues[0].text == "మిస్టరీ"
    with pytest.raises(ValueError):
        narration_cues_from_alignment([
            {"start_s": 1, "end_s": 2, "text": "guess", "timing_kind": "estimated"}
        ])


def test_loudnorm_parser_and_probe_validation(tmp_path):
    stderr = "noise\n" + json.dumps({"input_i": "-18.2", "input_tp": "-2.1"})
    assert parse_loudnorm_json(stderr) == {"integrated_lufs": -18.2, "true_peak_dbtp": -2.1}
    validate_media_probe(
        {"video_codec": "h264", "width": 1920, "height": 1080, "has_audio": True, "duration": 2},
        width=1920,
        height=1080,
    )
    with pytest.raises(RenderError):
        validate_media_probe(
            {"video_codec": "h264", "width": 1280, "height": 720, "has_audio": True, "duration": 2},
            width=1920,
            height=1080,
        )
    assert atomic_output_path(tmp_path / "final.mp4").name == "final.rendering.mp4"


def test_raqm_check_fails_closed_when_build_lacks_it(tmp_path):
    font = tmp_path / "font.ttf"
    font.write_bytes(b"not a font")
    with pytest.raises(RenderError):
        require_raqm(font)

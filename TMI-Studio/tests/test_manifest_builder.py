from PIL import Image
import pytest
import wave

from tmi.manifest_builder import ManifestBuilder
from tmi.reviewed_workflow import _production_inputs
from tmi.util import read_json, write_json
from pipeline.scenes.stage import Scene


def supplied(root):
    write_json(root / "owner_input.json", {
        "title": "Test documentary",
        "sources": [{"source_id": "SRC1"}],
        "licence_ids": ["LIC1"],
        "scenes": [{"scene_id": "S1", "duration_s": 5, "visual_class": "PUBLIC_DOMAIN_ASSET",
                    "source_refs": ["SRC1"], "licence_refs": ["LIC1"]},
                   {"scene_id": "S2", "duration_s": 5, "visual_class": "PUBLIC_DOMAIN_ASSET",
                    "source_refs": ["SRC1"], "licence_refs": ["LIC1"]}],
    })


def test_imports_ordered_licensed_stills_and_audio(tmp_path):
    supplied(tmp_path)
    image = tmp_path.parent / "source.png"
    Image.new("RGB", (128, 72), "green").save(image)
    audio = tmp_path.parent / "voice.wav"
    with wave.open(str(audio), "wb") as voice:
        voice.setnchannels(1)
        voice.setsampwidth(2)
        voice.setframerate(8000)
        voice.writeframes(b"\x00\x00" * 80)
    builder = ManifestBuilder(tmp_path)
    builder.set_shot("S2", image, "SRC1", "LIC1", "CC0")
    builder.set_shot("S1", image, "SRC1", "LIC1", "CC0")
    builder.set_narration(audio, "Owner narration", "Owner licensed")
    draft_dir = tmp_path / "drafts" / "voice"
    draft_dir.mkdir(parents=True)
    draft_audio = draft_dir / "narration.wav"
    draft_audio.write_bytes(audio.read_bytes())
    write_json(draft_dir / "draft_status.json", {"playback_speed": 1.05})
    builder.set_narration(draft_audio, "ElevenLabs draft", "Owner licensed")
    assert read_json(builder.path)["narration"]["pre_mastered"] is True
    with pytest.raises(ValueError, match="Confirm"):
        builder.set_subtitles([{"start_s": 0, "end_s": 2, "text": "తెలుగు"}], provider_alignment_confirmed=False)
    builder.set_subtitles([{"start_s": 0, "end_s": 2, "text": "తెలుగు"}], provider_alignment_confirmed=True)
    manifest = read_json(builder.path)
    assert [row["scene_id"] for row in manifest["shots"]] == ["S1", "S2"]
    assert all((tmp_path / row["image"]).is_file() for row in manifest["shots"])
    assert (tmp_path / manifest["narration"]["file"]).is_file()
    assert builder.status()["ready_for_review"] is False  # Shorts are still missing.
    write_json(tmp_path / "production_plan.json", {"shorts_target": 0})
    planned = ManifestBuilder(tmp_path)
    assert planned.status()["required_short_count"] == 0
    assert planned.status()["ready_for_review"] is True
    scenes = [Scene(scene_id, "intro", i * 5, 5, "", "", "", "", "", "", "", "", "", "cut", ("SRC1",), ("LIC1",), "", "PUBLIC_DOMAIN_ASSET") for i, scene_id in enumerate(("S1", "S2"))]
    handoff = _production_inputs(tmp_path, manifest, scenes, {"SRC1"}, {"LIC1"})
    assert len(handoff.shots) == 2


def test_rejects_unknown_provenance_and_bad_image(tmp_path):
    supplied(tmp_path)
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not an image")
    builder = ManifestBuilder(tmp_path)
    with pytest.raises(ValueError, match="Unknown reviewed source"):
        builder.set_shot("S1", bad, "WRONG", "LIC1", "CC0")
    with pytest.raises(ValueError, match="Image file could not be decoded"):
        builder.set_shot("S1", bad, "SRC1", "LIC1", "CC0")
    assert not builder.path.exists()


def test_short_requires_context_and_timing(tmp_path):
    supplied(tmp_path)
    builder = ManifestBuilder(tmp_path)
    with pytest.raises(ValueError, match="checked context"):
        builder.add_short(title="Story", start_s=0, duration_s=30, context_checked=False)
    assert builder.status()["short_count"] == 0

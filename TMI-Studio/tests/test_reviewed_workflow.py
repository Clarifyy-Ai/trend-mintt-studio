import json

from tmi.pipeline import episode_paths, run_episode
from tmi.studio import Studio
from tmi.reviewed_workflow import _production_inputs
from pipeline.scenes.stage import Scene
import pytest


def test_new_topic_waits_for_real_sources_and_never_spends(tmp_path):
    desk = Studio.open(data_path=tmp_path, env_file=tmp_path / "missing.env", use_process_env=False)
    try:
        result = run_episode(desk, "konark", topic="Konark Sun Temple", mode="mock")
        root = episode_paths(tmp_path, "konark")["root"]
        assert result["stage"] == "research"
        assert (root / "source_register.csv").exists()
        assert (root / "evidence_ledger.csv").exists()
        assert json.loads((root / "episode.json").read_text(encoding="utf-8"))["publish_ready"] is False
        assert desk.db.spent_usd() == 0
        assert not (root / "renders" / "long.mp4").exists()
    finally:
        desk.close()


def test_unreviewed_source_cannot_pass_research_checkpoint(tmp_path):
    desk = Studio.open(data_path=tmp_path, env_file=tmp_path / "missing.env", use_process_env=False)
    try:
        root = episode_paths(tmp_path, "konark")["root"]
        root.mkdir(parents=True)
        (root / "owner_input.json").write_text(json.dumps({
            "sources": [{"source_id": "S1", "title": "Example", "organisation": "Archive", "url": "https://example.org/one", "accessed_at": "2026-11-20", "source_type": "primary", "retrieved": True, "reviewed": False, "verified": False}],
            "claims": [{"claim_id": "C1", "text": "A claim awaiting review", "label": "UNCONFIRMED CLAIM", "source_ids": ["S1"], "resolved": False}],
        }), encoding="utf-8")
        result = run_episode(desk, "konark", topic="Konark Sun Temple", mode="mock")
        assert result["stage"] == "research"
        assert "reviewed source target" in result["reason"]
        desk.gate.grant_content("konark", "research", "Owner requested a probe")
        assert run_episode(desk, "konark", mode="mock")["stage"] == "research"
    finally:
        desk.close()


def test_media_handoff_requires_complete_provenance_and_exact_timing(tmp_path):
    image = tmp_path / "still.png"
    image.write_bytes(b"local media")
    narration = tmp_path / "narration.wav"
    narration.write_bytes(b"local narration")
    scene = Scene("S1", "intro", 0, 5, "", "", "", "", "", "", "", "", "", "cut", ("SRC1",), ("LIC1",), "", "PUBLIC_DOMAIN_ASSET")
    manifest = {
        "shots": [{"scene_id": "S1", "image": "still.png", "source_id": "SRC1", "licence_id": "LIC1", "licence": "CC0", "asset_type": "PUBLIC_DOMAIN_ASSET"}],
        "narration": {"file": "narration.wav", "source": "owner recording", "licence": "owner"},
        "timing_kind": "estimate_not_provider_alignment", "subtitle_cues": [], "shorts": [], "title": "Test",
    }
    with pytest.raises(ValueError, match="provider-aligned"):
        _production_inputs(tmp_path, manifest, [scene], {"SRC1"}, {"LIC1"})
    manifest["timing_kind"] = "provider_alignment"
    handoff = _production_inputs(tmp_path, manifest, [scene], {"SRC1"}, {"LIC1"})
    assert handoff.shots[0].licence == "CC0"
    voice = tmp_path / "drafts" / "voice"
    voice.mkdir(parents=True)
    (voice / "narration.wav").write_bytes(b"mastered draft")
    (voice / "draft_status.json").write_text(json.dumps({"playback_speed": 1.05}), encoding="utf-8")
    manifest["narration"]["file"] = "drafts/voice/narration.wav"
    assert _production_inputs(tmp_path, manifest, [scene], {"SRC1"}, {"LIC1"}).narration_pre_mastered
    manifest["shots"][0]["source_id"] = "UNKNOWN"
    with pytest.raises(ValueError, match="unknown source"):
        _production_inputs(tmp_path, manifest, [scene], {"SRC1"}, {"LIC1"})

"""A chat-created plan reports evidence-based blockers without fabricating work."""

import pytest

from tmi.live_script import grant_source_review
from tmi.production_plan import create_documentary_plan, inspect_documentary_plan
from tmi.studio import Studio
from tmi.util import read_json, write_json


def test_new_plan_persists_intent_and_reports_real_blockers(tmp_path):
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False)
    try:
        status = create_documentary_plan(studio, "Bermuda Triangle", duration_s=600, shorts_target=3)
        episode_id = status["episode_id"]
        root = tmp_path / "data" / "episodes" / episode_id
        assert read_json(root / "production_plan.json")["topic"] == "Bermuda Triangle"
        assert read_json(root / "production_checkpoints.json")["episode_id"] == episode_id
        assert [(stage["name"], stage["status"]) for stage in status["stages"][:3]] == [
            ("project", "complete"), ("research", "blocked"), ("script", "blocked")]
        assert "source" in status["next_action"].lower()
        assert status["limitations"] == []
        assert status["publish_ready"] is False
        assert status["ready_for_render"] is False
        assert not (root / "research.json").exists()
        assert not (root / "production_manifest.json").exists()
        assert studio.db.spent_usd() == 0
    finally:
        studio.close()


def test_plan_reloads_and_refuses_conflicting_episode_id(tmp_path):
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False)
    try:
        first = create_documentary_plan(studio, "Ancient maps", episode_id="ep-002", shorts_target=5)
        again = create_documentary_plan(studio, "Ancient maps", episode_id="ep-002", shorts_target=5)
        assert first["plan_path"] == again["plan_path"]
        assert inspect_documentary_plan(studio, "ep-002")["episode_id"] == "ep-002"
        with pytest.raises(ValueError, match="another topic"):
            create_documentary_plan(studio, "Different topic", episode_id="ep-002")
        with pytest.raises(ValueError, match="different production plan"):
            create_documentary_plan(studio, "Ancient maps", episode_id="ep-002", shorts_target=3)
    finally:
        studio.close()


def test_checkpoints_advance_only_after_exact_source_review(tmp_path):
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False)
    try:
        created = create_documentary_plan(studio, "Historical records", episode_id="ep-003", shorts_target=5)
        root = tmp_path / "data" / "episodes" / created["episode_id"]
        write_json(root / "research.json", {"candidate_only": True, "results": [{"url": "https://example.org/lead"}]})
        assert inspect_documentary_plan(studio, "ep-003")["stages"][1]["status"] == "needs_review"
        write_json(root / "owner_input.json", {
            "sources": [{"source_id": "S1", "title": "Record", "organisation": "Archive",
                         "url": "https://example.org/record", "accessed_at": "2026-11-21",
                         "source_type": "web", "passage": "The record describes an event.",
                         "retrieved": True, "reviewed": True, "verified": False}],
            "claims": [{"claim_id": "C1", "text": "The record describes an event.",
                        "label": "HISTORICAL ACCOUNT", "source_ids": ["S1"], "resolved": True}],
        })
        assert inspect_documentary_plan(studio, "ep-003")["stages"][1]["status"] != "complete"
        grant_source_review(studio, "ep-003")
        reviewed = inspect_documentary_plan(studio, "ep-003")
        assert reviewed["stages"][1]["status"] == "complete"
        assert reviewed["stages"][2]["status"] == "blocked"
        payload = read_json(root / "owner_input.json")
        payload["sources"][0]["passage"] = "Changed passage"
        write_json(root / "owner_input.json", payload)
        assert inspect_documentary_plan(studio, "ep-003")["stages"][1]["status"] != "complete"
    finally:
        studio.close()

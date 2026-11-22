"""Chat may prepare one safe next step, but cannot spend or skip review."""

import pytest

from tmi.agent_runtime import dispatch
from tmi.production_plan import create_documentary_plan
from tmi.studio import Studio
from tmi.util import write_json


def test_advance_needs_research_connection_without_faking_sources(tmp_path):
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
                         environ={"TAVILY_API_KEY": "fake-key"})
    try:
        agent = studio.active_agent()
        create_documentary_plan(studio, "Archived cities", episode_id="cities", shorts_target=3)
        studio.db.set_conversation_project(agent["id"], "cities")
        result = dispatch(studio, agent, "advance_documentary", {})
        assert result["status"] == "needs_configuration"
        assert result["stage"] == "research"
        assert result["network_request_sent"] is False
        assert "Enable live" in result["next_action"]
        assert studio.db.spent_usd() == 0
        assert studio.db.approvals(episode_id="cities") == []
    finally:
        studio.close()


def test_reviewed_render_job_requires_real_readiness_and_render_grant(tmp_path, monkeypatch):
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False)
    try:
        agent = studio.active_agent()["id"]
        create_documentary_plan(studio, "A lost city", episode_id="city", shorts_target=3)
        with pytest.raises(ValueError, match="Reviewed assets"):
            studio.enqueue_reviewed_episode("city", agent_id=agent)
        studio.gate.grant_content("city", "render", "Owner reviewed render inputs")
        with pytest.raises(ValueError, match="Reviewed assets"):
            studio.enqueue_reviewed_episode("city", agent_id=agent)
        # Test queue wiring after the readiness gate; media validation itself is
        # covered by the reviewed workflow tests, not replaced by this stub.
        monkeypatch.setattr("tmi.production_plan.inspect_documentary_plan",
                            lambda *_: {"ready_for_render": True})
        job_id = studio.enqueue_reviewed_episode("city", agent_id=agent)
        again = studio.enqueue_reviewed_episode("city", agent_id=agent)
        assert again == job_id
        job = studio.db.get_job(job_id)
        assert job["kind"] == "reviewed_episode"
        assert job["payload"]["conversation_id"] == studio.db.active_conversation_id(agent)
        assert job["status"] == "queued"
    finally:
        studio.close()


def test_advance_requests_one_search_approval_and_stops_at_review(tmp_path):
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
                         environ={"TMI_PROVIDER_MODE": "live", "TMI_ALLOW_LIVE_RUN": "1",
                                  "TAVILY_API_KEY": "fake-key"})
    try:
        agent = studio.active_agent()
        create_documentary_plan(studio, "Ancient maps", episode_id="maps", shorts_target=3)
        studio.db.set_conversation_project(agent["id"], "maps")
        first = dispatch(studio, agent, "advance_documentary", {})
        second = dispatch(studio, agent, "advance_documentary", {})
        assert first["status"] == "awaiting_owner_approval"
        assert second["approval_id"] == first["approval_id"]
        assert len(studio.db.approvals(episode_id="maps")) == 1
        assert first["network_request_sent"] is False
        assert studio.db.spent_usd() == 0
        studio.gate.grant(first["approval_id"])
        granted = dispatch(studio, agent, "advance_documentary", {})
        assert granted["status"] == "awaiting_approved_job"
        assert granted["approval_id"] == first["approval_id"]
        assert len(studio.db.approvals(episode_id="maps")) == 1
        write_json(tmp_path / "data" / "episodes" / "maps" / "research.json",
                   {"candidate_only": True, "results": [{"url": "https://example.org/lead"}]})
        review = dispatch(studio, agent, "advance_documentary", {})
        assert review["status"] == "needs_owner_review"
        assert review["stage"] == "research"
        assert len(studio.db.approvals(episode_id="maps")) == 1
    finally:
        studio.close()

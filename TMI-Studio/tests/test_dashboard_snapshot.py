"""Dashboard totals must be derived from saved data, not display placeholders."""

from tmi.gui import dashboard_snapshot
from tmi.pipeline import create_episode
from tmi.studio import Studio


def test_dashboard_snapshot_tracks_projects_jobs_approvals_and_spend(tmp_path):
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False)
    try:
        empty = dashboard_snapshot(studio)
        assert empty["project_count"] == 0
        assert empty["running_count"] == 0
        assert empty["pending_count"] == 0

        create_episode(studio, "episode-a", "Test topic")
        studio.db.enqueue_job(lane="production", kind="episode", payload={"episode_id": "episode-a"})
        studio.db.request_approval(kind="spend", provider="openai", operation="chat",
                                   amount_usd=0.1, episode_id="episode-a")
        state = dashboard_snapshot(studio)
        assert state["project_count"] == 1
        assert state["active_count"] == 1
        assert state["ready_count"] == 0
        assert state["projects"][0]["topic"] == "Test topic"
        assert state["running_count"] == 1
        assert state["pending_count"] == 1
        assert state["spent_inr"] == 0
    finally:
        studio.close()

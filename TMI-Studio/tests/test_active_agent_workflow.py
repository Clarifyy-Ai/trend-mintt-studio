from tmi.agents import update_agent
from tmi.pipeline import load_episode
from tmi.studio import Studio


def test_active_agent_persists_and_owns_queued_episode(tmp_path):
    desk = Studio.open(data_path=tmp_path, env_file=tmp_path / "missing.env", use_process_env=False)
    try:
        producer = desk.db.agents()[0]
        research = desk.db.agents()[1]
        desk.select_agent(research["id"])
        update_agent(desk.db, research["id"], enabled_tools="create,produce,review,resume,status")
        created = desk.chat_now(research["id"], "/create ep42 | Konark Sun Temple")
        assert "Created ep42" in created["reply"]
        assert load_episode(desk, "ep42")["producer_agent_id"] == research["id"]
        queued = desk.chat_now(research["id"], "/produce ep42")
        assert "Queued production job" in queued["reply"]
        assert desk.db.jobs()[0]["payload"]["agent_id"] == research["id"]
        review = desk.chat_now(research["id"], "/review ep42")
        assert '"publish_ready": false' in review["reply"]
        assert producer["id"] != desk.active_agent()["id"]
    finally:
        desk.close()
    again = Studio.open(data_path=tmp_path, env_file=tmp_path / "missing.env", use_process_env=False)
    try:
        assert again.active_agent()["id"] == research["id"]
    finally:
        again.close()


def test_interrupted_job_is_not_silently_retried(tmp_path):
    desk = Studio.open(data_path=tmp_path, env_file=tmp_path / "missing.env", use_process_env=False)
    try:
        job_id = desk.db.enqueue_job(lane="production", kind="episode", payload={"episode_id": "ep"})
        assert desk.db.claim_job("production")["status"] == "running"
    finally:
        desk.close()
    again = Studio.open(data_path=tmp_path, env_file=tmp_path / "missing.env", use_process_env=False)
    try:
        assert again.db.get_job(job_id)["status"] == "interrupted"
    finally:
        again.close()

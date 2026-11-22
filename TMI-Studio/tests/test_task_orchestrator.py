"""A natural-language request queues only an executable verified local task."""

from pathlib import Path

from tmi.agent_runtime import dispatch
from tmi.input_manager import import_input
from tmi.pipeline import create_episode
from tmi.studio import Studio
from tmi.task_orchestrator import plan_instruction, submit_instruction


def _studio(tmp_path: Path) -> Studio:
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
                         transport=lambda *_: (_ for _ in ()).throw(AssertionError("No network expected")))
    create_episode(studio, "episode-a", "Local inspection")
    create_episode(studio, "episode-b", "Other project")
    return studio


def test_supported_instruction_runs_verified_local_job(tmp_path):
    studio = _studio(tmp_path)
    source = tmp_path / "source.md"
    source.write_text("Owner supplied notes", encoding="utf-8")
    try:
        item = import_input(studio, source, "episode-a")
        plan = plan_instruction(studio, "Please inspect these files", project_id="episode-a",
                                input_ids=[item["id"]])
        assert plan["status"] == "READY_TO_QUEUE"
        assert plan["estimated_api_cost_usd"] == 0
        assert plan["network_allowed"] is False
        studio.jobs.start()
        submission = submit_instruction(studio, "Validate these files", project_id="episode-a",
                                        input_ids=[item["id"]])
        assert submission["status"] == "QUEUED"
        job = studio.jobs.wait(submission["job_id"], timeout=30)
        assert job["status"] == "done"
        assert studio.db.universal_task(submission["task_id"])["status"] == "COMPLETED"
    finally:
        studio.close()


def test_compound_or_unsupported_instruction_never_silently_runs(tmp_path):
    studio = _studio(tmp_path)
    source = tmp_path / "source.txt"
    source.write_text("A real file", encoding="utf-8")
    try:
        item = import_input(studio, source, "episode-a")
        for request in ("Inspect this file and edit the video", "Open Chrome",
                        "Summarize this document"):
            result = submit_instruction(studio, request, project_id="episode-a",
                                        input_ids=[item["id"]])
            assert result["status"] == "UNAVAILABLE"
            assert "job_id" not in result
        assert studio.db.universal_tasks() == []
    finally:
        studio.close()


def test_selected_input_must_belong_to_project(tmp_path):
    studio = _studio(tmp_path)
    source = tmp_path / "source.json"
    source.write_text('{"a": 1}', encoding="utf-8")
    try:
        item = import_input(studio, source, "episode-b")
        result = submit_instruction(studio, "Check this file", project_id="episode-a",
                                    input_ids=[item["id"]])
        assert result["status"] == "BLOCKED"
        assert "job_id" not in result
        assert studio.db.universal_tasks() == []
    finally:
        studio.close()


def test_agent_tool_lists_and_queues_registered_input_with_job_visibility(tmp_path):
    studio = _studio(tmp_path)
    source = tmp_path / "source.txt"
    source.write_text("A local input", encoding="utf-8")
    try:
        item = import_input(studio, source, "episode-a")
        agent = studio.active_agent()
        listed = dispatch(studio, agent, "list_registered_inputs", {"project_id": "episode-a"})
        assert [row["id"] for row in listed["inputs"]] == [item["id"]]
        queued = dispatch(studio, agent, "inspect_registered_input", {
            "project_id": "episode-a", "input_id": item["id"],
            "instruction": "Inspect this file"})
        assert queued["status"] == "queued"
        status = dispatch(studio, agent, "get_job_status", {"job_id": queued["job_id"]})
        assert status["status"] == "queued"
        assert status["kind"] == "universal_inspection"
    finally:
        studio.close()


def test_agent_diagnostic_tool_accepts_only_registered_command_ids(tmp_path):
    studio = _studio(tmp_path)
    try:
        agent = studio.active_agent()
        catalog = dispatch(studio, agent, "list_local_diagnostics", {})
        assert "python_version" in {item["command_id"] for item in catalog["diagnostics"]}
        result = dispatch(studio, agent, "run_local_diagnostic", {"command_id": "python_version"})
        assert result["status"] == "VERIFIED_SUCCESS"
        assert result["verified"] is True
        rejected = dispatch(studio, agent, "run_local_diagnostic", {
            "command_id": "python -c print('unsafe')"})
        assert "error" in rejected
        assert len(studio.db.command_executions()) == 1
    finally:
        studio.close()

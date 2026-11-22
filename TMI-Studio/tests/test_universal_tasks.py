"""A local task completes only after persisted validation and output QC."""

import json
from pathlib import Path

import pytest

from tmi.input_manager import import_input
from tmi.pipeline import create_episode
from tmi.studio import Studio
from tmi.universal_tasks import (create_task, prepare_task, run_file_inspection,
                                 transition_task, validate_task)


def _studio(tmp_path):
    studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
                         transport=lambda *_: (_ for _ in ()).throw(AssertionError("No network expected")))
    create_episode(studio, "test-episode", "A reviewed local subject")
    return studio


def test_real_inspection_task_validates_and_delivers_report(tmp_path):
    source = tmp_path / "source.md"
    source.write_text("Owner-provided research notes; not independently verified.", encoding="utf-8")
    studio = _studio(tmp_path)
    try:
        item = import_input(studio, source, "test-episode")
        task = create_task(studio, project_id="test-episode", request="Inspect the attached notes",
                           input_ids=[item["id"]])
        with pytest.raises(ValueError, match="Invalid task transition"):
            transition_task(studio, task["id"], "COMPLETED", "Skip everything")
        validation = validate_task(studio, task["id"])
        assert validation["overall_status"] == "PASS"
        assert validation["results"][0]["target_id"] == item["id"]
        assert prepare_task(studio, task["id"])["status"] == "READY"
        result = run_file_inspection(studio, task["id"])
        assert result["status"] == "COMPLETED"
        assert result["contract"]["ready"]
        assert result["output"]["qc_status"] == "PASSED"
        output = Path(result["output"]["path"])
        assert output.is_file()
        report = json.loads(output.read_text(encoding="utf-8"))
        assert report["inputs"][0]["sha256"] == item["sha256"]
        assert studio.db.universal_task(task["id"])["status"] == "COMPLETED"
        assert studio.db.universal_task_events(task["id"])[-1]["next_status"] == "COMPLETED"
        assert source.read_text(encoding="utf-8").startswith("Owner-provided")
    finally:
        studio.close()


def test_missing_input_blocks_task_and_records_failure(tmp_path):
    studio = _studio(tmp_path)
    try:
        task = create_task(studio, project_id="test-episode", request="Inspect missing input",
                           input_ids=["abcdef123456"])
        validation = validate_task(studio, task["id"])
        assert validation["overall_status"] == "FAIL"
        assert validation["results"][0]["status"] == "FAIL"
        assert studio.db.universal_task(task["id"])["status"] == "BLOCKED"
        with pytest.raises(ValueError, match="must pass"):
            prepare_task(studio, task["id"])
    finally:
        studio.close()


def test_task_cannot_omit_mandatory_qc_report(tmp_path):
    studio = _studio(tmp_path)
    try:
        with pytest.raises(ValueError, match="requires a QC-passed inspection_report"):
            create_task(studio, project_id="test-episode", request="Bypass output QC",
                        input_ids=["abcdef123456"],
                        expected_outputs=[{"name": "other_report", "kind": "report",
                                           "required": False, "require_qc": False}])
    finally:
        studio.close()


def test_dependency_blocks_until_prior_task_completes(tmp_path):
    source = tmp_path / "note.txt"
    source.write_text("A local note", encoding="utf-8")
    studio = _studio(tmp_path)
    try:
        item = import_input(studio, source, "test-episode")
        first = create_task(studio, project_id="test-episode", request="First inspection",
                            input_ids=[item["id"]])
        second = create_task(studio, project_id="test-episode", request="Dependent inspection",
                             input_ids=[item["id"]], dependencies=[first["id"]])
        validate_task(studio, second["id"])
        assert prepare_task(studio, second["id"])["status"] == "BLOCKED"
        validate_task(studio, first["id"])
        prepare_task(studio, first["id"])
        assert run_file_inspection(studio, first["id"])["status"] == "COMPLETED"
        transition_task(studio, second["id"], "TASK_CLASSIFICATION", "Dependency completed")
        assert prepare_task(studio, second["id"])["status"] == "READY"
    finally:
        studio.close()


def test_inspection_runs_in_background_job_lane(tmp_path):
    source = tmp_path / "local.txt"
    source.write_text("A local owner-supplied file", encoding="utf-8")
    studio = _studio(tmp_path)
    try:
        item = import_input(studio, source, "test-episode")
        task = create_task(studio, project_id="test-episode", request="Inspect this file",
                           input_ids=[item["id"]])
        studio.jobs.start()
        job = studio.jobs.wait(studio.enqueue_universal_inspection(task["id"]), timeout=30)
        assert job["status"] == "done"
        assert json.loads(job["result"])["status"] == "COMPLETED"
        assert studio.db.universal_task(task["id"])["status"] == "COMPLETED"
    finally:
        studio.close()

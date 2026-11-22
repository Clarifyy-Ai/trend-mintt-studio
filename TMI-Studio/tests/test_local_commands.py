"""Real CLI diagnostics execute only registered read-only argv and preserve evidence."""

import os

import pytest

from tmi.local_commands import (available_diagnostics, list_command_executions,
                                run_diagnostic)
from tmi.pipeline import create_episode
from tmi.studio import Studio


def _studio(tmp_path):
    return Studio.open(project=tmp_path, data_path=tmp_path / "data",
                       use_process_env=False, transport=lambda *_: (_ for _ in ()).throw(
                           AssertionError("No network expected")))


def test_python_diagnostic_runs_and_is_persisted(tmp_path):
    studio = _studio(tmp_path)
    try:
        choices = available_diagnostics(studio)
        assert {row["command_id"] for row in choices} == {
            "python_version", "ffmpeg_version", "ffprobe_version", "git_version"}
        result = run_diagnostic(studio, "python_version")
        assert result["status"] == "VERIFIED_SUCCESS"
        assert result["verified"] is True
        assert result["exit_code"] == 0
        assert "Python" in result["stdout"] + result["stderr"]
        assert result["argv"][1:] == ["--version"]
        history = list_command_executions(studio)
        assert history[0]["id"] == result["id"]
        assert history[0]["verified"] is True
    finally:
        studio.close()


def test_arbitrary_commands_and_unsafe_project_ids_are_rejected(tmp_path):
    studio = _studio(tmp_path)
    try:
        with pytest.raises(ValueError, match="arbitrary commands"):
            run_diagnostic(studio, "powershell -Command Remove-Item")
        with pytest.raises(ValueError, match="Invalid project ID"):
            run_diagnostic(studio, "python_version", project_id="../outside")
        with pytest.raises(ValueError, match="existing episode"):
            run_diagnostic(studio, "python_version", project_id="missing")
        assert list_command_executions(studio) == []
    finally:
        studio.close()


def test_project_scope_and_credentials_not_inherited(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "SECRET_MUST_NOT_REACH_CHILD")
    studio = _studio(tmp_path)
    try:
        create_episode(studio, "local-project", "A local test")
        result = run_diagnostic(studio, "python_version", project_id="local-project")
        assert result["status"] == "VERIFIED_SUCCESS"
        assert os.path.basename(result["cwd"]) == "local-project"
        assert len(list_command_executions(studio, "local-project")) == 1
        from tmi.local_commands import _isolated_environment

        assert "OPENAI_API_KEY" not in _isolated_environment()
        assert "SECRET_MUST_NOT_REACH_CHILD" not in result["stdout"] + result["stderr"]
    finally:
        studio.close()

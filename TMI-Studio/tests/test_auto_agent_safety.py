"""Agent scopes, owner-selected code roots, and durable paid-call reservations."""

from pathlib import Path

import pytest

from tmi import auto_agent, code_workspace
from tmi.errors import ApprovalRequired
from tmi.studio import Studio
from tmi.tools.code_assist import WorkspaceError


def _studio(tmp_path: Path) -> Studio:
    return Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
                       environ={"TMI_PROVIDER_MODE": "live"},
                       transport=lambda *_: (_ for _ in ()).throw(AssertionError("No network expected")))


def test_restricted_agent_gets_no_computer_code_or_mcp_tools():
    agent = {"enabled_tools": "status"}
    names = {tool.name for tool in auto_agent.tools_for(agent)}
    assert "check_capabilities" in names
    assert not names & {"run_terminal_command", "browser_task", "browser_open",
                        "code_workspace", "code_read", "code_apply_patch",
                        "generate_image", "generate_video", "web_research"}


def test_code_root_is_owner_selected_and_secret_reads_are_blocked(tmp_path):
    studio = _studio(tmp_path)
    first = tmp_path / "selected"
    second = tmp_path / "other"
    first.mkdir()
    second.mkdir()
    (first / "public.py").write_text("answer = 42\n", encoding="utf-8")
    (first / ".env").write_text("SECRET=do-not-read\n", encoding="utf-8")
    (second / "other.py").write_text("answer = 0\n", encoding="utf-8")
    try:
        code_workspace.open_workspace(first, studio.settings)
        agent = studio.active_agent()
        conv = studio.db.active_conversation_id(agent["id"])
        run = auto_agent.start_run(studio, agent, conv, "inspect the selected code folder", "ollama")
        assert "error" in auto_agent._t_workspace(studio, run, {"root": str(second)})
        assert auto_agent._t_workspace(studio, run, {"root": str(first)})["workspace"] == str(first.resolve())
        assert "public.py" in auto_agent._t_code_list(studio, run, {})["files"]
        assert ".env" not in auto_agent._t_code_list(studio, run, {})["files"]
        with pytest.raises(WorkspaceError):
            auto_agent._t_code_read(studio, run, {"path": ".env"})
        code_workspace.open_workspace(second, studio.settings)
        assert auto_agent._t_code_read(studio, run, {"path": "public.py"})["text"] == "answer = 42"
        with pytest.raises(WorkspaceError):
            auto_agent._t_code_read(studio, run, {"path": "other.py"})
    finally:
        studio.close()


def test_paid_approval_is_bound_to_one_run_and_survives_restart(tmp_path):
    studio = _studio(tmp_path)
    row = studio.gate.request_spend(provider="openai", operation="chat", amount_usd=0.2)
    studio.gate.grant(row["id"])
    try:
        def observed_call():
            entries = [entry for entry in studio.db.ledger() if entry["approval_id"] == row["id"]]
            assert len(entries) == 1 and entries[0]["actual_usd"] is None
            return {"actual_usd": 0.09}

        studio.gate.run_metered(provider="openai", operation="chat", estimate_usd=0.1,
                                approval_id=row["id"], used_usd=0, run_id="first-run",
                                call=observed_call)
        with pytest.raises(ApprovalRequired):
            studio.gate.run_metered(provider="openai", operation="chat", estimate_usd=0.1,
                                    approval_id=row["id"], used_usd=0, run_id="other-run",
                                    call=lambda: pytest.fail("Second call must not happen"))
    finally:
        studio.close()
    reopened = _studio(tmp_path)
    try:
        with pytest.raises(ApprovalRequired):
            reopened.gate.run_metered(provider="openai", operation="chat", estimate_usd=0.1,
                                      approval_id=row["id"], used_usd=0, run_id="other-run",
                                      call=lambda: pytest.fail("Restart must not reuse approval"))
        assert len([entry for entry in reopened.db.ledger() if entry["approval_id"] == row["id"]]) == 1
    finally:
        reopened.close()


def test_uncertain_provider_charge_consumes_approval(tmp_path):
    studio = _studio(tmp_path)
    row = studio.gate.request_spend(provider="openai", operation="chat", amount_usd=0.2)
    studio.gate.grant(row["id"])
    try:
        with pytest.raises(ConnectionError):
            studio.gate.run_metered(provider="openai", operation="chat", estimate_usd=0.1,
                                    approval_id=row["id"], used_usd=0, run_id="first-run",
                                    call=lambda: (_ for _ in ()).throw(ConnectionError("timeout")))
        assert studio.db.get_approval(row["id"])["status"] == "consumed"
        entry = next(item for item in studio.db.ledger() if item["approval_id"] == row["id"])
        assert entry["actual_usd"] is None
        with pytest.raises(ApprovalRequired):
            studio.gate.run_metered(provider="openai", operation="chat", estimate_usd=0.1,
                                    approval_id=row["id"], used_usd=0, run_id="first-run",
                                    call=lambda: pytest.fail("Approval must not be reused"))
    finally:
        studio.close()

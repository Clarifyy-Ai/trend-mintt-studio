"""State survives an app restart: auto runs, code workspace edits/undo, terminal proposals."""

import base64
import json

import pytest

from tmi import auto_agent, code_workspace as cw
from tmi.http_client import HttpResponse
from tmi.studio import Studio
from tmi.tools import code_assist, terminal
from tmi.tools.code_assist import WorkspaceError

KEY = "sk-fake-secret-key-123456"
PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nfakeimage").decode()


def _call(name, args, cid="call_1"):
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


def _say(text):
    return {"role": "assistant", "content": text}


class Fake:
    def __init__(self, replies):
        self.replies = list(replies)

    def __call__(self, method, url, headers, body, timeout):
        if url.endswith("/chat/completions"):
            message = self.replies.pop(0) if self.replies else _say("done")
            return HttpResponse(200, {}, json.dumps({"choices": [{"message": message}],
                                                      "usage": {"prompt_tokens": 5, "completion_tokens": 1}}).encode())
        if "images" in url:
            return HttpResponse(200, {}, json.dumps({"data": [{"b64_json": PNG}]}).encode())
        raise AssertionError(url)


def _restart():
    dict.clear(auto_agent.RUNS)
    auto_agent._LOCKS.clear()
    auto_agent._DIRS.clear()
    cw._CURRENT.clear()
    cw._RESTORE.clear()
    code_assist._WORKSPACE.clear()
    terminal._MANAGERS.clear()


@pytest.fixture
def boot(tmp_path):
    made = []
    _restart()

    def _boot(replies=()):
        env = {"TMI_PROVIDER_MODE": "live", "OPENAI_API_KEY": KEY, "TMI_OLLAMA_FALLBACK": "0"}
        studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
                             environ=env, transport=Fake(replies))
        made.append(studio)
        return studio

    yield _boot
    for s in made:
        s.close()
    _restart()


def _agent_and_chat(studio):
    agent = studio.db.get_agent(studio.active_agent()["id"])
    row = studio.gate.request_spend(provider="openai", operation="chat", amount_usd=0.5)
    studio.gate.grant(row["id"])
    return agent, studio.db.active_conversation_id(agent["id"]), row["id"]


def test_paused_run_survives_restart_and_is_redacted(boot, tmp_path, monkeypatch):
    monkeypatch.setenv("TMI_DATA_DIR", str(tmp_path / "data"))  # app default data dir; RUNS lookup needs no studio
    studio = boot([_call("generate_image", {"prompt": f"temple {KEY}"}), _say("Here it is.")])
    agent, conv, chat = _agent_and_chat(studio)
    run = auto_agent.start_run(studio, agent, conv, f"make an image, my key is {KEY}", chat)
    assert auto_agent.advance(studio, run["id"])["status"] == "awaiting_approval"
    saved = tmp_path / "data" / "auto_runs" / f"{run['id']}.json"
    assert saved.is_file() and KEY not in saved.read_text(encoding="utf-8")
    studio.close()

    _restart()
    studio = boot([_say("Here it is.")])
    restored = auto_agent.RUNS.get(run["id"])
    assert restored is not None and restored["status"] == "awaiting_approval"
    auto_agent.resolve(studio, run["id"], "approve")
    out = auto_agent.advance(studio, run["id"])
    assert out["status"] == "done" and out["media"]
    assert KEY not in saved.read_text(encoding="utf-8")


def test_running_run_becomes_interrupted(boot):
    studio = boot()
    agent, conv, chat = _agent_and_chat(studio)
    run = auto_agent.start_run(studio, agent, conv, "hello", chat)
    studio.close()
    _restart()
    studio = boot()
    assert auto_agent.load_runs(studio) == [run["id"]]
    assert auto_agent.RUNS[run["id"]]["status"] == "interrupted"
    assert auto_agent.advance(studio, run["id"])["status"] == "interrupted"  # not resumed
    with pytest.raises(ValueError):
        auto_agent.resolve(studio, run["id"], "approve")


def test_workspace_edits_auto_accept_and_undo_persist(boot, tmp_path):
    studio = boot()
    root = tmp_path / "proj"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    ws = cw.open_workspace(str(root), studio.settings)
    edit = ws.propose("a.py", "x = 2\n")
    stale = ws.propose("a.py", "x = 3\n")
    ws.save("b.py", "new\n")
    ws.auto_accept = True
    _restart()

    ws2 = cw.restore(tmp_path / "data", studio.settings)
    assert ws2 is not None and ws2.root == root.resolve() and ws2.auto_accept is True
    assert {e["id"] for e in ws2.pending()} == {edit["id"], stale["id"]}
    assert cw.current() is ws2
    ws2.accept(edit["id"])
    assert (root / "a.py").read_text(encoding="utf-8") == "x = 2\n"
    with pytest.raises(WorkspaceError):  # base changed since proposal: refused
        ws2.accept(stale["id"])
    assert (root / "a.py").read_text(encoding="utf-8") == "x = 2\n"
    _restart()

    ws3 = cw.restore(tmp_path / "data", studio.settings)
    assert ws3.pending() == []
    ws3.undo()  # accept of a.py
    assert (root / "a.py").read_text(encoding="utf-8") == "x = 1\n"
    ws3.undo()  # save of b.py (new file)
    assert not (root / "b.py").exists()
    # code_assist tools fall back to the restored workspace
    _restart()
    cw._RESTORE["done"] = True
    cw.restore(tmp_path / "data", studio.settings)
    assert code_assist._ws().root == root.resolve()


def test_stale_edit_refused_after_external_change(boot, tmp_path):
    studio = boot()
    root = tmp_path / "p2"
    root.mkdir()
    (root / "m.py").write_text("a\n", encoding="utf-8")
    edit = cw.open_workspace(str(root), studio.settings).propose("m.py", "b\n")
    _restart()
    (root / "m.py").write_text("changed\n", encoding="utf-8")
    ws = cw.restore(tmp_path / "data", studio.settings)
    with pytest.raises(WorkspaceError):
        ws.accept(edit["id"])
    assert (root / "m.py").read_text(encoding="utf-8") == "changed\n"


def test_undo_stack_is_capped(tmp_path):
    ca = code_assist.CodeAssist(tmp_path, state_dir=tmp_path / "data")
    for i in range(code_assist.UNDO_MAX_ENTRIES + 5):
        ca.push_undo({str(tmp_path / f"f{i}"): None})
    again = code_assist.CodeAssist(tmp_path, state_dir=tmp_path / "data")
    assert len(again._undo_stack) == code_assist.UNDO_MAX_ENTRIES


def test_terminal_approved_returns_to_pending(boot, tmp_path):
    studio = boot()
    mgr = terminal.get_manager(studio)
    a = mgr.propose("git status", reason="check")
    b = mgr.propose("git log -1")
    mgr.approve(b["id"])
    secret = mgr.propose(f"echo {KEY}")
    denied = mgr.propose("dir")
    mgr.deny(denied["id"])
    _restart()

    mgr2 = terminal.TerminalManager(tmp_path / "data", studio.settings)
    ids = {r["id"]: r for r in mgr2.list_pending()}
    assert set(ids) == {a["id"], b["id"]}  # secret-bearing and denied records not persisted
    assert ids[b["id"]]["status"] == "pending" and ids[b["id"]]["reapproval_required"]
    with pytest.raises(PermissionError):
        mgr2.run(b["id"])
    assert KEY not in (tmp_path / "data" / "terminal" / "open.json").read_text(encoding="utf-8")
    assert secret["id"] not in ids
    assert len(mgr2.history()) >= 4  # history jsonl untouched

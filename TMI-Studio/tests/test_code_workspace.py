"""Code workspace view: tree/read/save, pending AI edits, and the coding agent loop."""

from web_auth import authorize
import json

import pytest

from tmi import auto_agent, code_workspace as cw
from tmi.http_client import HttpResponse
from tmi.studio import Studio
from tmi.tools.code_assist import WorkspaceError

KEY = "sk-fake-secret-key-123456"


def _call(name, args, cid="call_1"):
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


def _say(text):
    return {"role": "assistant", "content": text}


class Fake:
    def __init__(self, replies):
        self.replies = list(replies)
        self.bodies = []

    def __call__(self, method, url, headers, body, timeout):
        assert url.endswith("/chat/completions"), url
        self.bodies.append(body.decode() if isinstance(body, bytes) else str(body))
        message = self.replies.pop(0) if self.replies else _say("done")
        return HttpResponse(200, {}, json.dumps({"choices": [{"message": message}],
                                                 "usage": {"prompt_tokens": 50, "completion_tokens": 10}}).encode())


@pytest.fixture
def proj(tmp_path):
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (root / "test_calc.py").write_text("from pkg.calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n",
                                       encoding="utf-8")
    (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    for d in (".git", "node_modules", ".venv", "__pycache__", "dist", "build"):
        (root / d).mkdir()
        (root / d / "x.txt").write_text("x", encoding="utf-8")
    (root / ".env").write_text(f"OPENAI_API_KEY={KEY}\n", encoding="utf-8")
    cw._CURRENT.clear()
    yield root
    cw._CURRENT.clear()


@pytest.fixture
def ws(proj):
    return cw.open_workspace(str(proj))


# ---- workspace basics --------------------------------------------------------
def test_tree_ignores_heavy_dirs(ws):
    names = {e["name"] for e in ws.tree("")}
    assert {"pkg", "test_calc.py"} <= names
    assert not names & {".git", "node_modules", ".venv", "__pycache__", "dist", "build"}
    assert ws.tree("")[0]["dir"] is True  # dirs first
    assert [e["path"] for e in ws.tree("pkg")] == ["pkg/__init__.py", "pkg/calc.py"]


def test_read_and_save_inside_root(ws, proj):
    assert "return a - b" in ws.read("pkg/calc.py")["text"]
    ws.save("pkg/calc.py", "def add(a, b):\n    return a + b\n")
    assert "a + b" in (proj / "pkg" / "calc.py").read_text()
    ws.save("new/dir/file.txt", "hi")
    assert (proj / "new" / "dir" / "file.txt").read_text() == "hi"


@pytest.mark.parametrize("bad", ["../outside.txt", "pkg/../../x", "C:/Windows/win.ini", "/etc/passwd"])
def test_traversal_blocked(ws, bad):
    with pytest.raises(WorkspaceError):
        ws.read(bad)
    with pytest.raises(WorkspaceError):
        ws.save(bad, "x")


def test_protected_writes_blocked(ws):
    for bad in (".env", ".git/config", "sub/.env.local"):
        with pytest.raises(WorkspaceError):
            ws.save(bad, "x")
        with pytest.raises(WorkspaceError):
            ws.propose(bad, "x")


def test_symlink_escape_blocked(ws, proj, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    try:
        (proj / "link.txt").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted here")
    with pytest.raises(WorkspaceError):
        ws.read("link.txt")
    assert "link.txt" not in {e["name"] for e in ws.tree("")}


def test_save_backup_and_undo(ws, proj):
    ws.save("pkg/calc.py", "changed\n")
    ws.save("brand_new.py", "x = 1\n")
    ws.undo()
    assert not (proj / "brand_new.py").exists()
    ws.undo()
    assert "return a - b" in (proj / "pkg" / "calc.py").read_text()


def test_pending_edit_not_written_until_accept(ws, proj):
    edit = ws.propose("pkg/calc.py", "def add(a, b):\n    return a + b\n")
    assert edit["status"] == "pending" and "-    return a - b" in edit["diff"] and "+    return a + b" in edit["diff"]
    assert "a - b" in (proj / "pkg" / "calc.py").read_text()
    assert [e["id"] for e in ws.pending()] == [edit["id"]]
    ws.accept(edit["id"])
    assert "a + b" in (proj / "pkg" / "calc.py").read_text()
    ws.undo()
    assert "a - b" in (proj / "pkg" / "calc.py").read_text()


def test_reject_leaves_file_unchanged(ws, proj):
    before = (proj / "pkg" / "calc.py").read_bytes()
    edit = ws.propose("pkg/calc.py", "nope\n")
    ws.reject(edit["id"])
    assert (proj / "pkg" / "calc.py").read_bytes() == before
    with pytest.raises(WorkspaceError):
        ws.accept(edit["id"])
    new = ws.propose("added.py", "y = 2\n")
    ws.reject(new["id"])
    assert not (proj / "added.py").exists()


def test_stale_edit_refused(ws, proj):
    edit = ws.propose("pkg/calc.py", "one\n")
    (proj / "pkg" / "calc.py").write_text("someone else\n")
    with pytest.raises(WorkspaceError):
        ws.accept(edit["id"])
    assert (proj / "pkg" / "calc.py").read_text() == "someone else\n"


def test_auto_accept_toggle(ws, proj):
    ws.auto_accept = True
    edit = ws.propose("pkg/calc.py", "auto\n")
    assert edit["status"] == "accepted" and (proj / "pkg" / "calc.py").read_text() == "auto\n"
    ws.auto_accept = False
    edit = ws.propose("pkg/calc.py", "manual\n")
    assert edit["status"] == "pending" and (proj / "pkg" / "calc.py").read_text() == "auto\n"


# ---- coding agent --------------------------------------------------------------
@pytest.fixture
def make(tmp_path):
    made = []

    def _make(replies):
        fake = Fake(replies)
        env = {"TMI_PROVIDER_MODE": "live", "OPENAI_API_KEY": KEY, "TMI_OLLAMA_FALLBACK": "0"}
        studio = Studio.open(project=tmp_path, data_path=tmp_path / "data", use_process_env=False,
                             environ=env, transport=fake)
        made.append(studio)
        agent = studio.db.get_agent(studio.active_agent()["id"])
        agent = studio.db.update_agent(agent["id"], {"enabled_tools": agent["enabled_tools"] + ",code"})
        row = studio.gate.request_spend(provider="openai", operation="chat", amount_usd=2.0)
        studio.gate.grant(row["id"])
        conv = studio.db.active_conversation_id(agent["id"])
        return studio, fake, agent, conv, row["id"]

    yield _make
    for studio in made:
        studio.close()


def _sent_messages(fake):
    return "\n".join(fake.bodies)


def test_coding_loop_edit_fail_fix_pass(make, ws, proj):
    ws.auto_accept = True
    studio, fake, agent, conv, chat = make([
        _call("plan", {"steps": ["read calc", "fix add", "run tests"]}, "c1"),
        _call("read_file", {"path": "pkg/calc.py"}, "c2"),
        _call("edit_file", {"path": "pkg/calc.py", "old": "return a - b", "new": "return a * b"}, "c3"),
        _call("run_tests", {"command": "python -m pytest -q test_calc.py"}, "c4"),
        _call("edit_file", {"path": "pkg/calc.py", "old": "return a * b", "new": "return a + b"}, "c5"),
        _call("run_tests", {"command": "python -m pytest -q test_calc.py"}, "c6"),
        _say("Fixed add(); tests pass."),
    ])
    run = cw.start_coding_run(studio, agent, conv, "fix the failing test", chat)
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "done", v
    assert v["plan"] == ["read calc", "fix add", "run tests"]
    assert v["test_runs"] == 2 and v["tests_passed"] is True
    assert "tests pass" in v["final"]
    assert "return a + b" in (proj / "pkg" / "calc.py").read_text()
    names = [s["name"] for s in v["steps"]]
    assert names == ["plan", "read_file", "edit_file", "run_tests", "edit_file", "run_tests"]
    assert '"failed"' in _sent_messages(fake) or "failed" in _sent_messages(fake)
    assert KEY not in _sent_messages(fake)


def test_coding_edit_pauses_until_accept_and_reject(make, ws, proj):
    studio, fake, agent, conv, chat = make([
        _call("edit_file", {"path": "pkg/calc.py", "old": "return a - b", "new": "return a + b"}, "c1"),
        _call("write_file", {"path": "notes.txt", "content": "hello\n"}, "c2"),
        _say("ok"),
    ])
    run = cw.start_coding_run(studio, agent, conv, "fix", chat)
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "awaiting_approval" and v["pending"]["kind"] == "edit"
    assert "a - b" in (proj / "pkg" / "calc.py").read_text()  # not written yet
    assert cw.find_run_for_edit(v["pending"]["edit_id"]) == run["id"]
    auto_agent.resolve(studio, run["id"], "approve")
    assert "a + b" in (proj / "pkg" / "calc.py").read_text()
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "awaiting_approval" and v["pending"]["path"] == "notes.txt"
    edit_id = v["pending"]["edit_id"]
    auto_agent.resolve(studio, run["id"], "deny")
    assert not (proj / "notes.txt").exists()
    assert ws.edits[edit_id]["status"] == "rejected"
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "done"


def test_coding_loop_stops_at_max_iterations(make, ws, proj):
    ws.auto_accept = True
    replies = [_call("run_tests", {"command": "python -m pytest -q test_calc.py"}, f"c{i}") for i in range(10)]
    studio, fake, agent, conv, chat = make(replies)
    run = cw.start_coding_run(studio, agent, conv, "make tests pass", chat, max_iterations=2)
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "done" and v["test_runs"] == 2 and v["tests_passed"] is False
    assert "2 test iterations" in v["final"]


def test_non_allowlisted_command_is_only_proposed(make, ws, proj):
    studio, fake, agent, conv, chat = make([
        _call("run_tests", {"command": "pip install requests"}, "c1"),
        _call("run_command", {"command": "Remove-Item pkg -Recurse", "reason": "cleanup"}, "c2"),
        _say("Proposed."),
    ])
    run = cw.start_coding_run(studio, agent, conv, "do things", chat)
    v = auto_agent.advance(studio, run["id"])
    assert v["status"] == "done" and v["test_runs"] == 0
    from tmi.tools import terminal
    recs = list(terminal.get_manager(studio).records.values())
    assert {r["command"] for r in recs} >= {"pip install requests", "Remove-Item pkg -Recurse"}
    assert all(r["status"] == "pending" and "exit_code" not in r for r in recs)
    assert (proj / "pkg").is_dir()
    assert any(s.get("ui", {}).get("terminal") for s in v["steps"])


def test_agent_cannot_read_env(make, ws):
    studio, fake, agent, conv, chat = make([_call("read_file", {"path": ".env"}, "c1"), _say("ok")])
    run = cw.start_coding_run(studio, agent, conv, "read env", chat)
    v = auto_agent.advance(studio, run["id"])
    assert v["steps"][0]["status"] == "error"
    assert KEY not in _sent_messages(fake)


# ---- endpoints -----------------------------------------------------------------
def test_endpoints_roundtrip(make, proj):
    from fastapi.testclient import TestClient

    from tmi.web.server import create_app

    studio, *_ = make([])
    client = TestClient(create_app(studio))
    authorize(client)
    r = client.post("/api/code/open", json={"root": str(proj)})
    assert r.status_code == 200 and r.json()["root"] == str(proj.resolve())
    names = [e["name"] for e in client.get("/api/code/tree").json()["entries"]]
    assert ".git" not in names and "pkg" in names
    assert "a - b" in client.get("/api/code/file", params={"path": "pkg/calc.py"}).json()["text"]
    assert client.get("/api/code/file", params={"path": "../x"}).status_code == 400
    assert client.post("/api/code/save", json={"path": ".env", "text": "x"}).status_code == 400
    assert client.post("/api/code/save", json={"path": "pkg/calc.py", "text": "z\n"}).status_code == 200
    assert client.post("/api/code/undo").status_code == 200
    assert "a - b" in (proj / "pkg" / "calc.py").read_text()
    edit = cw.current().propose("pkg/calc.py", "e\n")
    assert client.post(f"/api/code/edits/{edit['id']}/reject").json()["edit"]["status"] == "rejected"
    edit = cw.current().propose("pkg/calc.py", "e\n")
    assert client.post(f"/api/code/edits/{edit['id']}/accept").json()["edit"]["status"] == "accepted"
    assert (proj / "pkg" / "calc.py").read_text() == "e\n"
    cmd = client.post("/api/code/terminal/propose", json={"command": "Get-ChildItem"}).json()["command"]
    assert cmd["risk"] == "low" and cmd["status"] == "pending" and cmd["cwd"] == str(proj.resolve())
    assert client.post("/api/code/settings", json={"auto_accept": True}).json()["auto_accept"] is True

import json
import os
import sys

import pytest

from tmi.errors import ApprovalRequired, ProviderModeError
from tmi.http_client import HttpResponse
from tmi.paths import project_root
from tmi.studio import Studio
from tmi.tools import code_assist
from tmi.tools.code_assist import CodeAssist, PatchError, WorkspaceError, parse_test_command


def make_ws(tmp_path):
    root = tmp_path / "ws"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "mod.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (root / ".git").mkdir()
    (root / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (root / ".env").write_text("KEY=1\n", encoding="utf-8")
    return root


DIFF = """--- a/pkg/mod.py
+++ b/pkg/mod.py
@@ -1,2 +1,2 @@
 def add(a, b):
-    return a - b
+    return a + b
"""


def studio(tmp_path, mode="live"):
    return Studio.open(project_root(), data_path=tmp_path / "data", env_file=tmp_path / "missing.env",
                       environ={"TMI_PROVIDER_MODE": mode, "TMI_BUDGET_USD": "25",
                                "OPENAI_API_KEY": "sk-testsecret1234"}, use_process_env=False)


def test_read_list_search(tmp_path):
    ca = CodeAssist(make_ws(tmp_path))
    assert ca.list_files("**/*.py") == ["pkg/mod.py"]
    assert all(not f.startswith(".git/") for f in ca.list_files())
    assert ca.read_file("pkg/mod.py", 2, 2)["text"] == "    return a - b"
    assert ca.search(r"return")[0] == {"path": "pkg/mod.py", "line": 2, "text": "    return a - b"}


def test_traversal_blocked(tmp_path):
    root = make_ws(tmp_path)
    (tmp_path / "secret.txt").write_text("x", encoding="utf-8")
    ca = CodeAssist(root)
    for bad in ("../secret.txt", "pkg/../../secret.txt", str(tmp_path / "secret.txt"), "/etc/passwd"):
        with pytest.raises(WorkspaceError):
            ca.read_file(bad)
    evil = DIFF.replace("pkg/mod.py", "../evil.py").replace("@@ -1,2 +1,2 @@", "@@ -0,0 +1,1 @@").replace(
        "--- a/../evil.py", "--- /dev/null")
    with pytest.raises(WorkspaceError):
        ca.apply_patch(evil, approved=True)
    assert not (tmp_path / "evil.py").exists()


def test_symlink_escape_blocked(tmp_path):
    root = make_ws(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.txt").write_text("secret", encoding="utf-8")
    try:
        os.symlink(outside, root / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not permitted here")
    ca = CodeAssist(root)
    with pytest.raises(WorkspaceError):
        ca.read_file("link/x.txt")
    assert "link/x.txt" not in ca.list_files()


def test_env_and_git_writes_blocked(tmp_path):
    ca = CodeAssist(make_ws(tmp_path))
    for target in (".env", ".git/config", "sub/.env.local"):
        diff = f"--- /dev/null\n+++ b/{target}\n@@ -0,0 +1 @@\n+pwned\n"
        with pytest.raises((WorkspaceError, PatchError)):
            ca.apply_patch(diff, approved=True)
    assert (ca.root / ".env").read_text() == "KEY=1\n"


def test_patch_needs_approval_and_undo(tmp_path):
    ca = CodeAssist(make_ws(tmp_path))
    target = ca.root / "pkg" / "mod.py"
    before = target.read_bytes()
    for flag in (False, "true", 1, None):
        with pytest.raises(PatchError):
            ca.apply_patch(DIFF, approved=flag)
    assert target.read_bytes() == before
    result = ca.apply_patch(DIFF, approved=True)
    assert result["files"] == ["pkg/mod.py"]
    assert "a + b" in target.read_text()
    ca.undo()
    assert target.read_bytes() == before
    with pytest.raises(PatchError):
        ca.undo()


def test_new_file_undo_removes_it(tmp_path):
    ca = CodeAssist(make_ws(tmp_path))
    ca.apply_patch("--- /dev/null\n+++ b/new.txt\n@@ -0,0 +1,2 @@\n+hello\n+world\n", approved=True)
    assert (ca.root / "new.txt").read_text() == "hello\nworld\n"
    ca.undo()
    assert not (ca.root / "new.txt").exists()


def test_mismatched_hunk_writes_nothing(tmp_path):
    ca = CodeAssist(make_ws(tmp_path))
    before = (ca.root / "pkg" / "mod.py").read_bytes()
    with pytest.raises(PatchError):
        ca.apply_patch(DIFF.replace("return a - b", "return a * b"), approved=True)
    assert (ca.root / "pkg" / "mod.py").read_bytes() == before


def test_disallowed_commands_rejected(tmp_path):
    ca = CodeAssist(make_ws(tmp_path))
    for bad in ("rm -rf /", "python evil.py", "python -c print(1)", "pytest; del x", "pytest && echo",
                "npm run build", "npm test x", "cmd /c dir", "powershell -c ls", "pytest | more", ""):
        with pytest.raises(WorkspaceError):
            ca.run_tests(bad)
    assert parse_test_command("python -m unittest -v")[:3] == ["python", "-m", "unittest"]
    assert parse_test_command("npm test -- --watch=false") == ["npm", "test", "--", "--watch=false"]


def test_run_tests_unittest_captures_output(tmp_path):
    root = make_ws(tmp_path)
    (root / "test_ok.py").write_text("import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertTrue(True)\n", encoding="utf-8")
    result = CodeAssist(root).run_tests("python -m unittest -q", timeout=120)
    assert result["passed"] is True and result["timed_out"] is False
    assert "OK" in result["stderr"]


def test_propose_fix_requires_approval_no_request(tmp_path):
    desk = studio(tmp_path)
    calls = []

    def transport(*args):
        calls.append(args)
        return HttpResponse(200, {}, b"{}")

    ca = CodeAssist(make_ws(tmp_path), settings=desk.settings, gate=desk.gate, transport=transport)
    with pytest.raises(ApprovalRequired):
        ca.propose_fix("add is wrong", approval_id="")
    assert calls == []
    mock_desk = studio(tmp_path / "m", mode="mock")
    ca2 = CodeAssist(ca.root, settings=mock_desk.settings, gate=mock_desk.gate, transport=transport)
    with pytest.raises(ProviderModeError):
        ca2.propose_fix("add is wrong", approval_id="x")
    assert calls == []


def test_propose_fix_returns_diff_and_does_not_apply(tmp_path):
    desk = studio(tmp_path)
    row = desk.gate.request_spend(provider="openai", operation="code_propose_fix", amount_usd=1.0, note="t")
    desk.gate.grant(row["id"])

    def transport(method, url, headers, body, timeout):
        assert "add is wrong" in json.loads(body)["messages"][0]["content"]
        payload = {"choices": [{"message": {"content": "Here:\n```diff\n" + DIFF + "```"}}]}
        return HttpResponse(200, {}, json.dumps(payload).encode())

    ca = CodeAssist(make_ws(tmp_path), settings=desk.settings, gate=desk.gate, transport=transport)
    out = ca.propose_fix("add is wrong", approval_id=row["id"], files=["pkg/mod.py"])
    assert out["diff"].startswith("--- a/pkg/mod.py") and out["applied"] is False
    assert "a - b" in (ca.root / "pkg" / "mod.py").read_text()


def test_tools_registry(tmp_path):
    names = {t["name"] for t in code_assist.TOOLS}
    assert names == {"code_list_files", "code_read_file", "code_search", "code_propose_fix",
                     "code_apply_patch", "code_undo", "code_run_tests"}
    for tool in code_assist.TOOLS:
        assert tool["parameters"]["type"] == "object" and callable(tool["handler"])
    code_assist.register_workspace(make_ws(tmp_path))
    handlers = {t["name"]: t["handler"] for t in code_assist.TOOLS}
    with pytest.raises(PatchError):
        handlers["code_apply_patch"](diff=DIFF)
    assert handlers["code_read_file"](path="pkg/mod.py")["total_lines"] == 2

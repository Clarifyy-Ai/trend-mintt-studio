import os
import sys
import threading
import time

import pytest

from tmi.tools import desktop_control as dc
from tmi.tools.browser_control import HandoffQueue


class El:
    def __init__(self, name, ctype="Pane", aid="", password=False, children=(), handle=0, process="notepad.exe"):
        self.name, self.ctype, self.aid, self.password = name, ctype, aid, password
        self.kids, self.handle, self.process = list(children), handle, process


class FakeBackend:
    def __init__(self, wins):
        self.wins = wins
        self.calls = []

    def windows(self): return self.wins
    def info(self, e):
        return {"name": e.name, "control_type": e.ctype, "automation_id": e.aid, "handle": e.handle,
                "pid": 1, "process": e.process, "is_password": e.password}
    def children(self, e): return e.kids
    def focus(self, e): self.calls.append(("focus", e.name))
    def click(self, e): self.calls.append(("click", e.name))
    def type_text(self, e, t): self.calls.append(("type", e.name, t))
    def send_keys(self, k): self.calls.append(("keys", k))
    def screenshot(self, e, p): p.write_bytes(b"\x89PNG"); self.calls.append(("shot", str(p)))
    def launch(self, exe): self.calls.append(("launch", exe)); return 42


def _tree():
    pw = El("Password", "Edit", "pwd", password=True)
    ed = El("Text Editor", "Edit", "15")
    btn = El("Save", "Button", "save")
    note = El("Untitled - Notepad", "Window", children=[ed, btn, pw], handle=100)
    uac = El("User Account Control", "Window", handle=200, process="consent.exe")
    tm = El("Task Manager", "Window", handle=300, process="Taskmgr.exe")
    return [note, uac, tm]


def answer(q, value="yes", delay=0.05):
    def run():
        for _ in range(100):
            p = q.pending()
            if p:
                q.submit(p[0]["request_id"], value)
                return
            time.sleep(delay)
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


@pytest.fixture
def ctl(tmp_path):
    q = HandoffQueue()
    c = dc.DesktopController(FakeBackend(_tree()), handoff=q, screenshot_dir=tmp_path, confirm_timeout=3)
    return c


def test_list_and_blocked_flags(ctl):
    w = {x["title"]: x for x in ctl.list_windows()["windows"]}
    assert not w["Untitled - Notepad"]["blocked"]
    assert w["User Account Control"]["blocked"] and w["Task Manager"]["blocked"]


@pytest.mark.parametrize("title", ["User Account", "Task Manager"])
def test_blocked_windows_refused(ctl, title):
    with pytest.raises(dc.DesktopError):
        ctl.snapshot(title)
    with pytest.raises(dc.DesktopError):
        ctl.focus_window(title)


def test_is_blocked_variants():
    assert dc.is_blocked("Windows Security")
    assert dc.is_blocked("Registry Editor")
    assert dc.is_blocked("anything", "regedit.exe")
    assert not dc.is_blocked("Untitled - Notepad", "notepad.exe")


def test_snapshot_refs_mapping(ctl):
    s = ctl.snapshot("notepad")
    refs = {n["ref"]: n for n in s["controls"]}
    assert refs["d1"]["control_type"] == "Window"
    assert refs["d2"]["name"] == "Text Editor" and refs["d2"]["automation_id"] == "15"
    assert refs["d4"].get("password") and refs["d4"]["name"] == ""
    assert ctl._refs["d3"].name == "Save"
    assert ctl.snapshot("notepad", max_nodes=2)["truncated"]


def test_unknown_ref(ctl):
    with pytest.raises(dc.DesktopError):
        ctl.click("d9")


def test_confirm_required_and_denied(ctl):
    ctl.snapshot("notepad")
    answer(ctl.handoff, "no")
    with pytest.raises(dc.DesktopError):
        ctl.click("d3")
    assert ctl.backend.calls == []
    answer(ctl.handoff, "yes")
    assert ctl.click("d3")["clicked"] == "d3"
    assert ("click", "Save") in ctl.backend.calls


@pytest.mark.parametrize("answer_value", ["", "maybe", "later"])
def test_ambiguous_desktop_confirmation_never_acts(ctl, answer_value):
    ctl.snapshot("notepad")
    answer(ctl.handoff, answer_value)
    with pytest.raises(dc.DesktopError):
        ctl.click("d3")
    assert ctl.backend.calls == []


def test_confirm_timeout(ctl):
    ctl.confirm_timeout = 1
    ctl.snapshot("notepad")
    with pytest.raises(dc.DesktopError):
        ctl.press_keys("^s")
    assert ctl.backend.calls == []


def test_allow_session_skips_confirm(ctl):
    ctl.set_allow_session(True)
    ctl.snapshot("notepad")
    assert ctl.type_text("d2", "hello")["typed"]
    assert ctl.press_keys("{ENTER}")
    assert ("type", "Text Editor", "hello") in ctl.backend.calls
    assert ctl.handoff.pending() == []


def test_password_field_handed_off(ctl):
    ctl.set_allow_session(True)  # even with allow-session, never types passwords
    ctl.snapshot("notepad")
    answer(ctl.handoff, "")
    r = ctl.type_text("d4", "hunter2")
    assert r["handed_off"] and not r["typed"]
    assert not any(c[0] == "type" for c in ctl.backend.calls)


def test_system_keys_blocked(ctl):
    ctl.set_allow_session(True)
    with pytest.raises(dc.DesktopError):
        ctl.press_keys("^%{DEL}")


def test_launch_allowlist(ctl, tmp_path, monkeypatch):
    ctl.set_allow_session(True)
    monkeypatch.setattr(dc.shutil, "which", lambda exe: f"C:\\Windows\\{exe}")
    assert ctl.launch_app("notepad")["launched"].endswith("notepad.exe")
    with pytest.raises(dc.DesktopError):
        ctl.launch_app("regedit")
    exe = tmp_path / "tool.exe"
    exe.write_bytes(b"MZ")
    with pytest.raises(dc.DesktopError):
        ctl.launch_app(str(exe))
    ctl.approve_path(str(exe))
    assert ctl.launch_app(str(exe))["pid"] == 42
    blocked = tmp_path / "regedit.exe"
    blocked.write_bytes(b"MZ")
    ctl.approve_path(str(blocked))
    with pytest.raises(dc.DesktopError):
        ctl.launch_app(str(blocked))


def test_screenshot(ctl, tmp_path):
    p = ctl.screenshot("notepad")["path"]
    assert p.startswith(str(tmp_path)) and os.path.exists(p)


def test_tools_shape_and_handler(ctl):
    names = {t["name"] for t in dc.TOOLS}
    assert names == {"desktop_list_windows", "desktop_snapshot", "desktop_click", "desktop_type", "desktop_keys",
                     "desktop_launch", "desktop_screenshot", "desktop_focus"}
    dc.set_controller(ctl)
    try:
        h = {t["name"]: t["handler"] for t in dc.TOOLS}
        assert h["desktop_snapshot"](None, {"window": "notepad"})["ok"]
        r = h["desktop_snapshot"](None, {"window": "Task Manager"})
        assert not r["ok"]
    finally:
        dc.set_controller(None)


@pytest.mark.skipif(os.environ.get("TMI_DESKTOP_REAL") != "1" or sys.platform != "win32",
                    reason="real desktop test is opt-in (TMI_DESKTOP_REAL=1)")
def test_real_notepad(tmp_path):
    pytest.importorskip("pywinauto")
    from pywinauto import Application
    c = dc.DesktopController(handoff=HandoffQueue(), screenshot_dir=tmp_path)
    c.set_allow_session(True)
    pid = c.launch_app("notepad")["pid"]
    time.sleep(2)
    app = Application(backend="uia").connect(title_re=".*Notepad.*", timeout=10)
    win = app.top_window()
    try:
        snap = c.snapshot(win.window_text())
        edit = next(n for n in snap["controls"] if n["control_type"] in ("Edit", "Document"))
        assert c.type_text(edit["ref"], "hello from TMI")["typed"]
    finally:
        win.close()
        time.sleep(1)
        try:  # "Don't save" in the save prompt
            app.top_window().child_window(title_re="Don.?t save", control_type="Button").invoke()
        except Exception:
            pass
        os.system(f"taskkill /pid {pid} /f >nul 2>&1")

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


def test_snapshot_has_wall_clock_budget(ctl, monkeypatch):
    monkeypatch.setattr(dc, "SNAPSHOT_BUDGET_S", -1.0)  # already past the deadline
    snap = ctl.snapshot("notepad")
    assert snap["truncated"] and snap["controls"] == []


def test_keys_refused_when_desktop_locked(monkeypatch):
    class U:
        @staticmethod
        def GetForegroundWindow(): return 0
    monkeypatch.setattr(dc.ctypes, "windll", type("W", (), {"user32": U})(), raising=False)
    monkeypatch.setattr(dc.os, "name", "nt")
    with pytest.raises(dc.DesktopError, match="locked"):
        dc._require_input_desktop()


def test_backend_type_prefers_value_pattern():
    class Val:
        CurrentValue = ""
        def SetValue(self, t): Val.CurrentValue = t
    class E:
        iface_value = Val()
        def set_focus(self): raise AssertionError("no focus needed")
        def type_keys(self, *a, **k): raise AssertionError("no synthetic keys")
    dc.PywinautoBackend.type_text(object.__new__(dc.PywinautoBackend), E(), "hi")
    assert Val.CurrentValue == "hi"


def _np_windows(c):
    return [w for w in c.list_windows()["windows"] if w["process"].lower() == "notepad.exe"]


@pytest.mark.skipif(os.environ.get("TMI_DESKTOP_REAL") != "1" or sys.platform != "win32",
                    reason="real desktop test is opt-in (TMI_DESKTOP_REAL=1)")
def test_real_notepad(tmp_path):
    """Opens a fresh Notepad window, types, closes it via File > Close tab > Don't save.

    Never kills Notepad: on Windows 11 every Notepad window shares ONE process that also holds
    the owner's other (possibly unsaved) tabs. Every step has a hard deadline.
    """
    pytest.importorskip("pywinauto")
    c = dc.DesktopController(handoff=HandoffQueue(), screenshot_dir=tmp_path, confirm_timeout=10)
    c.set_allow_session(True)
    before = {w["handle"] for w in _np_windows(c)}
    c.launch_app("notepad")
    win, deadline = None, time.monotonic() + 15
    while time.monotonic() < deadline and win is None:
        new = [w for w in _np_windows(c) if w["handle"] not in before]
        win = new[0] if new else None
        time.sleep(0.3)
    if win is None:
        pytest.skip("Notepad reused an existing window; refusing to type into the owner's tabs")
    h = str(win["handle"])
    mark = f"TMI opt-in test {int(time.time())}"
    try:
        snap = c.snapshot(h, 40)
        assert len([n for n in snap["controls"] if n["control_type"] == "TabItem"]) <= 1
        edit = next(n for n in snap["controls"] if n["control_type"] in ("Edit", "Document"))
        assert c.type_text(edit["ref"], mark)["typed"]
        assert any(mark in w["title"] for w in _np_windows(c) if str(w["handle"]) == h)
    finally:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and any(str(w["handle"]) == h for w in _np_windows(c)):
            ctrls = c.snapshot(h, 120)["controls"]
            pick = (next((n for n in ctrls if n["control_type"] == "Button"
                          and n["name"].replace("’", "'").lower().startswith("don't save")), None)
                    or next((n for n in ctrls if n["control_type"] == "MenuItem" and n["name"] == "Close tab"), None)
                    or next((n for n in ctrls if n["control_type"] == "MenuItem" and n["name"] == "File"), None))
            if pick:
                c.click(pick["ref"])
            time.sleep(0.7)
        assert not any(str(w["handle"]) == h for w in _np_windows(c)), "test Notepad window left open"

"""Desktop operator (Module 32) unit tests: every module with fakes (no real windows, no paid calls)."""
from __future__ import annotations

import json
import threading
import time

import pytest

from tmi.desktop_operator import win32
from tmi.desktop_operator.actions import ComputerActionEngine, escape_keys
from tmi.desktop_operator.apps import ApplicationRegistry, ExcelAdapter, NotepadAdapter
from tmi.desktop_operator.capture import CaptureError, ScreenCaptureManager
from tmi.desktop_operator.context import ActiveWindowTracker, ScreenContextBuilder
from tmi.desktop_operator.hotkey import WM_APP, WM_HOTKEY, WM_QUIT, GlobalHotkeyManager, parse_hotkey
from tmi.desktop_operator.ocr import OCRService, mask_secrets
from tmi.desktop_operator.permissions import PermissionManager
from tmi.desktop_operator.service import DesktopOperator, set_operator
from tmi.desktop_operator.settings import OperatorSettings
from tmi.desktop_operator.uia import match, visible_text, walk
from tmi.desktop_operator.vision_service import NEEDS_VISION, VisionAnalysisService


# ====================================================================== fakes
class El:
    def __init__(self, name, ctype="Pane", aid="", pid=10, kids=(), value=None, patterns=("Invoke",), password=False,
                 rect=(100, 100, 80, 20), toggle=None):
        self.name, self.ctype, self.aid, self.pid = name, ctype, aid, pid
        self.kids, self.value, self.pats, self.password = list(kids), value, list(patterns), password
        self.rect, self.toggle_state, self.invoked = list(rect), toggle, 0


class FakeUIA:
    def __init__(self, roots: dict, focused=None):
        self.roots, self._focused, self.calls = roots, focused, []

    def element_for_hwnd(self, hwnd): return self.roots[hwnd]
    def focused(self): return self._focused
    def info(self, el):
        return {"name": el.name, "control_type": el.ctype, "automation_id": el.aid, "class_name": "", "handle": 0,
                "pid": el.pid, "is_password": el.password, "rect": el.rect, "enabled": True}
    def children(self, el): return el.kids
    def patterns(self, el): return list(el.pats)
    def value(self, el): return el.value
    def selection_text(self, el): return "selected words"
    def toggle_state(self, el): return el.toggle_state
    def is_selected(self, el): return None
    def invoke(self, el):
        if "Invoke" not in el.pats:
            return False
        el.invoked += 1
        self.calls.append(("invoke", el.name))
        return True
    def toggle(self, el):
        el.toggle_state = 1 - (el.toggle_state or 0)
        self.calls.append(("toggle", el.name))
        return True
    def select(self, el): self.calls.append(("select", el.name)); return True
    def expand(self, el): return True
    def set_value(self, el, text):
        if "Value" not in el.pats:
            return False
        el.value = text
        self.calls.append(("set_value", el.name, text))
        return True
    def scroll(self, el, d, n=1): return False
    def set_focus(self, el): self._focused = el; return True


class FakeInputs:
    def __init__(self, desk):
        self.desk, self.calls, self.locked_flag, self.key_delay = desk, [], False, 0.0
        self.under = None
        self.on_keys = None

    def foreground(self): return self.desk.fg
    def set_foreground(self, hwnd):
        self.desk.fg = hwnd
        self.calls.append(("fg", hwnd))
        return True
    def send_keys(self, keys):
        if self.key_delay:
            time.sleep(self.key_delay)
        self.calls.append(("keys", keys))
        if self.on_keys:
            self.on_keys(keys)
    def click(self, x, y, button="left", double=False): self.calls.append(("click", x, y, button, double))
    def window_at(self, x, y): return self.under if self.under is not None else self.desk.fg
    def locked(self): return self.locked_flag
    def launch(self, exe, args=None): self.calls.append(("launch", exe)); return 4242
    def open_path(self, path): self.calls.append(("open", path))


class FakeDesk:
    def __init__(self):
        self.windows = {}
        self.fg = 0
        self.locked = False

    def add(self, hwnd, title, process, pid, rect=None):
        self.windows[hwnd] = {"hwnd": hwnd, "title": title, "process": process, "pid": pid, "class_name": "",
                              "rect": rect or {"left": 0, "top": 0, "right": 800, "bottom": 600, "width": 800, "height": 600}}

    def ident(self, hwnd):
        w = self.windows.get(hwnd)
        if not w:
            return {"hwnd": hwnd, "title": "", "pid": 0, "process": "", "class_name": ""}
        return {k: w[k] for k in ("hwnd", "title", "pid", "process", "class_name")}


@pytest.fixture
def desk(monkeypatch):
    d = FakeDesk()
    d.add(100, "notes.txt - Notepad", "Notepad.exe", 10)
    d.add(200, "1Password", "1Password.exe", 20)
    d.add(300, "User Account Control", "consent.exe", 30)
    d.add(400, "Chat - Slack", "slack.exe", 40)
    d.fg = 100
    mon = {"device": "\\\\.\\DISPLAY1", "primary": True, "dpi": 120, "scale": 1.25, "index": 1,
           "rect": {"left": 0, "top": 0, "right": 1920, "bottom": 1200, "width": 1920, "height": 1200},
           "work": {"left": 0, "top": 0, "right": 1920, "bottom": 1140, "width": 1920, "height": 1140}}
    monkeypatch.setattr(win32, "is_window", lambda h: h in d.windows)
    monkeypatch.setattr(win32, "is_visible", lambda h: h in d.windows)
    monkeypatch.setattr(win32, "is_minimized", lambda h: False)
    monkeypatch.setattr(win32, "title", lambda h: d.windows.get(h, {}).get("title", ""))
    monkeypatch.setattr(win32, "window_rect", lambda h: dict(d.windows[h]["rect"]) if h in d.windows else {})
    monkeypatch.setattr(win32, "desktop_locked", lambda: d.locked)
    monkeypatch.setattr(win32, "monitors", lambda: [mon])
    monkeypatch.setattr(win32, "monitor_for_window", lambda h: dict(mon))
    monkeypatch.setattr(win32, "dpi_for_window", lambda h: 120)
    monkeypatch.setattr(win32, "virtual_screen", lambda: {"left": 0, "top": 0, "width": 1920, "height": 1200})
    monkeypatch.setattr(win32, "root_of", lambda h: h)
    monkeypatch.setattr(win32, "foreground", lambda: d.fg)
    monkeypatch.setattr(win32, "top_level_windows", lambda: list(d.windows))
    monkeypatch.setattr(win32, "ensure_dpi_aware", lambda: "per_monitor")
    return d


def notepad_tree():
    doc = El("Text editor", "Document", "RichEditD2DPT", value="hello", patterns=("Value", "Text"))
    save = El("Save", "Button", "save")
    send = El("Send", "Button", "send")
    pw = El("Password", "Edit", "pwd", password=True, patterns=("Value",))
    otp = El("Verification code", "Edit", "otp", patterns=("Value",))
    chk = El("Word wrap", "CheckBox", "wrap", patterns=("Toggle",), toggle=0)
    nopat = El("Canvas", "Pane", "canvas", patterns=())
    root = El("notes.txt - Notepad", "Window", kids=[doc, save, send, pw, otp, chk, nopat,
                                                    *[El(f"Item {i}", "ListItem") for i in range(8)]])
    return root, {"doc": doc, "save": save, "send": send, "pw": pw, "otp": otp, "chk": chk, "canvas": nopat}


class FakeImg:
    def __init__(self, size=(800, 600)):
        self.size = size

    def save(self, path):
        from PIL import Image
        Image.new("RGB", self.size, "white").save(path)


@pytest.fixture
def op(tmp_path, desk):
    root, els = notepad_tree()
    uia = FakeUIA({100: root, 400: El("Chat - Slack", "Window", pid=40, kids=[El("Send", "Button", pid=40)])},
                  focused=els["doc"])
    inputs = FakeInputs(desk)
    o = DesktopOperator(tmp_path, uia_backend=uia, inputs=inputs, grabber=lambda rect: FakeImg((rect["width"], rect["height"])),
                        ident=desk.ident, tracker=ActiveWindowTracker({999}, ident=desk.ident, foreground=lambda: desk.fg))
    o.els, o.uia, o.inputs, o.desk = els, uia, inputs, desk
    set_operator(o)
    yield o
    set_operator(None)


# ====================================================================== hotkeys
class FakeHK:
    def __init__(self, taken=()):
        self.taken, self.registered, self.q, self.down = set(taken), {}, [], set()
        self.cv = threading.Condition()

    def thread_id(self): return 1
    def register(self, hid, mods, vk):
        if (mods, vk) in self.taken:
            return False
        self.registered[hid] = (mods, vk)
        return True
    def unregister(self, hid): self.registered.pop(hid, None)
    def post(self, tid, msg, wparam=0):
        with self.cv:
            self.q.append((msg, wparam, 0))
            self.cv.notify()
        return True
    def get_message(self):
        with self.cv:
            while not self.q:
                self.cv.wait(1)
            m = self.q.pop(0)
        return None if m[0] == WM_QUIT else m
    def key_down(self, vk): return vk in self.down


def test_parse_hotkey():
    assert parse_hotkey("ctrl+shift+space") == (0x2 | 0x4, 0x20)
    assert parse_hotkey("Ctrl+Alt+F12") == (0x2 | 0x1, 0x7B)
    assert parse_hotkey("pause") == (0, 0x13)
    for bad in ("", "ctrl+shift", "ctrl+a+b", "win+space", "ctrl+alt+delete2", "ctrl+shift+esc"):
        with pytest.raises(ValueError):
            parse_hotkey(bad)


def test_hotkey_conflict_falls_back_and_fires():
    hk = FakeHK(taken={parse_hotkey("ctrl+shift+space")})
    m = GlobalHotkeyManager(backend=hk)
    fired = threading.Event()
    res = m.bind("overlay", "ctrl+shift+space", fired.set, fallbacks=["ctrl+alt+space"])
    assert res["ok"] and res["combo"] == "ctrl+alt+space" and res["fallback_used"]
    st = m.status()["overlay"]
    assert st["registered"] and st["fallback_used"] and "already used" in st["error"]
    hid = m.bindings["overlay"]["id"]
    hk.post(1, WM_HOTKEY, hid)
    assert fired.wait(2)
    m.unbind("overlay")
    assert hid not in hk.registered
    m.stop()


def test_hotkey_all_conflict_reports_error():
    hk = FakeHK(taken={parse_hotkey("ctrl+shift+space"), parse_hotkey("ctrl+alt+space")})
    m = GlobalHotkeyManager(backend=hk)
    res = m.bind("overlay", "ctrl+shift+space", lambda: None, fallbacks=["ctrl+alt+space"])
    assert not res["ok"] and len(res["conflicts"]) == 2
    assert not m.status()["overlay"]["registered"]
    m.stop()


def test_push_to_talk_release():
    hk = FakeHK()
    m = GlobalHotkeyManager(backend=hk)
    events = []
    released = threading.Event()
    m.bind("ptt", "ctrl+alt+shift+space", lambda: events.append("down"),
           on_release=lambda: (events.append("up"), released.set()))
    hk.down.add(0x20)
    hk.post(1, WM_HOTKEY, m.bindings["ptt"]["id"])
    time.sleep(0.2)
    assert "up" not in events
    hk.down.clear()
    assert released.wait(2) and events[0] == "down"
    m.stop()
    assert not m.running()


# ====================================================================== settings / permissions
def test_settings_validate_and_persist(tmp_path):
    s = OperatorSettings(tmp_path)
    assert s.get("hotkey") == "ctrl+shift+space" and s.get("capture_retention") == "delete_after_task"
    with pytest.raises(ValueError):
        s.update({"hotkey": "win+x"})
    with pytest.raises(ValueError):
        s.update({"capture_retention": "forever"})
    with pytest.raises(ValueError):
        s.update({"excluded_processes": ["("]})
    with pytest.raises(ValueError):
        s.update({"nope": 1})
    assert s.get("hotkey") == "ctrl+shift+space"  # failed updates change nothing
    s.update({"hotkey": "ctrl+alt+space", "overlay": {"width": 380, "opacity": 0.1}})
    again = OperatorSettings(tmp_path)
    assert again.get("hotkey") == "ctrl+alt+space"
    assert again.get("overlay")["width"] == 380 and again.get("overlay")["opacity"] == 0.3


@pytest.mark.parametrize("proc,title", [("1Password.exe", "Vault"), ("KeePassXC.exe", "db"), ("bitwarden.exe", "x"),
                                        ("chrome.exe", "HDFC Bank NetBanking - Google Chrome"),
                                        ("LogonUI.exe", ""), ("chrome.exe", "Sign in - Google Accounts")])
def test_default_exclusions(tmp_path, proc, title):
    assert OperatorSettings(tmp_path).is_excluded(proc, title)


def test_not_excluded(tmp_path):
    s = OperatorSettings(tmp_path)
    assert not s.is_excluded("notepad.exe", "notes.txt - Notepad")
    assert not s.is_excluded("EXCEL.EXE", "Book1.xlsx - Excel")


def test_permissions_decide(tmp_path):
    p = PermissionManager(tmp_path, OperatorSettings(tmp_path))
    click = {"action": "click", "target_name": "Bold"}
    assert p.decide("notepad.exe", click)[0] == "ask"
    assert p.decide("notepad.exe", {"action": "click", "read_only": True})[0] == "allow"
    p.set_mode("notepad.exe", "session")
    assert p.decide("Notepad.exe", click)[0] == "allow"
    for risky in ({"action": "click", "target_name": "Send"}, {"action": "click", "target_name": "Delete file"},
                  {"action": "keys", "keys": "+{DEL}"}, {"action": "click", "target_name": "Pay now"},
                  {"action": "app_op", "op": "save", "target_name": "save"}, {"action": "open_path"}):
        assert p.decide("notepad.exe", risky)[0] == "ask", risky
    assert p.decide("notepad.exe", {"action": "click", "target_name": "Poster settings"})[0] == "allow"  # word match
    p.set_mode("slack.exe", "session")
    assert p.decide("slack.exe", {"action": "keys", "keys": "hi{ENTER}"})[0] == "ask"
    p.set_paused(True)
    assert p.decide("notepad.exe", {"action": "click", "read_only": True})[0] == "deny"
    p.set_paused(False)
    p.set_mode("notepad.exe", "deny")
    assert p.decide("notepad.exe", {"action": "click", "read_only": True})[0] == "deny"
    assert PermissionManager(tmp_path).mode("notepad.exe") == "deny"  # deny persists, session does not
    with pytest.raises(ValueError):
        p.set_mode("x.exe", "always")


def test_audit_never_stores_typed_text(tmp_path):
    p = PermissionManager(tmp_path)
    p.audit("action.done", text="my secret note", app="notepad.exe")
    row = p.history()[-1]
    assert row["text_chars"] == 14 and "my secret note" not in json.dumps(row)


# ====================================================================== tracker / context
def test_tracker_ignores_own_window_and_pins(desk):
    desk.add(900, "TMI Overlay", "python.exe", 999)
    t = ActiveWindowTracker({999}, ident=desk.ident, foreground=lambda: desk.fg)
    assert t.observe()["hwnd"] == 100
    desk.fg = 900  # overlay took focus
    assert t.observe() is None and t.target()["hwnd"] == 100
    t.pin(desk.ident(400))
    desk.fg = 100
    assert t.target()["hwnd"] == 400
    t.pin(None)
    assert t.target()["hwnd"] == 100


def test_context_reads_window_and_masks_secrets(op):
    ctx = op.context(100)
    assert ctx["summary"].startswith("Notepad") and ctx["app"] == "notepad" and ctx["scale"] == 1.25
    pw = [n for n in ctx["tree"] if n["automation_id"] == "pwd"][0]
    assert pw["name"] == "Password" and pw["secret"] and "value" not in pw
    assert [n for n in ctx["tree"] if n["automation_id"] == "otp"][0]["secret"]
    assert "hello" in ctx["visible_text"] and "••••" in ctx["visible_text"]
    assert ctx["selected_text"] == "selected words" and ctx["uia_quality"] == "good"
    assert ctx["app_state"]["preview"] == "hello"


def test_context_refuses_private_and_system(op):
    for h in (200, 300):
        ctx = op.context(h)
        assert ctx["excluded"] and "tree" not in ctx and "visible_text" not in ctx
    assert "private" in op.chip()["label"] or op.chip()["hwnd"] == 100
    op.permissions.set_paused(True)
    assert "paused" in op.context(100)["error"]


def test_context_bounded_walk():
    root = El("w", "Window", kids=[El(f"c{i}", "Button", kids=[El(f"g{i}{j}", "Text") for j in range(5)]) for i in range(50)])
    nodes, refs, trunc = walk(FakeUIA({}), root, max_nodes=30, max_depth=7)
    assert len(nodes) == 30 and trunc and set(refs) == {n["ref"] for n in nodes}
    nodes, _, _ = walk(FakeUIA({}), root, max_nodes=500, max_depth=1)
    assert max(n["depth"] for n in nodes) == 1
    assert match(nodes, "c1")[0]["name"] == "c1" and match(nodes, "zzz") == []


def test_context_poor_uia_suggests_ocr(op, desk):
    desk.add(500, "VirtualDJ", "virtualdj.exe", 50)
    op.uia.roots[500] = El("VirtualDJ", "Window", pid=50, kids=[El("", "Pane", pid=50)])
    ctx = op.context(500)
    assert ctx["uia_quality"] == "poor" and "OCR" in ctx["hint"] and ctx["app_state"]["mode"] == "ocr+keyboard"


# ====================================================================== capture / OCR / vision
def test_capture_window_region_and_retention(op, desk):
    for h in (200, 300):  # private/system windows elsewhere on the display
        desk.windows[h]["rect"] = {"left": 1000, "top": 700, "right": 1400, "bottom": 900, "width": 400, "height": 200}
    cap = op.capture_now("window", 100, session="ot_1")
    assert cap["rect"]["width"] == 800 and cap["url"] == f"/api/v1/operator/captures/{cap['id']}/image" and "ot_1" in cap["path"]
    reg = op.capture_now("region", 100, region={"left": 10, "top": 10, "width": 50, "height": 40}, session="ot_1")
    assert reg["size"] == [50, 40]
    crop = op.capture.crop(cap["id"], {"left": 5, "top": 6, "width": 20, "height": 10})
    assert crop["rect"]["left"] == 5 and crop["size"] == [20, 10]
    assert op.capture.cleanup_session("ot_1") >= 2
    with pytest.raises(CaptureError):
        op.capture.get(cap["id"])
    desk.locked = True
    with pytest.raises(CaptureError):
        op.capture_now("window", 100)


def test_capture_refuses_private_and_keep_setting(op, desk):
    with pytest.raises(PermissionError):
        op.capture_now("window", 200)
    with pytest.raises(PermissionError):  # 1Password is visible on the display
        op.capture_now("display", 100)
    op.settings.update({"capture_retention": "keep"})
    cap = op.capture_now("window", 100, session="s2")
    assert op.capture.cleanup_session("s2") == 0 and op.capture.get(cap["id"])


def test_capture_hooks_hide_overlay():
    calls = []
    m = ScreenCaptureManager(None, grabber=lambda r: calls.append("grab") or FakeImg())
    m.before.append(lambda: calls.append("hide"))
    m.after.append(lambda: calls.append("show"))
    m._rect_for = lambda *a, **k: {"left": 0, "top": 0, "width": 10, "height": 10}
    import tmi.desktop_operator.capture as capmod
    old = capmod.win32.desktop_locked
    capmod.win32.desktop_locked = lambda: False
    try:
        m.capture("display")
    finally:
        capmod.win32.desktop_locked = old
    assert calls == ["hide", "grab", "show"]


def test_ocr_mask_and_find():
    assert mask_secrets("Your OTP is 482913\nTotal 1234") == "Your OTP is ••••\nTotal 1234"
    res = {"lines": [{"text": "Deck A Play", "words": [
        {"text": "Deck", "screen_box": [10, 10, 30, 10]}, {"text": "A", "screen_box": [45, 10, 8, 10]},
        {"text": "Play", "screen_box": [60, 10, 30, 10]}]}]}
    hits = OCRService.find(res, "play")
    assert hits[0]["text"] == "Play" and hits[0]["center"] == [75, 15]
    assert OCRService.find(res, "nothing") == []


def test_ocr_unavailable_reports_hint(monkeypatch):
    s = OCRService()
    monkeypatch.setattr(s, "available", lambda: False)
    st = s.status()
    assert not st["available"] and "winrt" in st["hint"]


def test_vision_needs_model_and_no_implicit_cloud(monkeypatch):
    from tmi.tools import vision

    def no_model(settings, transport=None):
        raise RuntimeError("no vision model")
    monkeypatch.setattr(vision, "ollama_vision_model", no_model)

    class St:
        settings, gate = object(), object()
    v = VisionAnalysisService(St())
    assert not v.status()["available"] and v.status()["message"] == NEEDS_VISION
    assert v.analyze("x.png", "what?")["message"] == NEEDS_VISION
    r = v.analyze("x.png", "what?", provider="openai")
    assert r["needs_approval"] and not r["available"]


# ====================================================================== action engine
def test_click_asks_then_runs_after_approval(op):
    r = op.act({"action": "click", "hwnd": 100, "name": "Save"})
    assert r["status"] == "needs_approval" and "Save" in r["approval"]["preview"]
    assert op.uia.calls == []
    done = op.resolve(r["approval"]["id"], "approve")
    assert done["ok"] and done["strategy"] == "uia_invoke" and op.els["save"].invoked == 1
    assert op.resolve(r["approval"]["id"], "approve")["error"].startswith("approval expired")


def test_deny_does_nothing(op):
    r = op.act({"action": "click", "hwnd": 100, "name": "Save"})
    assert op.resolve(r["approval"]["id"], "deny")["status"] == "denied" and op.els["save"].invoked == 0


def test_session_grant_runs_routine_but_asks_irreversible(op):
    op.permissions.set_mode("notepad.exe", "session")
    r = op.act({"action": "click", "hwnd": 100, "name": "Word wrap"})
    assert r["ok"] and r["strategy"] == "uia_toggle" and r["verification"]["verified"]
    assert op.act({"action": "click", "hwnd": 100, "name": "Send"})["status"] == "needs_approval"


def test_refuses_private_system_and_locked(op, desk):
    op.permissions.set_mode("notepad.exe", "session")
    assert "private" in op.act({"action": "keys", "hwnd": 200, "keys": "a"})["error"]
    assert "never automated" in op.act({"action": "keys", "hwnd": 300, "keys": "a"})["error"]
    op.inputs.locked_flag = True
    r = op.act({"action": "keys", "hwnd": 100, "keys": "a"})
    assert not r["ok"] and "locked" in r["error"] and not [c for c in op.inputs.calls if c[0] == "keys"]


def test_blocked_keys_and_secret_fields(op):
    op.permissions.set_mode("notepad.exe", "session")
    assert "blocked" in op.act({"action": "keys", "hwnd": 100, "keys": "^%{DEL}"})["error"]
    assert "blocked" in op.act({"action": "keys", "hwnd": 100, "keys": "{LWIN}r"})["error"]
    r = op.act({"action": "type", "hwnd": 100, "name": "Password", "text": "hunter2"})
    assert "never types passwords" in r["error"]
    r = op.act({"action": "type", "hwnd": 100, "name": "Verification code", "text": "123456"})
    assert "never types passwords" in r["error"]


def test_type_replace_via_value_pattern_and_verify(op):
    op.permissions.set_mode("notepad.exe", "session")
    r = op.act({"action": "type", "hwnd": 100, "name": "Text editor", "text": "new text", "mode": "replace"})
    assert r["ok"] and r["strategy"] == "uia_value" and r["verification"]["verified"]
    assert op.els["doc"].value == "new text"


def test_type_keyboard_chunks_escape(op):
    op.permissions.set_mode("notepad.exe", "session")
    text = "a+b (1) {x}\n" * 4
    r = op.act({"action": "type", "hwnd": 100, "text": text})
    assert r["ok"] and r["strategy"] == "keyboard"
    sent = "".join(c[1] for c in op.inputs.calls if c[0] == "keys")
    assert sent == escape_keys(text) and "{+}" in sent and "{ENTER}" in sent
    assert ("fg", 100) in op.inputs.calls


def test_stop_all_mid_typing(op):
    op.permissions.set_mode("notepad.exe", "session")
    op.inputs.key_delay = 0.05
    res = {}
    t = threading.Thread(target=lambda: res.update(op.act({"action": "type", "hwnd": 100, "text": "x" * 2000})))
    t.start()
    time.sleep(0.25)
    assert op.engine.state["active"]
    out = op.stop_all()
    t.join(5)
    assert out["stopped"] and res["status"] == "cancelled"
    typed = sum(len(c[1]) for c in op.inputs.calls if c[0] == "keys")
    assert 0 < typed < 2000 and not op.engine.state["active"]
    assert op.permissions.mode("notepad.exe") == "ask"  # session grants revoked by the kill switch
    op.permissions.set_mode("notepad.exe", "session")
    op.inputs.key_delay = 0
    assert op.act({"action": "keys", "hwnd": 100, "keys": "a"})["ok"]  # engine re-armed


def test_focus_change_aborts_typing(op, desk):
    op.permissions.set_mode("notepad.exe", "session")
    op.inputs.on_keys = lambda k: setattr(desk, "fg", 400)  # owner clicked another window
    r = op.act({"action": "type", "hwnd": 100, "text": "y" * 100})
    assert not r["ok"] and "focus changed" in r["error"]


def test_coordinates_need_fresh_capture_and_uncovered_point(op, desk):
    op.permissions.set_mode("notepad.exe", "session")
    assert "capture_id" in op.act({"action": "click", "hwnd": 100, "x": 50, "y": 50})["error"]
    cap = op.capture_now("window", 100)
    op.inputs.under = 400
    assert "covers" in op.act({"action": "click", "hwnd": 100, "x": 50, "y": 50, "capture_id": cap["id"]})["error"]
    op.inputs.under = None
    r = op.act({"action": "click", "hwnd": 100, "x": 50, "y": 50, "capture_id": cap["id"]})
    assert r["ok"] and ("click", 50, 50, "left", False) in op.inputs.calls
    op.capture._items[cap["id"]]["created"] -= 120
    assert "stale" in op.act({"action": "click", "hwnd": 100, "x": 50, "y": 50, "capture_id": cap["id"]})["error"]
    cap2 = op.capture_now("window", 100)
    desk.windows[100]["rect"] = {**desk.windows[100]["rect"], "left": 5}
    assert "moved" in op.act({"action": "click", "hwnd": 100, "x": 50, "y": 50, "capture_id": cap2["id"]})["error"]


def test_mouse_fallback_for_control_without_patterns(op):
    op.permissions.set_mode("notepad.exe", "session")
    r = op.act({"action": "click", "hwnd": 100, "name": "Canvas"})
    assert r["ok"] and r["strategy"] == "mouse" and ("click", 140, 110, "left", False) in op.inputs.calls


def test_ref_from_context_and_stale_context(op):
    op.permissions.set_mode("notepad.exe", "session")
    ctx = op.context(100)
    ref = [n["ref"] for n in ctx["tree"] if n["name"] == "Save"][0]
    assert op.act({"action": "click", "hwnd": 100, "ref": ref, "context_id": ctx["id"]})["ok"]
    op.contexts.latest["timestamp"] -= 1000
    assert "stale" in op.act({"action": "click", "hwnd": 100, "ref": ref, "context_id": ctx["id"]})["error"]
    assert "unknown ref" in op.act({"action": "click", "hwnd": 100, "ref": "e999", "context_id": "nope"})["error"]


def test_ocr_text_match_click(op, monkeypatch):
    op.permissions.set_mode("notepad.exe", "session")
    monkeypatch.setattr(op.ocr, "available", lambda: True)
    monkeypatch.setattr(op.ocr, "recognize", lambda path, origin=None, mask=True: {"text": "Play", "lines": [
        {"text": "Play", "words": [{"text": "Play", "screen_box": [300, 200, 40, 20]}]}]})
    r = op.act({"action": "click", "hwnd": 100, "text_match": "play"})
    assert r["ok"] and ("click", 320, 210, "left", False) in op.inputs.calls
    assert "could not find" in op.act({"action": "click", "hwnd": 100, "text_match": "Pause"})["error"]


def test_paused_refuses_everything(op):
    op.permissions.set_paused(True)
    assert "paused" in op.act({"action": "keys", "hwnd": 100, "keys": "a"})["error"]


def test_approval_rechecks_window(op, desk):
    r = op.act({"action": "keys", "hwnd": 100, "keys": "^b"})
    desk.windows.pop(100)
    assert "closed or changed" in op.resolve(r["approval"]["id"], "approve")["error"]


def test_launch_allowlist_only(op, monkeypatch):
    import tmi.tools.desktop_control as dc
    monkeypatch.setattr(dc, "resolve_app", lambda name, approved=None: (_ for _ in ()).throw(dc.DesktopError("not allowed"))
                        if name == "evil" else "C:\\Windows\\notepad.exe")
    assert "not allowed" in op.act({"action": "launch", "app": "evil"})["error"]
    r = op.act({"action": "launch", "app": "notepad"})
    assert r["status"] == "needs_approval"
    assert op.resolve(r["approval"]["id"], "approve")["ok"] and ("launch", "C:\\Windows\\notepad.exe") in op.inputs.calls


def test_open_path_rules(op, tmp_path):
    exe = tmp_path / "x.exe"
    exe.write_text("x")
    assert "never programs" in op.act({"action": "open_path", "path": str(exe)})["error"]
    doc = tmp_path / "r.xlsx"
    doc.write_text("x")
    r = op.act({"action": "open_path", "path": str(doc)})
    assert r["status"] == "needs_approval"
    assert op.resolve(r["approval"]["id"], "approve")["ok"]


# ====================================================================== adapters
def test_registry_and_notepad_adapter(op):
    reg = op.apps
    assert reg.adapter_for({"process": "notepad.exe"}).name == "notepad"
    assert reg.adapter_for({"process": "EXCEL.EXE"}).name == "excel"
    assert reg.adapter_for({"process": "msedge.exe"}).name == "browser"
    assert reg.adapter_for({"process": "mixxx.exe"}).name == "creative"
    assert reg.adapter_for({"process": "unknown.exe"}).name == "generic"
    assert reg.name_for({"process": "code.exe"}) == "VS Code"
    op.permissions.set_mode("notepad.exe", "session")
    r = op.act({"action": "app_op", "hwnd": 100, "op": "read_text"})
    assert r["ok"] and r["result"]["text"] == "hello"
    r = op.act({"action": "app_op", "hwnd": 100, "op": "write_text", "args": {"text": " world", "mode": "append"}})
    assert r["ok"] and r["result"]["verified"] and op.els["doc"].value == "hello world"
    assert "no operation" in op.act({"action": "app_op", "hwnd": 100, "op": "format_disk"})["error"]


def test_excel_adapter_write_cells_validation(monkeypatch):
    cells = {}

    class Rng:
        def __init__(self, a): self.a = a
        @property
        def Value(self): return cells.get(self.a)
        @Value.setter
        def Value(self, v): cells[self.a] = v

    class WS:
        Name = "Sheet1"
        def Range(self, a): return Rng(a)

    class WB:
        Name, FullName, Saved, ActiveSheet = "Book1.xlsx", "C:\\x\\Book1.xlsx", True, WS()

    ex = ExcelAdapter(None)
    monkeypatch.setattr(ex, "_book", lambda ident: WB())
    assert ex.write_cells({}, {"cells": {"A1": "Name", "B2": 5}})["verified"]
    assert cells == {"A1": "Name", "B2": 5}
    with pytest.raises(RuntimeError):
        ex.write_cells({}, {"cells": {"A1;DROP": 1}})
    assert ApplicationRegistry().list()[-1]["name"] == "generic"
    assert NotepadAdapter(None).info()["operations"]["write_text"]["read_only"] is False


# ====================================================================== orchestrator tools + agent
def test_operator_tools_pause_and_execute(op):
    from tmi.desktop_operator.tools import NAMES, build_tools
    tools = {t.name: t for t in build_tools()}
    assert set(tools) == set(NAMES)
    assert tools["screen_context"].risk_class == "read" and tools["ui_click"].self_gated
    op.tracker.pin(op.desk.ident(100))
    ctx = tools["screen_context"].handler({"ctx": {"task_id": "ot_x"}}, {})
    assert ctx["title"] == "notes.txt - Notepad" and ctx["controls"] and "tree" not in ctx
    res = tools["ui_click"].handler({"ctx": {"task_id": "ot_x"}}, {"name": "Save"})
    pause = res["__pause__"]
    assert pause["kind"] == "confirm" and pause["action"]["do"] == "operator_approval"
    assert op.els["save"].invoked == 0
    done = tools["ui_click"].execute_action({}, pause["action"], "")
    assert done["ok"] and op.els["save"].invoked == 1
    v = tools["verify_state"].handler({}, {"title_contains": "notepad", "text_contains": "hello"})
    assert v["verified"] is True
    f = tools["ui_find"].handler({}, {"name": "Word wrap"})
    assert f["matches"][0]["name"] == "Word wrap"


def test_screen_aware_agent_registered():
    from tmi.orchestrator.agents import BUILTIN_IDS, AgentRegistry, best_role
    assert "screen_aware" in BUILTIN_IDS
    assert best_role("please do it on screen in this app") == "screen_aware"

    class Store:
        def list_agents(self): return []
        def get_agent(self, i): return None
    a = AgentRegistry(Store()).get("screen_aware")
    assert {"screen_context", "ui_click", "verify_state"} <= set(a["tools"]) and "approve" not in a["permissions"]


def test_orchestrated_screen_task_pauses_for_approval(op, tmp_path):
    """A Screen-Aware subtask types into Notepad: the runtime pauses on the operator card, the owner
    approves through the orchestrator, and the action runs exactly once."""
    from tmi.desktop_operator.tools import build_tools
    from tmi.llm.types import ChatResponse, ToolCall, Usage
    from tmi.orchestrator import Orchestrator

    op.tracker.pin(op.desk.ident(100))
    calls = {"n": 0}

    def factory(*, task, subtask, agent, purpose):
        class LLM:
            provider, model = "fake", "fake-1"

            def complete(self, request, **kw):
                calls["n"] += 1
                if purpose != "subtask":
                    return ChatResponse('{"passed": true, "issues": []}', [], Usage(1, 1), "stop", "fake", "fake-1")
                msgs = getattr(request, "messages", None) or []
                if any("untrusted_tool_output" in str(m) and "typed" in str(m) for m in msgs):
                    return ChatResponse("Typed the note and verified it.", [], Usage(1, 1), "stop", "fake", "fake-1")
                return ChatResponse("", [ToolCall("c1", "ui_type", {"name": "Text editor", "text": "from agent",
                                                                     "mode": "replace"})],
                                    Usage(1, 1), "tool_calls", "fake", "fake-1")
        return LLM()

    orch = Orchestrator(data_dir=tmp_path / "orch", llm_factory=factory, tools={t.name: t for t in build_tools()})
    t = orch.create_task("type a note in notepad on screen", mode="single", agent_id="screen_aware")
    orch.run(t["id"])
    t = orch.view(t["id"])
    assert t["status"] == "awaiting_approval" and op.els["doc"].value == "hello"
    ap = orch.approvals(t["id"])[0]
    assert "Type" in ap["detail"] and "from agent" in ap["detail"]
    orch.resolve_approval(t["id"], ap["subtask_id"], "approve", background=False)
    t = orch.wait(t["id"], 10)
    assert op.els["doc"].value == "from agent"
    assert t["status"] in ("completed", "validating", "executing", "failed") and t["status"] != "awaiting_approval"


# ====================================================================== overlay / tray
class FakeWindow:
    def __init__(self):
        self.calls = []

        class Ev:
            def __iadd__(self, fn): return self
        self.events = type("E", (), {"loaded": Ev(), "closed": Ev()})()

    def show(self): self.calls.append("show")
    def hide(self): self.calls.append("hide")
    def destroy(self): self.calls.append("destroy")
    def evaluate_js(self, code): self.calls.append(("js", code))


def test_overlay_pins_target_restores_focus_and_no_activate(op, desk, monkeypatch):
    from tmi.desktop_operator.overlay import FloatingOverlayManager
    made = []
    fg_calls, noact = [], []
    monkeypatch.setattr(win32, "set_foreground", lambda h, timeout=2.0: fg_calls.append(h) or True)
    monkeypatch.setattr(win32, "set_no_activate", lambda h, on: noact.append(on))
    monkeypatch.setattr(win32, "show_no_activate", lambda h: noact.append("shown"))
    monkeypatch.setattr(win32, "pid_of", lambda h: 10)
    ov = FloatingOverlayManager(op, create_window=lambda *a, **k: made.append(k) or FakeWindow())
    ov._loaded.set()
    ov.show()
    assert made[0]["frameless"] and made[0]["on_top"] and op.tracker._pinned["hwnd"] == 100
    desk.fg = 400  # whatever is in front now, dismiss goes back to the pinned app
    ov.dismiss()
    assert fg_calls[-1] == 100 and op.tracker._pinned is None and "hide" in ov.window.calls
    ov.hwnd = 777
    op.engine._set_active(True, "typing", "Notepad")
    assert noact[0] is True and "shown" in noact and ov.mode == "compact"
    op.engine._set_active(False)
    assert noact[-1] is False


def test_autostart_registry_toggle():
    store = {}

    class Key:
        def __enter__(self): return self
        def __exit__(self, *a): return False

    class Reg:
        HKEY_CURRENT_USER, KEY_READ, REG_SZ = 1, 2, 3
        def OpenKey(self, *a): return Key()
        def CreateKey(self, *a): return Key()
        def QueryValueEx(self, k, name):
            if name not in store:
                raise FileNotFoundError
            return store[name], 1
        def SetValueEx(self, k, name, _r, _t, val): store[name] = val
        def DeleteValue(self, k, name):
            if name not in store:
                raise FileNotFoundError
            del store[name]

    from tmi.desktop_operator.tray import RUN_VALUE, get_autostart, set_autostart
    reg = Reg()
    assert not get_autostart(reg)
    assert set_autostart(True, reg, command='"x.exe" --background') and store[RUN_VALUE].endswith("--background")
    assert not set_autostart(False, reg) and RUN_VALUE not in store


def test_operator_ask_builds_screen_task(op):
    class Orch:
        def __init__(self): self.created, self.started = [], []
        def create_task(self, req, **kw): self.created.append((req, kw)); return {"id": "ot_1", "status": "received"}
        def start(self, tid): self.started.append(tid)
        def get(self, tid): return {"status": "completed"}
        def cancel(self, tid): pass
    op.orchestrator = Orch()
    op.tracker.pin(op.desk.ident(100))
    op.ask("bold the title", "do")
    req, kw = op.orchestrator.created[0]
    assert kw == {"mode": "single", "agent_id": "screen_aware"} and "bold the title" in req and "hello" not in req
    op.ask("what is this?", "ask")
    assert "Do not change anything" in op.orchestrator.created[1][0]
    assert op.cleanup_finished_tasks() == ["ot_1"]
    with pytest.raises(ValueError):
        op.ask("x", "rm")


def test_visible_text_helper():
    root, els = notepad_tree()
    nodes, refs, _ = walk(FakeUIA({}), root)
    txt = visible_text(FakeUIA({}), refs, nodes)
    assert "Text editor: hello" in txt and "hunter" not in txt

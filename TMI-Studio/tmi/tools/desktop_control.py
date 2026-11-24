"""Desktop (native Windows app) control for the agent.

Backed by pywinauto (UIA) when available. Every state-changing action (focus, click,
type, keys, launch) requires a user confirm through the browser_control HANDOFF queue,
unless the user enabled "allow session". Password fields are never typed into, system /
security windows are blocked, and nothing is ever launched elevated.
"""
from __future__ import annotations

import ctypes
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Iterable

from tmi.redact import redact
from tmi.tools.browser_control import HANDOFF, DEFAULT_INPUT_TIMEOUT_S

log = logging.getLogger(__name__)

MAX_NODES = 200
MAX_DEPTH = 8
MAX_FIELD = 120
SNAPSHOT_BUDGET_S = 20.0  # hard wall-clock cap on one UIA tree walk (large windows are slow)
MAX_TYPE_CHARS = 5_000
DENY_WORDS = {"no", "n", "deny", "denied", "false", "0", "cancel", "reject"}
AFFIRMATIVE_WORDS = {"yes", "y", "allow", "approve", "confirmed", "true", "1"}

# Apps launchable by short name -> candidate executables (first found wins).
ALLOWLIST: dict[str, list[str]] = {
    "notepad": ["notepad.exe"],
    "calc": ["calc.exe"],
    "explorer": ["explorer.exe"],
    "mspaint": ["mspaint.exe"],
    "excel": ["excel.exe"],
    "winword": ["winword.exe"],
    "powerpnt": ["powerpnt.exe"],
    "chrome": ["chrome.exe"],
    "msedge": ["msedge.exe"],
}
_OFFICE_DIRS = [r"C:\Program Files\Microsoft Office\root\Office16",
                r"C:\Program Files (x86)\Microsoft Office\root\Office16"]
_BROWSER_DIRS = [r"C:\Program Files\Google\Chrome\Application",
                 r"C:\Program Files (x86)\Google\Chrome\Application",
                 r"C:\Program Files (x86)\Microsoft\Edge\Application",
                 r"C:\Program Files\Microsoft\Edge\Application"]

BLOCKED_TITLES = [re.compile(p, re.I) for p in (
    r"user account control", r"windows security", r"credential manager", r"registry editor",
    r"task manager", r"^settings$", r"accounts", r"sign-in options", r"windows defender",
    r"virus & threat", r"local security policy", r"group policy", r"computer management",
    r"services$", r"bitlocker", r"firewall",
)]
BLOCKED_PROCESSES = {
    "consent.exe", "credentialuibroker.exe", "regedit.exe", "taskmgr.exe", "systemsettings.exe",
    "securityhealthui.exe", "securityhealthhost.exe", "mmc.exe", "lsass.exe", "winlogon.exe",
    "logonui.exe", "secpol.msc", "gpedit.msc", "cmd.exe", "powershell.exe", "pwsh.exe",
    "windowsterminal.exe", "wt.exe",
}


class DesktopError(RuntimeError):
    pass


def _clip(v: Any, n: int = MAX_FIELD) -> str:
    s = "" if v is None else str(v).replace("\r", " ").replace("\n", " ")
    return s if len(s) <= n else s[: n - 1] + "\u2026"


def is_blocked(title: str, process: str = "") -> bool:
    if (process or "").lower() in BLOCKED_PROCESSES:
        return True
    return any(p.search(title or "") for p in BLOCKED_TITLES)


def resolve_app(name: str, approved_path: str | None = None) -> str:
    """Return an executable path for an allowlisted short name, or an exact user-approved path."""
    key = (name or "").strip().lower().removesuffix(".exe")
    if key in ALLOWLIST:
        for exe in ALLOWLIST[key]:
            found = shutil.which(exe)
            if found:
                return found
            for d in _OFFICE_DIRS + _BROWSER_DIRS:
                p = Path(d) / exe
                if p.is_file():
                    return str(p)
        raise DesktopError(f"{key} is allowlisted but not installed")
    if approved_path and os.path.normcase(os.path.abspath(name)) == os.path.normcase(os.path.abspath(approved_path)):
        if not Path(approved_path).is_file():
            raise DesktopError("approved path does not exist")
        if Path(approved_path).name.lower() in BLOCKED_PROCESSES:
            raise DesktopError("that program is blocked")
        return approved_path
    raise DesktopError(f"'{name}' is not in the allowlist {sorted(ALLOWLIST)}; an exact path needs user approval")


# ---- backend (pywinauto UIA) -------------------------------------------------------
def _require_input_desktop() -> None:
    """Keyboard input is silently discarded while the PC is locked (no foreground window)."""
    try:
        if os.name == "nt" and not ctypes.windll.user32.GetForegroundWindow():
            raise DesktopError("the desktop is locked or on a secure screen; key presses cannot be delivered")
    except DesktopError:
        raise
    except Exception:
        pass


def _process_name(pid: int) -> str:
    try:
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_ulong(1024)
            if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return Path(buf.value).name
        finally:
            k32.CloseHandle(h)
    except Exception:
        pass
    return ""


class PywinautoBackend:
    """Thin adapter; tests replace it with a fake exposing the same methods."""

    def __init__(self):
        from pywinauto import Desktop  # noqa: F401  (import check)
        self._desktop = Desktop(backend="uia")

    def windows(self) -> list:
        # Desktop(backend="uia").windows() walks the UIA root and can take 10-15 s when any
        # top-level window is slow to answer (it made every snapshot/type/keys call take 30 s+
        # and the real Notepad test hang). EnumWindows is ~instant; wrap only visible titled ones.
        try:
            from ctypes import wintypes
            from pywinauto.controls.uiawrapper import UIAWrapper
            from pywinauto.uia_element_info import UIAElementInfo
            user32 = ctypes.windll.user32
            handles: list[int] = []
            proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

            def _cb(h, _l):
                if user32.IsWindowVisible(h) and user32.GetWindowTextLengthW(h) > 0:
                    handles.append(h)
                return True

            user32.EnumWindows(proto(_cb), 0)
            out = []
            for h in handles:
                try:
                    w = UIAWrapper(UIAElementInfo(h))
                    if w.element_info.name:
                        out.append(w)
                except Exception:
                    continue
            return out
        except Exception:
            return [w for w in self._desktop.windows() if w.element_info.name]

    def info(self, el) -> dict:
        ei = el.element_info
        pw = False
        try:
            pw = bool(ei.element.CurrentIsPassword)
        except Exception:
            pw = False
        return {"name": ei.name or "", "control_type": ei.control_type or "", "automation_id": ei.automation_id or "",
                "handle": ei.handle, "pid": ei.process_id, "process": _process_name(ei.process_id),
                "is_password": pw}

    def children(self, el) -> list:
        try:
            return el.children()
        except Exception:
            return []

    def focus(self, el) -> None:
        el.set_focus()

    def click(self, el) -> None:
        try:
            el.invoke()
        except Exception:
            el.click_input()

    def type_text(self, el, text: str) -> None:
        # UIA ValuePattern first: works for Win11 Notepad's Document, needs no keyboard focus and
        # still works while the workstation is locked (synthetic keys are silently dropped then).
        try:
            el.iface_value.SetValue(text)
            if el.iface_value.CurrentValue == text:
                return
        except Exception:
            pass
        try:
            el.set_focus()
        except Exception:
            pass
        try:
            el.set_edit_text(text)
            return
        except Exception:
            pass
        _require_input_desktop()
        el.type_keys(text, with_spaces=True, with_newlines=True, pause=0.01)

    def send_keys(self, keys: str) -> None:
        from pywinauto.keyboard import send_keys
        _require_input_desktop()
        send_keys(keys)

    def screenshot(self, el, path: Path) -> None:
        el.capture_as_image().save(str(path))

    def launch(self, exe: str) -> int:
        # Plain CreateProcess: never "runas", so no elevation.
        return subprocess.Popen([exe], close_fds=True).pid


def _default_backend():
    try:
        return PywinautoBackend()
    except Exception as exc:
        raise DesktopError(f"desktop control unavailable (pywinauto: {exc})")


# ---- controller --------------------------------------------------------------------
class DesktopController:
    def __init__(self, backend=None, handoff=HANDOFF, screenshot_dir: str | Path | None = None,
                 confirm_timeout: float = DEFAULT_INPUT_TIMEOUT_S):
        self._backend = backend
        self.handoff = handoff
        self.allow_session = False
        self.confirm_timeout = confirm_timeout
        self.approved_paths: set[str] = set()
        self._refs: dict[str, Any] = {}
        self._target_window = None
        self._target_identity: tuple[Any, ...] | None = None
        self._lock = threading.RLock()
        if screenshot_dir is None:
            try:
                from tmi.paths import data_dir
                screenshot_dir = data_dir() / "media" / "screenshots"
            except Exception:
                screenshot_dir = Path("data") / "media" / "screenshots"
        self.screenshot_dir = Path(screenshot_dir)

    @property
    def backend(self):
        if self._backend is None:
            self._backend = _default_backend()
        return self._backend

    # -- safety
    def set_allow_session(self, allow: bool) -> None:
        """Called from the UI by the user only (never exposed as an agent tool)."""
        self.allow_session = bool(allow)

    def approve_path(self, path: str) -> None:
        """User approves an exact executable path for desktop_launch (UI only)."""
        self.approved_paths.add(os.path.normcase(os.path.abspath(path)))

    def _confirm(self, prompt: str) -> None:
        if self.allow_session:
            return
        req = self.handoff.create("confirm", "Desktop action: " + prompt, None, self.confirm_timeout)
        status, value = self.handoff.wait(req)
        if status != "submitted" or (value or "").strip().lower() not in AFFIRMATIVE_WORDS:
            raise DesktopError(f"user did not confirm ({status})")

    def _window_info(self, w) -> dict:
        i = self.backend.info(w)
        return {"handle": i["handle"], "title": _clip(i["name"]), "process": i["process"], "pid": i["pid"],
                "blocked": is_blocked(i["name"], i["process"])}

    def _find_window(self, title_match: str):
        if not title_match:
            raise DesktopError("title_match required")
        pat = title_match.lower()
        for w in self.backend.windows():
            i = self.backend.info(w)
            if pat in (i["name"] or "").lower() or str(i["handle"]) == title_match:
                if is_blocked(i["name"], i["process"]):
                    raise DesktopError("that window is a protected system/security window")
                return w, i
        raise DesktopError(f"no window matching '{_clip(title_match)}'")

    def _ref(self, ref: str):
        el = self._refs.get(ref)
        if el is None:
            raise DesktopError(f"unknown ref '{ref}'; call desktop_snapshot first")
        self._check_target()
        info = self.backend.info(el)
        if is_blocked(info["name"], info["process"]) or info["pid"] != self._target_identity[1]:
            raise DesktopError("control changed since snapshot; take a new desktop_snapshot")
        return el

    def _check_target(self):
        if self._target_window is None or self._target_identity is None:
            raise DesktopError("take a desktop_snapshot before acting")
        for window in self.backend.windows():
            info = self.backend.info(window)
            identity = (info["handle"], info["pid"], info["process"], info["name"])
            if identity == self._target_identity and not is_blocked(info["name"], info["process"]):
                self._target_window = window
                return window
        raise DesktopError("target window changed or closed; take a new desktop_snapshot")

    # -- read-only
    def list_windows(self) -> dict:
        return {"windows": [self._window_info(w) for w in self.backend.windows()]}

    def snapshot(self, title_match: str, max_nodes: int = MAX_NODES) -> dict:
        w, wi = self._find_window(title_match)
        with self._lock:
            self._refs = {}
            self._target_window = w
            self._target_identity = (wi["handle"], wi["pid"], wi["process"], wi["name"])
            nodes: list[dict] = []
            truncated = False
            deadline = time.monotonic() + SNAPSHOT_BUDGET_S

            def walk(el, depth: int):
                nonlocal truncated
                if len(nodes) >= max_nodes or time.monotonic() > deadline:
                    truncated = True
                    return
                i = self.backend.info(el)
                ref = f"d{len(nodes) + 1}"
                self._refs[ref] = el
                nodes.append({"ref": ref, "depth": depth, "name": "" if i["is_password"] else _clip(i["name"]),
                              "control_type": i["control_type"], "automation_id": _clip(i["automation_id"], 60),
                              **({"password": True} if i["is_password"] else {})})
                if depth < MAX_DEPTH:
                    for c in self.backend.children(el):
                        walk(c, depth + 1)

            walk(w, 0)
        return {"window": _clip(wi["name"]), "process": wi["process"], "controls": nodes, "truncated": truncated}

    def screenshot(self, title_match: str) -> dict:
        w, _ = self._find_window(title_match)
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        path = self.screenshot_dir / f"desktop_{time.strftime('%Y%m%d_%H%M%S')}_{int(time.time() * 1000) % 1000:03d}.png"
        self.backend.screenshot(w, path)
        return {"path": str(path)}

    # -- actions (confirm required)
    def focus_window(self, title_match: str) -> dict:
        w, i = self._find_window(title_match)
        self._confirm(f"focus window '{_clip(i['name'])}'")
        current, now = self._find_window(str(i["handle"]))
        if (now["handle"], now["pid"], now["process"]) != (i["handle"], i["pid"], i["process"]):
            raise DesktopError("target window changed before approval completed")
        w = current
        self.backend.focus(w)
        return {"focused": _clip(i["name"])}

    def click(self, ref: str) -> dict:
        el = self._ref(ref)
        i = self.backend.info(el)
        self._confirm(f"click {i['control_type']} '{_clip(i['name'])}'")
        self._ref(ref)
        self.backend.click(el)
        return {"clicked": ref}

    def type_text(self, ref: str, text: str, secret: bool = False) -> dict:
        el = self._ref(ref)
        i = self.backend.info(el)
        if i["is_password"]:
            req = self.handoff.create("confirm", f"Please type the password into '{_clip(i['name'])}' yourself, then press OK. "
                                                 "The agent never types passwords.", ref, self.confirm_timeout)
            status, _ = self.handoff.wait(req)
            return {"handed_off": True, "status": status, "typed": False}
        text = "" if text is None else str(text)
        if len(text) > MAX_TYPE_CHARS:
            raise DesktopError(f"text longer than {MAX_TYPE_CHARS} chars")
        shown = "<secret>" if secret else _clip(redact(text), 80)
        self._confirm(f"type {shown} into {i['control_type']} '{_clip(i['name'])}'")
        self._ref(ref)
        self.backend.type_text(el, text)
        return {"typed": True, "chars": len(text)}

    def press_keys(self, keys: str) -> dict:
        if not keys:
            raise DesktopError("keys required")
        low = keys.lower()
        if any(k in low for k in ("{vk_lwin", "{lwin", "{rwin", "^%{del", "^%{delete")):
            raise DesktopError("system key combinations are blocked")
        self._check_target()
        self._confirm(f"press keys {_clip(keys, 60)}")
        self.backend.focus(self._check_target())
        self.backend.send_keys(keys)
        return {"pressed": _clip(keys, 60)}

    def launch_app(self, name: str) -> dict:
        approved = None
        norm = os.path.normcase(os.path.abspath(name)) if name else ""
        if norm in self.approved_paths:
            approved = name
        exe = resolve_app(name, approved)
        self._confirm(f"launch {exe}")
        pid = self.backend.launch(exe)
        return {"launched": exe, "pid": pid}


_CTRL: DesktopController | None = None
_CTRL_LOCK = threading.Lock()


def get_controller() -> DesktopController:
    global _CTRL
    with _CTRL_LOCK:
        if _CTRL is None:
            _CTRL = DesktopController()
        return _CTRL


def set_controller(ctrl: DesktopController | None) -> None:
    global _CTRL
    with _CTRL_LOCK:
        _CTRL = ctrl


def list_windows() -> dict: return get_controller().list_windows()
def focus_window(title_match: str) -> dict: return get_controller().focus_window(title_match)
def launch_app(name: str) -> dict: return get_controller().launch_app(name)
def snapshot(window: str) -> dict: return get_controller().snapshot(window)
def click(ref: str) -> dict: return get_controller().click(ref)
def type_text(ref: str, text: str, secret: bool = False) -> dict: return get_controller().type_text(ref, text, secret)
def press_keys(keys: str) -> dict: return get_controller().press_keys(keys)
def screenshot(window: str) -> dict: return get_controller().screenshot(window)


def _wrap(fn):
    def handler(ctx, args):
        args = args or {}
        try:
            return {"ok": True, **fn(get_controller(), args)}
        except (DesktopError, KeyError, ValueError) as exc:
            return {"ok": False, "error": redact(str(exc).strip("'\""))}
        except Exception as exc:  # backend/UIA failures
            log.exception("desktop tool failed")
            return {"ok": False, "error": redact(f"{type(exc).__name__}: {exc}")}
    return handler


_S = lambda **p: {"type": "object", "properties": p}  # noqa: E731
_WIN = {"type": "string", "description": "Case-insensitive substring of the window title (or its handle)."}
_REF = {"type": "string", "description": "Control ref (e.g. 'd7') from desktop_snapshot."}

TOOLS = [
    {"name": "desktop_list_windows", "description": "List top-level desktop windows (title, process, pid, blocked flag).",
     "parameters": _S(), "handler": _wrap(lambda c, a: c.list_windows())},
    {"name": "desktop_snapshot", "description": "Read a window's UI controls tree (name, control_type, automation_id, ref). Clipped.",
     "parameters": {**_S(window=_WIN, max_nodes={"type": "integer", "default": MAX_NODES}), "required": ["window"]},
     "handler": _wrap(lambda c, a: c.snapshot(a["window"], int(a.get("max_nodes", MAX_NODES))))},
    {"name": "desktop_click", "description": "Click/invoke a control by ref (user confirms).",
     "parameters": {**_S(ref=_REF), "required": ["ref"]}, "handler": _wrap(lambda c, a: c.click(a["ref"]))},
    {"name": "desktop_type", "description": "Type text into a control by ref (user confirms). Password fields are handed to the user.",
     "parameters": {**_S(ref=_REF, text={"type": "string"}, secret={"type": "boolean", "default": False}), "required": ["ref", "text"]},
     "handler": _wrap(lambda c, a: c.type_text(a["ref"], a["text"], bool(a.get("secret"))))},
    {"name": "desktop_keys", "description": "Send key presses (pywinauto syntax, e.g. '^s', '{ENTER}') to the focused window (user confirms).",
     "parameters": {**_S(keys={"type": "string"}), "required": ["keys"]}, "handler": _wrap(lambda c, a: c.press_keys(a["keys"]))},
    {"name": "desktop_launch", "description": f"Launch an allowlisted app ({', '.join(ALLOWLIST)}) or a user-approved exact path (user confirms). Never elevated.",
     "parameters": {**_S(name={"type": "string"}), "required": ["name"]}, "handler": _wrap(lambda c, a: c.launch_app(a["name"]))},
    {"name": "desktop_screenshot", "description": "Save a PNG of a window under data/media/screenshots and return its path.",
     "parameters": {**_S(window=_WIN), "required": ["window"]}, "handler": _wrap(lambda c, a: c.screenshot(a["window"]))},
    {"name": "desktop_focus", "description": "Bring a window to the foreground (user confirms).",
     "parameters": {**_S(window=_WIN), "required": ["window"]}, "handler": _wrap(lambda c, a: c.focus_window(a["window"]))},
]

"""GlobalHotkeyManager: Win32 RegisterHotKey on a dedicated message-loop thread.

RegisterHotKey binds a hotkey to the *calling thread's* message queue, so registration,
unregistration and GetMessage all run on one thread; other threads talk to it with
PostThreadMessage. A failed registration means another app already owns that combination
(a conflict): we try the configured fallbacks and report which one is active.
Push-to-talk: RegisterHotKey only reports the press, so after the press we poll the key state
until the main key is released and fire the release callback.
"""
from __future__ import annotations

import ctypes
import logging
import queue
import threading
import time
from ctypes import wintypes
from typing import Callable

from tmi.desktop_operator.win32 import IS_WINDOWS

log = logging.getLogger(__name__)

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
WM_HOTKEY, WM_QUIT, WM_APP = 0x0312, 0x0012, 0x8000
_MODS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT, "win": MOD_WIN}
_NAMED = {"space": 0x20, "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B,
          "pause": 0x13, "break": 0x13, "insert": 0x2D, "ins": 0x2D, "home": 0x24, "end": 0x23,
          "pageup": 0x21, "pagedown": 0x22, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
          "scrolllock": 0x91, "backquote": 0xC0, "`": 0xC0, "/": 0xBF, ".": 0xBE, ",": 0xBC, ";": 0xBA}
RESERVED = {(MOD_CONTROL | MOD_ALT, 0x2E), (MOD_CONTROL | MOD_SHIFT, 0x1B)}  # Ctrl+Alt+Del, Ctrl+Shift+Esc


def parse_hotkey(text: str) -> tuple[int, int]:
    """'ctrl+shift+space' -> (modifiers, virtual-key). Raises ValueError."""
    parts = [p.strip().lower() for p in str(text or "").replace(" ", "").split("+") if p.strip()]
    if not parts:
        raise ValueError("empty hotkey")
    mods, key = 0, None
    for p in parts:
        if p in _MODS:
            mods |= _MODS[p]
        elif key is None:
            if p in _NAMED:
                key = _NAMED[p]
            elif len(p) == 1 and p.isalnum():
                key = ord(p.upper())
            elif p.startswith("f") and p[1:].isdigit() and 1 <= int(p[1:]) <= 24:
                key = 0x70 + int(p[1:]) - 1
            else:
                raise ValueError(f"unknown key {p!r} in hotkey {text!r}")
        else:
            raise ValueError(f"hotkey {text!r} has more than one main key")
    if key is None:
        raise ValueError(f"hotkey {text!r} has no main key")
    if mods & MOD_WIN:
        raise ValueError("Windows-key combinations are reserved by the system")
    if (mods, key) in RESERVED:
        raise ValueError(f"{text} is reserved by Windows")
    return mods, key


class _Win32Backend:
    """The real thing. Tests inject a fake with the same three methods."""

    def __init__(self):
        self.user32 = ctypes.windll.user32
        self.kernel32 = ctypes.windll.kernel32

    def thread_id(self) -> int:
        msg = wintypes.MSG()  # PeekMessage creates this thread's message queue before anyone posts to it
        self.user32.PeekMessageW(ctypes.byref(msg), None, 0x0400, 0x0400, 0)
        return self.kernel32.GetCurrentThreadId()

    def register(self, hid: int, mods: int, vk: int) -> bool:
        return bool(self.user32.RegisterHotKey(None, hid, mods | MOD_NOREPEAT, vk))

    def unregister(self, hid: int) -> None:
        self.user32.UnregisterHotKey(None, hid)

    def get_message(self):
        msg = wintypes.MSG()
        r = self.user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
        if r in (0, -1):
            return None
        return msg.message, int(msg.wParam), int(msg.lParam)

    def post(self, tid: int, msg: int, wparam: int = 0) -> bool:
        return bool(self.user32.PostThreadMessageW(tid, msg, wparam, 0))

    def key_down(self, vk: int) -> bool:
        return bool(self.user32.GetAsyncKeyState(vk) & 0x8000)


class GlobalHotkeyManager:
    """Named hotkeys -> callbacks. ``bind(name, combo, on_press, on_release=None, fallbacks=())``."""

    def __init__(self, backend=None):
        self._backend = backend
        self._thread: threading.Thread | None = None
        self._tid = 0
        self._ready = threading.Event()
        self._lock = threading.RLock()
        self._ops: queue.Queue = queue.Queue()
        self._next_id = 0xB000
        self.bindings: dict[str, dict] = {}   # name -> {combo, wanted, id, ok, error, on_press, on_release}
        self._by_id: dict[int, str] = {}

    @property
    def backend(self):
        if self._backend is None:
            if not IS_WINDOWS:
                raise RuntimeError("global hotkeys need Windows")
            self._backend = _Win32Backend()
        return self._backend

    # ---- lifecycle
    def start(self) -> bool:
        with self._lock:
            if self._thread and self._thread.is_alive():
                return True
            self._ready.clear()
            self._thread = threading.Thread(target=self._loop, name="tmi-hotkeys", daemon=True)
            self._thread.start()
        return self._ready.wait(3.0)

    def stop(self) -> None:
        t = self._thread
        if t and t.is_alive() and self._tid:
            self.backend.post(self._tid, WM_QUIT)
            t.join(2.0)
        self._thread = None

    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    # ---- public API (any thread)
    def bind(self, name: str, combo: str, on_press: Callable[[], None], on_release: Callable[[], None] | None = None,
             fallbacks: tuple | list = ()) -> dict:
        candidates = [combo] + [f for f in fallbacks if f and f != combo]
        for c in candidates:
            parse_hotkey(c)  # validate on the caller's thread so bad input raises here
        return self._call("bind", name, candidates, on_press, on_release)

    def unbind(self, name: str) -> dict:
        return self._call("unbind", name)

    def status(self) -> dict:
        with self._lock:
            return {n: {"combo": b["combo"], "wanted": b["wanted"], "registered": b["ok"], "error": b["error"],
                        "fallback_used": bool(b["ok"] and b["combo"] != b["wanted"])}
                    for n, b in self.bindings.items()}

    def _call(self, *op) -> dict:
        if not self.running():
            self.start()
        done = threading.Event()
        box: dict = {}
        self._ops.put((op, done, box))
        for _ in range(20):
            if self.backend.post(self._tid, WM_APP):
                break
            time.sleep(0.02)
        if not done.wait(3.0):
            return {"ok": False, "error": "hotkey thread did not answer"}
        return box.get("result", {})

    # ---- message-loop thread
    def _loop(self) -> None:
        b = self.backend
        self._tid = b.thread_id()
        self._ready.set()
        try:
            while True:
                m = b.get_message()
                if m is None:
                    break
                msg, wparam, _ = m
                if msg == WM_APP:
                    self._drain_ops()
                elif msg == WM_HOTKEY:
                    self._fire(wparam)
        finally:
            with self._lock:
                for bnd in self.bindings.values():
                    if bnd.get("id") and bnd["ok"]:
                        try:
                            b.unregister(bnd["id"])
                        except Exception:  # noqa: BLE001
                            pass
                        bnd["ok"] = False

    def _drain_ops(self) -> None:
        while True:
            try:
                op, done, box = self._ops.get_nowait()
            except queue.Empty:
                return
            try:
                box["result"] = getattr(self, "_op_" + op[0])(*op[1:])
            except Exception as exc:  # noqa: BLE001
                box["result"] = {"ok": False, "error": str(exc)}
            done.set()

    def _op_unbind(self, name: str) -> dict:
        with self._lock:
            bnd = self.bindings.pop(name, None)
            if bnd and bnd["ok"]:
                self.backend.unregister(bnd["id"])
                self._by_id.pop(bnd["id"], None)
        return {"ok": True}

    def _op_bind(self, name, candidates, on_press, on_release) -> dict:
        self._op_unbind(name)
        errors = []
        for combo in candidates:
            mods, vk = parse_hotkey(combo)
            self._next_id += 1
            hid = self._next_id
            if self.backend.register(hid, mods, vk):
                with self._lock:
                    self.bindings[name] = {"combo": combo, "wanted": candidates[0], "id": hid, "ok": True,
                                           "error": "; ".join(errors), "vk": vk, "on_press": on_press,
                                           "on_release": on_release}
                    self._by_id[hid] = name
                if errors:
                    log.warning("hotkey %s: %s conflicted, using %s", name, candidates[0], combo)
                return {"ok": True, "combo": combo, "fallback_used": combo != candidates[0], "conflicts": errors}
            errors.append(f"{combo} is already used by another app")
        with self._lock:
            self.bindings[name] = {"combo": "", "wanted": candidates[0], "id": 0, "ok": False,
                                   "error": "; ".join(errors), "vk": 0, "on_press": on_press, "on_release": on_release}
        return {"ok": False, "error": "; ".join(errors), "conflicts": errors}

    def _fire(self, hid: int) -> None:
        with self._lock:
            name = self._by_id.get(hid)
            bnd = self.bindings.get(name or "")
        if not bnd:
            return
        cb_press, cb_release, vk = bnd["on_press"], bnd["on_release"], bnd["vk"]
        threading.Thread(target=self._safe, args=(cb_press,), daemon=True).start()
        if cb_release is not None:
            # Push-to-talk: wait (on this thread, bounded) for the main key to be released.
            end = time.monotonic() + 120
            while time.monotonic() < end and self.backend.key_down(vk):
                time.sleep(0.03)
            threading.Thread(target=self._safe, args=(cb_release,), daemon=True).start()

    @staticmethod
    def _safe(fn) -> None:
        try:
            fn()
        except Exception:  # noqa: BLE001
            log.exception("hotkey callback failed")

"""FloatingOverlayManager: a second pywebview window (frameless, always on top) at /static/overlay.html.

* Opened only by the owner (hotkey, tray, API). The app the owner was in is pinned as the target
  BEFORE the overlay shows, and focus goes back to it when the overlay is dismissed.
* While the AI acts, the overlay becomes non-activating (WS_EX_NOACTIVATE) and is shown without
  activation, so it never steals keyboard focus from the app being driven; its Stop button still works.
* Excluded from screen capture via SetWindowDisplayAffinity; when that is unsupported it is hidden
  for the duration of each capture.
* Placed on the work area of the monitor the target window is on (multi-monitor / DPI aware: native
  SetWindowPos in physical pixels).
"""
from __future__ import annotations

import ctypes
import logging
import threading
import time

from tmi.desktop_operator import win32

log = logging.getLogger(__name__)
SWP_NOACTIVATE, SWP_NOZORDER, SWP_SHOWWINDOW = 0x0010, 0x0004, 0x0040
HWND_TOPMOST = -1


class FloatingOverlayManager:
    def __init__(self, operator, webview=None, base_url: str = "", create_window=None, bootstrap=None):
        self.op = operator
        # pywebview windows run in private mode and do not share cookies: each extra window gets its own
        # one-time bootstrap link (same mechanism as the main window) -> HttpOnly session cookie.
        self.bootstrap = bootstrap
        self.webview = webview
        self.base_url = base_url.rstrip("/")
        self._create = create_window  # tests inject; default uses webview.create_window
        self.window = None
        self.region_window = None
        self.hwnd = 0
        self.visible = False
        self.mode = "expanded"
        self.prev_fg = 0
        self.excluded_from_capture = False
        self._lock = threading.RLock()
        self._loaded = threading.Event()
        operator.engine.listeners.append(self._on_engine)
        operator.capture.before.append(self._before_capture)
        operator.capture.after.append(self._after_capture)
        self._hidden_for_capture = False

    # ---- window plumbing
    def _make(self):
        cfg = self.op.settings.get("overlay") or {}
        url = self.overlay_url()
        if self.bootstrap is not None:
            try:
                url = self.bootstrap() or url
            except Exception:  # noqa: BLE001
                pass
        kw = dict(width=int(cfg.get("width") or 420), height=int(cfg.get("height") or 600), frameless=True,
                  on_top=True, easy_drag=True, resizable=True, hidden=True, background_color="#0f1512",
                  min_size=(300, 110))
        if self._create is not None:
            return self._create("TMI Overlay", url, **kw)
        return self.webview.create_window("TMI Overlay", url, **kw)

    def ensure(self):
        with self._lock:
            if self.window is not None:
                return self.window
            self.window = self._make()
            try:
                self.window.events.loaded += self._on_loaded
                self.window.events.closed += self._on_closed
            except Exception:  # noqa: BLE001
                pass
            return self.window

    def overlay_url(self) -> str:
        return f"{self.base_url}/static/overlay.html"

    def _on_loaded(self):
        try:  # after the bootstrap redirect the window shows the app: switch it to the overlay page
            cur = self.window.get_current_url() or ""
            if "/static/overlay.html" not in cur:
                self.window.load_url(self.overlay_url())
                return
        except Exception:  # noqa: BLE001
            pass
        self._loaded.set()
        if self._resolve_hwnd() and self.visible:
            self._place()  # first open: the page finished loading after show(); position it now

    def _on_closed(self):
        with self._lock:
            self.window, self.hwnd, self.visible = None, 0, False
            self._loaded.clear()

    def _resolve_hwnd(self) -> int:
        if self.hwnd:
            return self.hwnd
        try:
            native = self.window.native
            h = native.Handle
            self.hwnd = int(h.ToInt64()) if hasattr(h, "ToInt64") else int(h)
        except Exception:  # noqa: BLE001
            self.hwnd = 0
        if self.hwnd:
            self.excluded_from_capture = win32.exclude_from_capture(self.hwnd, True)
            opacity = float((self.op.settings.get("overlay") or {}).get("opacity") or 1.0)
            if opacity < 0.999:
                self._set_opacity(opacity)
        return self.hwnd

    def _set_opacity(self, opacity: float) -> None:
        try:
            u = ctypes.windll.user32
            ex = u.GetWindowLongW(self.hwnd, -20)
            u.SetWindowLongW(self.hwnd, -20, ex | 0x00080000)  # WS_EX_LAYERED
            u.SetLayeredWindowAttributes(self.hwnd, 0, int(255 * opacity), 0x2)
        except Exception:  # noqa: BLE001
            pass

    def _place(self, height: int | None = None) -> None:
        if not self._resolve_hwnd():
            return
        cfg = self.op.settings.get("overlay") or {}
        tgt = self.op.target()
        mon = win32.monitor_for_window(tgt["hwnd"]) if tgt else {}
        work = (mon or {}).get("work") or {"left": 0, "top": 0, "right": 1280, "bottom": 800}
        scale = (mon or {}).get("scale") or 1.0
        w = int((cfg.get("width") or 420) * scale)
        h = int((height or (cfg.get("height") if self.mode == "expanded" else cfg.get("compact_height")) or 600) * scale)
        if cfg.get("x") is not None and cfg.get("y") is not None:
            x, y = int(cfg["x"]), int(cfg["y"])
        else:
            x, y = work["right"] - w - int(16 * scale), work["bottom"] - h - int(16 * scale)
        try:
            ctypes.windll.user32.SetWindowPos(self.hwnd, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE)
        except Exception:  # noqa: BLE001
            pass

    # ---- owner actions
    def show(self, activate: bool = True, mode: str | None = None) -> dict:
        """Owner opened the overlay (hotkey/tray): pin the current app, then show over it."""
        fg = win32.foreground()
        if fg and win32.pid_of(fg) != __import__("os").getpid():
            self.prev_fg = fg
        self.op.open_over_active()
        self.ensure()
        if mode:
            self.mode = mode
        self._loaded.wait(10)
        self._place()
        try:
            if activate:
                self.window.show()
                if self.hwnd:
                    win32.set_foreground(self.hwnd, timeout=1.0)
            elif self.hwnd:
                win32.show_no_activate(self.hwnd)
            else:
                self.window.show()
        except Exception as exc:  # noqa: BLE001
            log.warning("overlay show failed: %s", exc)
        self.visible = True
        self.js("window.TMIOverlay && TMIOverlay.opened()")
        return self.status()

    def toggle(self) -> dict:
        if self.visible:
            return self.dismiss()
        return self.show()

    def dismiss(self, restore_focus: bool = True) -> dict:
        try:
            if self.window is not None:
                self.window.hide()
        except Exception:  # noqa: BLE001
            pass
        self.visible = False
        target = self.op.target()
        back = (target or {}).get("hwnd") or self.prev_fg
        if restore_focus and back and win32.is_window(back) and not self.op.engine.state["active"]:
            win32.set_foreground(back, timeout=1.0)
        self.op.release_target()
        return self.status()

    def set_mode(self, mode: str) -> dict:
        if mode not in ("compact", "expanded"):
            raise ValueError("mode must be compact or expanded")
        self.mode = mode
        if self.visible:
            self._place()
        return self.status()

    def ptt(self, down: bool) -> None:
        if down and not self.visible:
            self.show(activate=True)
        self.js(f"window.TMIOverlay && TMIOverlay.ptt({'true' if down else 'false'})")

    def js(self, code: str) -> None:
        try:
            if self.window is not None and self._loaded.is_set():
                self.window.evaluate_js(code)
        except Exception:  # noqa: BLE001
            pass

    # ---- region selection (full-screen picker over a display capture)
    def open_region_picker(self, capture: dict) -> dict:
        r = capture["rect"]
        url = f"{self.base_url}/static/overlay.html?mode=region&cap={capture['id']}"
        boot = None
        if self.bootstrap is not None:
            try:
                boot = self.bootstrap()
            except Exception:  # noqa: BLE001
                boot = None
        kw = dict(width=r["width"], height=r["height"], x=r["left"], y=r["top"], frameless=True, on_top=True,
                  easy_drag=False, resizable=False, background_color="#000000")
        if self.region_window is not None:
            self.close_region_picker()
        win = (self._create or self.webview.create_window)("TMI Region", boot or url, **kw)
        if boot:
            def _go(w=win, target=url):
                try:
                    if "mode=region" not in (w.get_current_url() or ""):
                        w.load_url(target)
                except Exception:  # noqa: BLE001
                    pass
            try:
                win.events.loaded += _go
            except Exception:  # noqa: BLE001
                pass
        self.region_window = win
        return {"opened": True, "capture_id": capture["id"]}

    def close_region_picker(self) -> None:
        w, self.region_window = self.region_window, None
        if w is not None:
            try:
                w.destroy()
            except Exception:  # noqa: BLE001
                pass

    # ---- engine + capture hooks
    def _on_engine(self, state: dict) -> None:
        if not self.hwnd:
            return
        win32.set_no_activate(self.hwnd, bool(state.get("active")))
        if state.get("active") and not self.visible:
            self.mode = "compact"
            self._place()
            win32.show_no_activate(self.hwnd)
            self.visible = True
        self.js(f"window.TMIOverlay && TMIOverlay.engine({'true' if state.get('active') else 'false'})")

    def _before_capture(self) -> None:
        if self.visible and self.hwnd and not self.excluded_from_capture:
            ctypes.windll.user32.ShowWindow(self.hwnd, 0)
            self._hidden_for_capture = True
            time.sleep(0.12)

    def _after_capture(self) -> None:
        if self._hidden_for_capture and self.hwnd:
            win32.show_no_activate(self.hwnd)
            self._hidden_for_capture = False

    def status(self) -> dict:
        return {"available": True, "visible": self.visible, "mode": self.mode, "hwnd": self.hwnd,
                "excluded_from_capture": self.excluded_from_capture,
                "region_picker": self.region_window is not None}

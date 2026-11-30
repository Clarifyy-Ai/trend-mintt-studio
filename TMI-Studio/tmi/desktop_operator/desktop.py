"""Desktop shell wiring (called by tmi.webapp after the main pywebview window is created):
global hotkeys, tray icon, the floating overlay and keep-running-in-background."""
from __future__ import annotations

import logging
import os
import threading

log = logging.getLogger(__name__)


class DesktopShell:
    def __init__(self, operator, webview, main_window, base_url: str, app=None):
        self.op = operator
        self.app = app
        self.webview = webview
        self.main = main_window
        self.base_url = base_url.rstrip("/")
        self.quitting = False
        from tmi.desktop_operator.hotkey import GlobalHotkeyManager
        from tmi.desktop_operator.overlay import FloatingOverlayManager
        self.overlay = FloatingOverlayManager(operator, webview, self.base_url, bootstrap=self._bootstrap_url)
        self.hotkeys = GlobalHotkeyManager()
        operator.overlay = self.overlay
        operator.hotkeys = self.hotkeys
        operator.shell = self
        self.tray = None

    def _bootstrap_url(self) -> str | None:
        """A fresh one-time link for an extra window, only after the main window used its own."""
        st = getattr(self.app, "state", None)
        if st is None or not getattr(st, "bootstrap_used", False):
            return None
        import secrets
        st.bootstrap_token = secrets.token_urlsafe(32)
        st.bootstrap_used = False
        return f"{self.base_url}/?tmi_bootstrap={st.bootstrap_token}"

    # ---- hotkeys
    def bind_hotkeys(self) -> dict:
        s = self.op.settings
        out = {}
        if not s.get("hotkeys_enabled", True):
            for n in ("overlay", "ptt", "stop"):
                self.hotkeys.unbind(n)
            return {"disabled": True}
        out["overlay"] = self.hotkeys.bind("overlay", s.get("hotkey"), self.overlay.toggle,
                                           fallbacks=s.get("hotkey_fallbacks") or [])
        if s.get("ptt_hotkey"):
            out["ptt"] = self.hotkeys.bind("ptt", s.get("ptt_hotkey"), lambda: self.overlay.ptt(True),
                                           on_release=lambda: self.overlay.ptt(False))
        for name, res in out.items():
            if not res.get("ok"):
                log.warning("hotkey %s not registered: %s", name, res.get("error"))
        return out

    def _engine_hotkey(self, state: dict) -> None:
        """Stop hotkey exists only while the AI is acting (so it never steals the key otherwise)."""
        combo = self.op.settings.get("stop_hotkey")
        if not combo:
            return
        threading.Thread(target=(lambda: self.hotkeys.bind("stop", combo, self.op.stop_all)) if state.get("active")
                         else (lambda: self.hotkeys.unbind("stop")), daemon=True).start()

    # ---- main window
    def show_main(self) -> None:
        try:
            self.main.show()
            self.main.restore()
        except Exception:  # noqa: BLE001
            pass

    def quit(self) -> None:
        self.quitting = True
        try:
            self.op.stop_all()
        except Exception:  # noqa: BLE001
            pass
        self.hotkeys.stop()
        for w in list(getattr(self.webview, "windows", []) or []):
            try:
                w.destroy()
            except Exception:  # noqa: BLE001
                pass

    def _on_closing(self):
        """Keep running in the background (tray) instead of quitting, when the owner chose that."""
        if self.quitting or not self.op.settings.get("keep_running_in_background"):
            if not self.quitting:
                self.quitting = True
                self.hotkeys.stop()
                if self.tray:
                    self.tray.stop()
                for w in list(getattr(self.webview, "windows", []) or []):
                    if w is not self.main:
                        try:
                            w.destroy()
                        except Exception:  # noqa: BLE001
                            pass
            return True
        try:
            self.main.hide()
        except Exception:  # noqa: BLE001
            pass
        if self.tray:
            self.tray.notify("TMI is still running. Press " + (self.op.settings.get("hotkey") or "the hotkey")
                             + " over any app.")
        return False

    def start(self) -> "DesktopShell":
        self.op.start()
        try:
            self.main.events.closing += self._on_closing
        except Exception:  # noqa: BLE001
            pass
        self.op.engine.listeners.append(self._engine_hotkey)
        try:
            self.hotkeys.start()
            self.bind_hotkeys()
        except Exception as exc:  # noqa: BLE001
            log.warning("global hotkeys unavailable: %s", exc)
        if self.op.settings.get("tray_enabled", True):
            from tmi.desktop_operator.tray import TrayManager
            self.tray = TrayManager(self.op, self.show_main, self.overlay.toggle, self.quit)
            if not self.tray.start():
                log.warning("tray unavailable: %s", self.tray.error)
            self.op.tray = self.tray
        return self


def attach(webview, main_window, app, base_url: str):
    """Best effort: any failure leaves the normal app untouched."""
    if os.name != "nt" or os.environ.get("TMI_OPERATOR_DISABLED") == "1":
        return None
    try:
        op = getattr(app.state, "operator", None)
        if op is None:
            from tmi.desktop_operator.service import get_operator
            op = get_operator(app.state.studio)
        return DesktopShell(op, webview, main_window, base_url, app=app).start()
    except Exception:  # noqa: BLE001
        log.exception("desktop operator shell failed to start")
        return None

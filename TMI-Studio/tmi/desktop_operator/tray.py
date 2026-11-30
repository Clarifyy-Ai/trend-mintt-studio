"""System tray icon (pystray) + optional start-with-Windows (HKCU Run key, owner-toggled only)."""
from __future__ import annotations

import logging
import sys
import threading
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "TMIStudio"


def startup_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --background'
    exe = Path(sys.executable)
    pyw = exe.with_name("pythonw.exe")
    return f'"{pyw if pyw.is_file() else exe}" -m tmi.webapp --background'


def get_autostart(winreg=None) -> bool:
    try:
        winreg = winreg or __import__("winreg")
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as k:
            winreg.QueryValueEx(k, RUN_VALUE)
            return True
    except OSError:
        return False
    except Exception:  # noqa: BLE001
        return False


def set_autostart(enabled: bool, winreg=None, command: str | None = None) -> bool:
    """Only called from the owner's settings toggle. Per-user (HKCU), never elevated."""
    winreg = winreg or __import__("winreg")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        if enabled:
            winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_SZ, command or startup_command())
        else:
            try:
                winreg.DeleteValue(k, RUN_VALUE)
            except FileNotFoundError:
                pass
    return get_autostart(winreg)


def _icon_image():
    from PIL import Image, ImageDraw
    try:
        from tmi.paths import brand_logo
        p = brand_logo()
        if p and Path(p).is_file():
            return Image.open(p).convert("RGBA").resize((64, 64))
    except Exception:  # noqa: BLE001
        pass
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, 62, 62), 14, fill=(31, 143, 95, 255))
    d.text((14, 20), "TMI", fill=(255, 255, 255, 255))
    return img


class TrayManager:
    """Menu: Open TMI / Overlay / Pause screen access / Stop all control / Quit."""

    def __init__(self, operator, on_open: Callable[[], None], on_overlay: Callable[[], None],
                 on_quit: Callable[[], None]):
        self.op = operator
        self.on_open, self.on_overlay, self.on_quit = on_open, on_overlay, on_quit
        self.icon = None
        self.running = False
        self.error = ""

    def start(self) -> bool:
        try:
            import pystray
        except Exception as exc:  # noqa: BLE001
            self.error = f"pystray not installed ({exc})"
            return False
        item, menu = pystray.MenuItem, pystray.Menu

        def paused(_item):
            return self.op.permissions.paused

        def toggle_pause(_icon, _item):
            self.op.permissions.set_paused(not self.op.permissions.paused)
            if self.op.permissions.paused:
                self.op.stop_all()

        self.icon = pystray.Icon("tmi_studio", _icon_image(), "TMI Studio", menu(
            item("Open TMI Studio", lambda *_: self.on_open(), default=True),
            item("Overlay (" + (self.op.settings.get("hotkey") or "") + ")", lambda *_: self.on_overlay()),
            item("Pause screen access", toggle_pause, checked=paused),
            item("Stop all control", lambda *_: self.op.stop_all()),
            menu.SEPARATOR,
            item("Quit", lambda *_: self._quit()),
        ))
        try:
            self.icon.run_detached()
            self.running = True
        except Exception:  # noqa: BLE001 - some pystray backends only support run() on a thread
            threading.Thread(target=self.icon.run, daemon=True, name="tmi-tray").start()
            self.running = True
        return True

    def notify(self, text: str, title: str = "TMI Studio") -> None:
        try:
            if self.icon is not None:
                self.icon.notify(text, title)
        except Exception:  # noqa: BLE001
            pass

    def _quit(self) -> None:
        self.stop()
        self.on_quit()

    def stop(self) -> None:
        if self.icon is not None:
            try:
                self.icon.stop()
            except Exception:  # noqa: BLE001
                pass
        self.running = False

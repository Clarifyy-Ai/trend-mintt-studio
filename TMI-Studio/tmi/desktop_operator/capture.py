"""ScreenCaptureManager: on-demand window / display / region captures (mss, PIL ImageGrab fallback).

Captures are PNGs under <data>/desktop_operator/captures/<session>/ and are registered by id with
the screen rectangle they cover, so OCR boxes can be mapped back to screen coordinates and stale
captures can be rejected. Retention: delete_after_task (default) | keep_24h | keep.
Nothing is captured in the background; the overlay window excludes itself from capture
(SetWindowDisplayAffinity) or is hidden for the shot by the ``before``/``after`` hooks.
"""
from __future__ import annotations

import shutil
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

from tmi.desktop_operator import win32

MAX_CAPTURES_KEPT = 200


class CaptureError(RuntimeError):
    pass


def _grab_mss(rect: dict):
    import mss
    from PIL import Image
    factory = getattr(mss, "MSS", None) or mss.mss
    with factory() as s:
        shot = s.grab({"left": rect["left"], "top": rect["top"], "width": rect["width"], "height": rect["height"]})
        return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def _grab_pil(rect: dict):
    from PIL import ImageGrab
    return ImageGrab.grab(bbox=(rect["left"], rect["top"], rect["left"] + rect["width"], rect["top"] + rect["height"]),
                          all_screens=True)


def print_window(hwnd: int):
    """The window's own pixels even when it is covered by other windows (PrintWindow with
    PW_RENDERFULLCONTENT, needed for DirectComposition/WinUI apps). None when unsupported/blank."""
    import ctypes

    import win32gui
    import win32ui
    from PIL import Image
    r = win32.window_rect(hwnd)        # visible frame (DWM bounds)
    wr = win32gui.GetWindowRect(hwnd)  # full rect incl. invisible resize borders
    w, h = wr[2] - wr[0], wr[3] - wr[1]
    if w <= 0 or h <= 0:
        return None
    hdc = win32gui.GetWindowDC(hwnd)
    src = win32ui.CreateDCFromHandle(hdc)
    mem = src.CreateCompatibleDC()
    bmp = win32ui.CreateBitmap()
    try:
        bmp.CreateCompatibleBitmap(src, w, h)
        mem.SelectObject(bmp)
        ok = ctypes.windll.user32.PrintWindow(hwnd, mem.GetSafeHdc(), 2)
        if not ok:
            return None
        info = bmp.GetInfo()
        img = Image.frombuffer("RGB", (info["bmWidth"], info["bmHeight"]), bmp.GetBitmapBits(True), "raw", "BGRX", 0, 1)
    finally:
        win32gui.DeleteObject(bmp.GetHandle())
        mem.DeleteDC()
        src.DeleteDC()
        win32gui.ReleaseDC(hwnd, hdc)
    img = img.crop((r["left"] - wr[0], r["top"] - wr[1], r["left"] - wr[0] + r["width"], r["top"] - wr[1] + r["height"]))
    if img.getextrema() in (((0, 0), (0, 0), (0, 0)),):
        return None  # all black: the app does not render through PrintWindow
    return img


def default_grabber(rect: dict):
    try:
        return _grab_mss(rect)
    except Exception:  # noqa: BLE001 - mss missing / failed: Pillow can do it too
        return _grab_pil(rect)


class ScreenCaptureManager:
    def __init__(self, root: Path | None, settings=None, grabber: Callable | None = None):
        self.root = (Path(root) if root else Path("data")) / "desktop_operator" / "captures"
        self.data_root = Path(root) if root else Path("data")
        self.settings = settings
        self.grabber = grabber or default_grabber
        # Window scope: PrintWindow first (works while covered); injected grabbers (tests) skip it.
        self.window_grabber = print_window if grabber is None and win32.IS_WINDOWS else None
        self.before: list[Callable[[], None]] = []   # e.g. hide overlay if it cannot exclude itself
        self.after: list[Callable[[], None]] = []
        self._lock = threading.RLock()
        self._items: dict[str, dict] = {}

    # ---- capture
    def _rect_for(self, scope: str, hwnd: int = 0, region: dict | None = None, monitor: int | None = None) -> dict:
        if scope == "window":
            if not win32.is_window(hwnd):
                raise CaptureError("window is gone")
            if win32.is_minimized(hwnd):
                raise CaptureError("window is minimized; restore it first")
            r = win32.window_rect(hwnd)
        elif scope == "display":
            mons = win32.monitors()
            if not mons:
                raise CaptureError("no displays found")
            if monitor is None and hwnd:
                m = win32.monitor_for_window(hwnd)
                r = m.get("rect") or mons[0]["rect"]
            else:
                idx = max(1, min(len(mons), int(monitor or 1)))
                r = mons[idx - 1]["rect"]
        elif scope == "region":
            if not region:
                raise CaptureError("region needs left, top, width, height")
            r = {k: int(region[k]) for k in ("left", "top", "width", "height")}
        else:
            raise CaptureError("scope must be window, display or region")
        if r["width"] <= 0 or r["height"] <= 0:
            raise CaptureError("nothing to capture (empty rectangle)")
        vs = win32.virtual_screen()
        if vs["width"]:  # clip to the virtual desktop (multi-monitor aware)
            left, top = max(r["left"], vs["left"]), max(r["top"], vs["top"])
            right = min(r["left"] + r["width"], vs["left"] + vs["width"])
            bottom = min(r["top"] + r["height"], vs["top"] + vs["height"])
            if right <= left or bottom <= top:
                raise CaptureError("rectangle is off screen")
            r = {"left": left, "top": top, "width": right - left, "height": bottom - top}
        return r

    def capture(self, scope: str = "window", hwnd: int = 0, region: dict | None = None, monitor: int | None = None,
                session: str = "adhoc", meta: dict | None = None) -> dict:
        if win32.desktop_locked():
            raise CaptureError("the PC is locked; screen capture is not possible until it is unlocked")
        rect = self._rect_for(scope, hwnd, region, monitor)
        for fn in self.before:
            try:
                fn()
            except Exception:  # noqa: BLE001
                pass
        try:
            img = None
            if scope == "window" and self.window_grabber is not None:
                try:
                    img = self.window_grabber(hwnd)
                except Exception:  # noqa: BLE001 - fall back to a screen grab of the rectangle
                    img = None
            if img is not None and tuple(img.size) != (rect["width"], rect["height"]):
                img = img.resize((rect["width"], rect["height"]))
            if img is None:
                img = self.grabber(rect)
        finally:
            for fn in self.after:
                try:
                    fn()
                except Exception:  # noqa: BLE001
                    pass
        cid = "cap_" + uuid.uuid4().hex[:12]
        safe_session = "".join(c for c in str(session) if c.isalnum() or c in "-_")[:40] or "adhoc"
        folder = self.root / safe_session
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{cid}.png"
        img.save(str(path))
        item = {"id": cid, "path": str(path), "scope": scope, "rect": rect, "hwnd": int(hwnd or 0),
                "window_rect": win32.window_rect(hwnd) if hwnd else None, "title": win32.title(hwnd) if hwnd else "",
                "size": list(img.size), "created": time.time(), "session": safe_session, **(meta or {})}
        item["url"] = f"/api/v1/operator/captures/{cid}/image"
        with self._lock:
            self._items[cid] = item
            if len(self._items) > MAX_CAPTURES_KEPT:
                for old in sorted(self._items.values(), key=lambda x: x["created"])[: len(self._items) - MAX_CAPTURES_KEPT]:
                    self._delete(old["id"])
        return dict(item)

    def crop(self, capture_id: str, region: dict, session: str | None = None) -> dict:
        """Region selection drawn on a display capture: crop it (no new screen grab)."""
        from PIL import Image
        src = self.get(capture_id)
        x, y = int(region["left"]), int(region["top"])
        w, h = int(region["width"]), int(region["height"])
        if w < 4 or h < 4:
            raise CaptureError("region too small")
        with Image.open(src["path"]) as im:
            img = im.crop((x, y, min(im.width, x + w), min(im.height, y + h)))
        cid = "cap_" + uuid.uuid4().hex[:12]
        folder = self.root / (session or src["session"])
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{cid}.png"
        img.save(str(path))
        rect = {"left": src["rect"]["left"] + x, "top": src["rect"]["top"] + y, "width": img.width, "height": img.height}
        item = {**src, "id": cid, "path": str(path), "scope": "region", "rect": rect, "size": list(img.size),
                "created": src["created"], "parent": capture_id}
        item["url"] = f"/api/v1/operator/captures/{cid}/image"
        with self._lock:
            self._items[cid] = item
        return dict(item)

    def get(self, capture_id: str) -> dict:
        with self._lock:
            item = self._items.get(capture_id)
        if not item or not Path(item["path"]).is_file():
            raise CaptureError(f"unknown or deleted capture '{capture_id}'")
        return dict(item)

    def age(self, capture_id: str) -> float:
        return time.time() - self.get(capture_id)["created"]

    def list(self) -> list[dict]:
        with self._lock:
            return [dict(v) for v in sorted(self._items.values(), key=lambda x: x["created"])]

    # ---- retention
    def _delete(self, cid: str) -> None:
        item = self._items.pop(cid, None)
        if item:
            Path(item["path"]).unlink(missing_ok=True)

    def cleanup_session(self, session: str, force: bool = False) -> int:
        retention = (self.settings.get("capture_retention") if self.settings else None) or "delete_after_task"
        if retention != "delete_after_task" and not force:
            return 0
        with self._lock:
            ids = [k for k, v in self._items.items() if v["session"] == session]
            for k in ids:
                self._delete(k)
        folder = self.root / session
        if folder.is_dir() and not any(folder.iterdir()):
            shutil.rmtree(folder, ignore_errors=True)
        return len(ids)

    def purge_old(self, max_age_s: float | None = None) -> int:
        """Startup sweep: delete_after_task/keep_24h leftovers older than 24 h (keep = never)."""
        retention = (self.settings.get("capture_retention") if self.settings else None) or "delete_after_task"
        if retention == "keep" and max_age_s is None:
            return 0
        limit = time.time() - (max_age_s if max_age_s is not None else 24 * 3600)
        n = 0
        if self.root.is_dir():
            for p in self.root.rglob("cap_*.png"):
                try:
                    if p.stat().st_mtime < limit:
                        p.unlink()
                        n += 1
                except OSError:
                    pass
        with self._lock:
            for k in [k for k, v in self._items.items() if not Path(v["path"]).is_file()]:
                self._items.pop(k, None)
        return n

    def delete_all(self) -> int:
        with self._lock:
            ids = list(self._items)
            for k in ids:
                self._delete(k)
        return len(ids)

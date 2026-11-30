"""ActiveWindowTracker + ScreenContextBuilder.

The tracker remembers the last foreground window that is NOT TMI itself, so pressing the hotkey
(which brings the overlay forward) still targets the app the owner was using. The builder reads
only that one window: title, process, monitor/DPI, focused element, a bounded UIA subtree,
visible + selected text, optional OCR and capture. Excluded/private apps and system security
windows are never read: their context is just ``{"excluded": true}``.
"""
from __future__ import annotations

import os
import threading
import time
import uuid

from tmi.desktop_operator import uia as U
from tmi.desktop_operator import win32
from tmi.tools.desktop_control import is_blocked

CACHE_S = 2.0


def window_identity(hwnd: int) -> dict:
    pid = win32.pid_of(hwnd)
    return {"hwnd": int(hwnd), "title": win32.title(hwnd), "pid": pid, "process": win32.process_name(pid),
            "class_name": win32.class_name(hwnd)}


class ActiveWindowTracker:
    def __init__(self, own_pids: set[int] | None = None, poll_s: float = 0.4, ident=window_identity,
                 foreground=win32.foreground):
        self.own_pids = set(own_pids or {os.getpid()})
        self.poll_s = poll_s
        self._ident = ident
        self._foreground = foreground
        self._last: dict | None = None
        self._pinned: dict | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="tmi-active-window", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.poll_s):
            try:
                self.observe()
            except Exception:  # noqa: BLE001
                pass

    def observe(self) -> dict | None:
        """Look at the foreground window now; remember it when it is an external app."""
        hwnd = self._foreground()
        if not hwnd:
            return None
        ident = self._ident(hwnd)
        if ident["pid"] in self.own_pids or not ident["title"]:
            return None
        ident["seen"] = time.time()
        with self._lock:
            self._last = ident
        return ident

    def pin(self, ident: dict | None) -> None:
        """Freeze the target (set when the overlay opens over an app)."""
        with self._lock:
            self._pinned = dict(ident) if ident else None

    def target(self) -> dict | None:
        """Pinned target if still alive, else the current external foreground, else the last one seen."""
        with self._lock:
            pinned = self._pinned
        if pinned and win32.is_window(pinned["hwnd"]):
            return dict(pinned)
        now = self.observe()
        if now:
            return now
        with self._lock:
            last = self._last
        if last and win32.is_window(last["hwnd"]):
            return dict(last)
        return None


class ScreenContextBuilder:
    def __init__(self, settings, permissions, capture=None, ocr=None, uia_backend=None, apps=None):
        self.settings = settings
        self.permissions = permissions
        self.capture = capture
        self.ocr = ocr
        self._uia = uia_backend
        self.apps = apps
        self._lock = threading.RLock()
        self._cache: dict[tuple, dict] = {}
        self.refs: dict[str, dict] = {}   # context id -> {ref: element}
        self.latest: dict | None = None

    @property
    def uia(self):
        if self._uia is None:
            self._uia = U.UIABackend()
        return self._uia

    def excluded(self, ident: dict) -> str:
        if is_blocked(ident.get("title", ""), ident.get("process", "")):
            return "system or security window"
        if self.settings.is_excluded(ident.get("process", ""), ident.get("title", "")):
            return "private app (excluded list)"
        return ""

    def summary(self, ident: dict) -> str:
        app = self.apps.name_for(ident) if self.apps else (ident.get("process") or "App")
        title = ident.get("title") or ""
        return f"{app} — {title}" if title and app.lower() not in title.lower()[:len(app) + 2] else (title or app)

    def build(self, ident: dict | None, *, tree: bool = True, ocr: bool = False, capture: bool = False,
              session: str = "adhoc", max_nodes: int | None = None) -> dict:
        now = time.time()
        base = {"id": "ctx_" + uuid.uuid4().hex[:10], "timestamp": now, "locked": win32.desktop_locked(),
                "screen_access_paused": self.permissions.paused, "dpi_awareness": win32.dpi_awareness()}
        if self.permissions.paused:
            return {**base, "error": "Screen access is paused by the owner."}
        if not ident:
            return {**base, "error": "No app window is active. Click the app you want help with, then try again."}
        hwnd = ident["hwnd"]
        if not win32.is_window(hwnd):
            return {**base, "error": "That window has closed."}
        why = self.excluded(ident)
        out = {**base, "hwnd": hwnd, "title": ident.get("title", ""), "process": ident.get("process", ""),
               "pid": ident.get("pid", 0)}
        if why:
            self.permissions.audit("context.refused", app=ident.get("process", ""), reason=why)
            return {**out, "title": "(hidden)", "excluded": True, "reason": why,
                    "summary": f"{ident.get('process') or 'This app'} is private — TMI never reads it."}
        mon = win32.monitor_for_window(hwnd)
        out.update({"summary": self.summary(ident), "app": self.apps.adapter_for(ident).name if self.apps else "generic",
                    "rect": win32.window_rect(hwnd), "minimized": win32.is_minimized(hwnd),
                    "monitor": mon, "dpi": win32.dpi_for_window(hwnd),
                    "scale": round(win32.dpi_for_window(hwnd) / 96.0, 2), "monitors": len(win32.monitors()),
                    "permission": self.permissions.mode(ident.get("process", ""))})
        if out["locked"]:
            out["note"] = "The PC is locked: UI text may be readable but nothing can be captured or typed."
        if tree:
            key = (hwnd, ident.get("title", ""), max_nodes)
            with self._lock:
                cached = self._cache.get(key)
            if cached and now - cached["t"] < CACHE_S:
                nodes, refs, truncated, text = cached["nodes"], cached["refs"], cached["trunc"], cached["text"]
            else:
                root = self.uia.element_for_hwnd(hwnd)
                nodes, refs, truncated = U.walk(self.uia, root, max_nodes or self.settings.get("uia_max_nodes", 150),
                                                self.settings.get("uia_max_depth", 7))
                text = U.visible_text(self.uia, refs, nodes)
                with self._lock:
                    self._cache = {key: {"t": now, "nodes": nodes, "refs": refs, "trunc": truncated, "text": text}}
            named = sum(1 for n in nodes if n["name"])
            out.update({"tree": nodes, "truncated": truncated, "visible_text": text,
                        "uia_quality": "good" if named >= 8 else ("partial" if named >= 3 else "poor")})
            dialogs = [n["name"] for n in nodes if n["type"] == "Window" and n["depth"] >= 1 and n["name"]
                       and n["name"] != ident.get("title")]
            popup = win32.enabled_popup(hwnd)
            if popup:
                dialogs.append(win32.title(popup) or "dialog")
            if dialogs:
                out["dialog"] = dialogs[0][:120]
                out["dialog_hint"] = ("A dialog is open in this app; keyboard input goes to it. Read it and answer it "
                                      "(or ask the owner) before typing.")
            if out["uia_quality"] == "poor":
                out["hint"] = ("This app exposes little UI Automation (custom-drawn UI). Use OCR (screen_ocr) "
                               "and keyboard shortcuts; visual understanding needs a vision model.")
            with self._lock:
                self.refs[out["id"]] = refs
                for old in list(self.refs)[:-20]:
                    self.refs.pop(old, None)
        out["focused"], out["selected_text"] = self._focused(ident)
        if self.apps:
            try:
                extra = self.apps.adapter_for(ident).describe(ident)
                if extra:
                    out["app_state"] = extra
            except Exception as exc:  # noqa: BLE001
                out["app_state"] = {"error": str(exc)[:200]}
        if (ocr or capture) and self.capture is not None and not out["locked"]:
            try:
                cap = self.capture.capture("window", hwnd, session=session)
                out["capture"] = {"id": cap["id"], "url": cap["url"], "rect": cap["rect"], "size": cap["size"]}
                if ocr and self.ocr is not None and self.ocr.available():
                    res = self.ocr.recognize(cap["path"], cap["rect"])
                    out["ocr"] = {"text": res["text"][:6000], "lines": len(res["lines"]), "capture_id": cap["id"]}
            except Exception as exc:  # noqa: BLE001
                out["capture_error"] = str(exc)[:200]
        self.permissions.audit("context.read", app=ident.get("process", ""), title=ident.get("title", ""),
                               ocr=bool(ocr), capture=bool(capture or ocr))
        self.latest = out
        return out

    def _focused(self, ident: dict) -> tuple[dict | None, str]:
        try:
            el = self.uia.focused()
            if el is None:
                return None, ""
            i = self.uia.info(el)
            if i["pid"] != ident.get("pid"):
                return None, ""
            secret = i["is_password"] or bool(U.SECRET_NAME.search(i["name"] or ""))
            f = {"name": i["name"][:120], "type": i["control_type"],
                 "automation_id": i["automation_id"][:60]}
            if secret:
                f["secret"] = True
                return f, ""
            return f, (self.uia.selection_text(el) or "")[:4000]
        except Exception:  # noqa: BLE001
            return None, ""

    def element(self, context_id: str, ref: str):
        with self._lock:
            refs = self.refs.get(context_id) or {}
        return refs.get(ref)

    def invalidate(self) -> None:
        with self._lock:
            self._cache.clear()

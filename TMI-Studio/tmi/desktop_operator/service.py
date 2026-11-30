"""DesktopOperator: wires tracker, context, capture, OCR, vision, permissions, apps and the action
engine together, and is what the HTTP routes, the orchestrator tools, the overlay and the tray use."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from tmi.desktop_operator import win32
from tmi.desktop_operator.actions import ComputerActionEngine
from tmi.desktop_operator.apps import ApplicationRegistry
from tmi.desktop_operator.capture import ScreenCaptureManager
from tmi.desktop_operator.context import ActiveWindowTracker, ScreenContextBuilder, window_identity
from tmi.desktop_operator.ocr import OCRService
from tmi.desktop_operator.permissions import PermissionManager
from tmi.desktop_operator.settings import OperatorSettings
from tmi.desktop_operator.vision_service import VisionAnalysisService

AGENT_ID = "screen_aware"


class DesktopOperator:
    def __init__(self, data_dir: Path | str | None = None, studio=None, *, uia_backend=None, inputs=None,
                 grabber=None, ocr=None, vision=None, ident=window_identity, tracker=None, start_threads=False):
        self.studio = studio
        self.ident = ident
        if data_dir is None and studio is not None:
            data_dir = studio.settings.data_dir
        self.data_dir = Path(data_dir) if data_dir else None
        self.dpi_awareness = win32.ensure_dpi_aware()
        self.settings = OperatorSettings(self.data_dir)
        self.permissions = PermissionManager(self.data_dir, self.settings)
        self.capture = ScreenCaptureManager(self.data_dir, self.settings, grabber=grabber)
        self.ocr = ocr or OCRService(self.settings.get("ocr_language") or "")
        self.vision = vision or VisionAnalysisService(studio)
        self.apps = ApplicationRegistry(uia_backend)
        self.contexts = ScreenContextBuilder(self.settings, self.permissions, self.capture, self.ocr, uia_backend,
                                             self.apps)
        self.tracker = tracker or ActiveWindowTracker({os.getpid()}, ident=ident)
        self.engine = ComputerActionEngine(self.permissions, self.contexts, self.apps, capture=self.capture,
                                           ocr=self.ocr, uia_backend=uia_backend, inputs=inputs,
                                           settings=self.settings, ident=ident, data_root=self.data_dir)
        self.overlay = None   # FloatingOverlayManager, attached by the desktop shell
        self.hotkeys = None   # GlobalHotkeyManager
        self.tray = None
        self.orchestrator = None
        self.tasks: dict[str, dict] = {}   # orchestrator tasks started from the overlay
        self._janitor: threading.Thread | None = None
        try:
            self.capture.purge_old()
        except Exception:  # noqa: BLE001
            pass
        if start_threads:
            self.start()

    def start(self) -> None:
        self.tracker.start()
        if self._janitor is None:
            self._janitor = threading.Thread(target=self._janitor_loop, name="tmi-operator-janitor", daemon=True)
            self._janitor.start()

    # ---- target
    def target(self) -> dict | None:
        return self.tracker.target()

    def open_over_active(self) -> dict | None:
        """Hotkey pressed: remember the app the owner is in (before the overlay takes focus)."""
        ident = self.tracker.observe() or self.tracker.target()
        self.tracker.pin(ident)
        self.contexts.invalidate()
        return ident

    def release_target(self) -> None:
        self.tracker.pin(None)

    def chip(self) -> dict:
        t = self.target()
        if not t:
            return {"label": "No app selected", "hwnd": 0}
        why = self.contexts.excluded(t)
        if why:
            return {"label": f"{t.get('process') or 'App'} (private — not read)", "hwnd": t["hwnd"], "excluded": True}
        return {"label": self.contexts.summary(t)[:80], "hwnd": t["hwnd"], "process": t.get("process", ""),
                "app": self.apps.adapter_for(t).name, "permission": self.permissions.mode(t.get("process", ""))}

    # ---- read
    def context(self, hwnd: int = 0, *, tree: bool = True, ocr: bool = False, capture: bool = False,
                session: str = "adhoc", max_nodes: int | None = None) -> dict:
        ident = self.ident(hwnd) if hwnd else self.target()
        return self.contexts.build(ident, tree=tree, ocr=ocr, capture=capture, session=session, max_nodes=max_nodes)

    def capture_now(self, scope: str = "window", hwnd: int = 0, region: dict | None = None, monitor: int | None = None,
                    session: str = "adhoc") -> dict:
        if self.permissions.paused:
            raise PermissionError("screen access is paused by the owner")
        ident = self.ident(hwnd) if hwnd else self.target()
        if ident and scope == "window" and self.contexts.excluded(ident):
            raise PermissionError("that app is private/excluded; it is never captured")
        if scope != "window":
            self._check_display_privacy(scope, region, monitor, ident)
        cap = self.capture.capture(scope, (ident or {}).get("hwnd", 0), region=region, monitor=monitor, session=session)
        self.permissions.audit("capture", scope=scope, app=(ident or {}).get("process", ""), capture=cap["id"])
        return cap

    def _check_display_privacy(self, scope, region, monitor, ident) -> None:
        """A display/region shot must not include an excluded app's visible window."""
        rect = self.capture._rect_for(scope, (ident or {}).get("hwnd", 0), region, monitor)
        for h in win32.top_level_windows():
            if win32.is_minimized(h):
                continue
            i = self.ident(h)
            if i["pid"] == os.getpid() or not self.contexts.excluded(i):
                continue
            r = win32.window_rect(h)
            overlap = not (r["right"] <= rect["left"] or r["left"] >= rect["left"] + rect["width"]
                           or r["bottom"] <= rect["top"] or r["top"] >= rect["top"] + rect["height"])
            if overlap:
                raise PermissionError(f"a private app ({i['process'] or 'excluded'}) is visible in that area; "
                                      "minimise it or capture a single window instead")

    def ocr_capture(self, capture_id: str) -> dict:
        cap = self.capture.get(capture_id)
        if not self.ocr.available():
            return {"available": False, **self.ocr.status()}
        res = self.ocr.recognize(cap["path"], cap["rect"])
        self.permissions.audit("ocr", capture=capture_id, lines=len(res["lines"]))
        return {"available": True, "capture_id": capture_id, **res}

    def analyze(self, capture_id: str, question: str, approval_id: str = "", provider: str = "ollama") -> dict:
        cap = self.capture.get(capture_id)
        return self.vision.analyze(cap["path"], question, approval_id=approval_id, provider=provider)

    # ---- act
    def act(self, action: dict, origin: str = "owner") -> dict:
        return self.engine.request(action, self.target(), origin=origin)

    def resolve(self, approval_id: str, decision: str) -> dict:
        return self.engine.resolve(approval_id, decision)

    def stop_all(self) -> dict:
        out = self.engine.stop_all()
        try:  # desktop_control confirms waiting in the HANDOFF queue
            from tmi.tools import desktop_control
            from tmi.tools.browser_control import HANDOFF
            desktop_control.get_controller().set_allow_session(False)
            out["handoff_cancelled"] = HANDOFF.cancel_all()
        except Exception:  # noqa: BLE001
            pass
        cancelled = []
        if self.orchestrator is not None:
            for tid in list(self.tasks):
                try:
                    t = self.orchestrator.get(tid)
                    if t and t["status"] not in ("completed", "failed", "cancelled"):
                        self.orchestrator.cancel(tid)
                        cancelled.append(tid)
                except Exception:  # noqa: BLE001
                    pass
        out["tasks_cancelled"] = cancelled
        return out

    # ---- orchestrator hand-over
    def ask(self, text: str, mode: str = "do", capture_id: str = "") -> dict:
        """Overlay 'Ask about screen' / 'Do it on screen' / full task -> orchestrator task.
        Screen content is NOT pasted into the request: the agent reads it through screen tools, whose
        output the runtime fences as untrusted data."""
        if self.orchestrator is None:
            raise RuntimeError("orchestrator not available")
        text = (text or "").strip()
        if not text:
            raise ValueError("say what you want")
        chip = self.chip()
        where = f"The owner is looking at: {chip['label']} (window {chip.get('hwnd', 0)})."
        if mode == "ask":
            req = (f"{where}\nQuestion about the screen: {text}\nRead the screen with screen_context (and "
                   f"screen_ocr if the UI text is thin), then answer. Do not change anything on screen.")
            kw = {"mode": "single", "agent_id": AGENT_ID}
        elif mode == "do":
            req = (f"{where}\nDo this in that app: {text}\nObserve first (screen_context), act with ui_* tools, "
                   f"then verify_state and report what changed.")
            kw = {"mode": "single", "agent_id": AGENT_ID}
        elif mode == "task":
            req = f"{where}\n{text}"
            kw = {"mode": "auto"}
        else:
            raise ValueError("mode must be ask, do or task")
        if capture_id:
            req += f"\nThe owner attached screenshot capture_id={capture_id}."
        task = self.orchestrator.create_task(req, **kw)
        self.tasks[task["id"]] = {"mode": mode, "created": time.time()}
        self.orchestrator.start(task["id"])
        self.permissions.audit("task.started", task=task["id"], mode=mode)
        return task

    def _janitor_loop(self) -> None:
        while True:
            time.sleep(30)
            try:
                self.cleanup_finished_tasks()
            except Exception:  # noqa: BLE001
                pass

    def cleanup_finished_tasks(self) -> list[str]:
        done = []
        if self.orchestrator is None:
            return done
        for tid in list(self.tasks):
            t = self.orchestrator.get(tid)
            if t is None or t["status"] in ("completed", "failed", "cancelled"):
                self.capture.cleanup_session(tid)
                self.tasks.pop(tid, None)
                done.append(tid)
        return done

    # ---- status
    def status(self) -> dict:
        hk = self.hotkeys.status() if self.hotkeys else {}
        return {"engine": self.engine.status(), "paused": self.permissions.paused, "target": self.chip(),
                "hotkeys": hk, "overlay": self.overlay.status() if self.overlay else {"available": False},
                "tray": bool(self.tray and getattr(self.tray, "running", False)),
                "ocr": self.ocr.status(), "vision": self.vision.status(), "locked": win32.desktop_locked(),
                "monitors": win32.monitors(), "dpi_awareness": self.dpi_awareness,
                "settings": {k: self.settings.get(k) for k in ("hotkey", "ptt_hotkey", "stop_hotkey",
                                                                 "capture_retention", "keep_running_in_background",
                                                                 "start_with_windows")}}


_OP: DesktopOperator | None = None
_LOCK = threading.Lock()


def get_operator(studio=None, data_dir=None) -> DesktopOperator:
    global _OP
    with _LOCK:
        want = data_dir or (studio.settings.data_dir if studio is not None else None)
        if _OP is not None and want is not None and _OP.data_dir is not None and                 Path(want).resolve() != _OP.data_dir.resolve():
            _OP = None  # a different Studio (tests, data-folder switch): fresh operator for it
        if _OP is None:
            _OP = DesktopOperator(data_dir=data_dir, studio=studio)
        elif studio is not None and _OP.studio is None:
            _OP.studio = studio
            _OP.vision.studio = studio
        if _OP.studio is not None and not getattr(_OP.engine, "_inbox_wired", False):
            try:  # operator cards appear in (and resolve from) the one approval inbox
                from tmi.approval_inbox import inbox_for, wire_operator
                wire_operator(inbox_for(_OP.studio), _OP.studio, _OP.engine)
                _OP.engine._inbox_wired = True
            except Exception:  # noqa: BLE001
                pass
        return _OP


def set_operator(op: DesktopOperator | None) -> None:
    global _OP
    with _LOCK:
        _OP = op

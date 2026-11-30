"""/api/v1/operator: Universal Desktop AI Operator (Module 32). Behind the server's local-session guard.

Owner-only endpoints: approvals, permissions, pause, settings and stop-all are never exposed as
agent tools. See docs/DESKTOP_OPERATOR.md.
"""
from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException

PREFIX = "/api/v1/operator"


def build_router(app, studio) -> APIRouter:
    from tmi.desktop_operator.service import get_operator

    op = get_operator(studio)
    app.state.operator = op
    r = APIRouter(prefix=PREFIX, tags=["operator"])

    def orch_link():
        if op.orchestrator is None:
            op.orchestrator = getattr(app.state, "orchestrator", None)

    def guarded(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except HTTPException:
            raise
        except KeyError as exc:
            raise HTTPException(404, f"Not found: {exc}")
        except PermissionError as exc:
            raise HTTPException(403, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        except RuntimeError as exc:
            raise HTTPException(409, str(exc))

    # ---------------------------------------------------------------- read
    @r.get("/status")
    def status():
        orch_link()
        return op.status()

    @r.get("/context")
    def context(hwnd: int = 0, ocr: bool = False, capture: bool = False, tree: bool = True, max_nodes: int = 0):
        return guarded(op.context, hwnd, tree=tree, ocr=ocr, capture=capture, max_nodes=max_nodes or None)

    @r.get("/windows")
    def windows():
        import os

        from tmi.desktop_operator import win32
        out = []
        for h in win32.top_level_windows():
            i = op.ident(h)
            if i["pid"] == os.getpid():
                continue
            ex = op.contexts.excluded(i)
            out.append({"hwnd": h, "title": "(private)" if ex else i["title"][:120], "process": i["process"],
                        "excluded": bool(ex), "minimized": win32.is_minimized(h)})
        return {"windows": out[:100]}

    @r.post("/target")
    def set_target(body: dict = Body(...)):
        from tmi.desktop_operator import win32
        h = int(body.get("hwnd") or 0)
        if not win32.is_window(h):
            raise HTTPException(404, "window not found")
        op.tracker.pin(op.ident(h))
        return op.chip()

    @r.post("/capture")
    def capture(body: dict = Body(default={})):
        return guarded(op.capture_now, str(body.get("scope") or "window"), int(body.get("hwnd") or 0),
                       region=body.get("region"), monitor=body.get("monitor"), session=str(body.get("session") or "adhoc"))

    @r.get("/captures")
    def captures():
        return {"captures": op.capture.list()}

    @r.get("/captures/{capture_id}/image")
    def capture_image(capture_id: str):
        from fastapi.responses import FileResponse
        cap = guarded(op.capture.get, capture_id)
        return FileResponse(cap["path"], media_type="image/png", headers={"Cache-Control": "no-store"})

    @r.delete("/captures")
    def delete_captures():
        return {"deleted": op.capture.delete_all()}

    @r.post("/capture/region-pick")
    def region_pick(body: dict = Body(default={})):
        cap = guarded(op.capture_now, "display", 0, monitor=body.get("monitor"))
        if op.overlay is None:
            return {"capture": cap, "picker": False, "note": "No desktop window: send the region to /capture/{id}/crop"}
        return {"capture": cap, **guarded(op.overlay.open_region_picker, cap)}

    @r.post("/capture/{capture_id}/crop")
    def crop(capture_id: str, body: dict = Body(...)):
        try:
            res = guarded(op.capture.crop, capture_id, body.get("region") or {})
        finally:
            if op.overlay is not None:
                op.overlay.close_region_picker()
        if op.overlay is not None:
            op.overlay.js(f"window.TMIOverlay && TMIOverlay.regionDone({res['id']!r})")
        return res

    @r.post("/capture/region-cancel")
    def region_cancel():
        if op.overlay is not None:
            op.overlay.close_region_picker()
        return {"ok": True}

    @r.post("/ocr")
    def ocr(body: dict = Body(default={})):
        cid = str(body.get("capture_id") or "")
        if not cid:
            cid = guarded(op.capture_now, str(body.get("scope") or "window"), int(body.get("hwnd") or 0),
                          region=body.get("region"))["id"]
        return guarded(op.ocr_capture, cid)

    @r.post("/analyze")
    def analyze(body: dict = Body(...)):
        return guarded(op.analyze, str(body.get("capture_id") or ""), str(body.get("question") or ""),
                       approval_id=str(body.get("approval_id") or ""), provider=str(body.get("provider") or "ollama"))

    @r.get("/apps")
    def apps():
        return {"apps": op.apps.list()}

    # ---------------------------------------------------------------- act + approvals (owner)
    @r.post("/act")
    def act(body: dict = Body(...)):
        return op.act(body, origin="owner")

    @r.get("/approvals")
    def approvals():
        return {"approvals": op.engine.status()["pending"]}

    @r.post("/approvals/{approval_id}")
    def resolve(approval_id: str, body: dict = Body(...)):
        decision = str(body.get("decision") or "")
        if decision not in ("approve", "deny"):
            raise HTTPException(400, "decision must be approve or deny")
        return op.resolve(approval_id, decision)

    @r.post("/stop-all")
    def stop_all():
        return op.stop_all()

    @r.post("/ask")
    def ask(body: dict = Body(...)):
        orch_link()
        return guarded(op.ask, str(body.get("text") or ""), str(body.get("mode") or "do"),
                       str(body.get("capture_id") or ""))

    @r.get("/tasks")
    def tasks():
        return {"tasks": [{"id": k, **v} for k, v in op.tasks.items()]}

    # ---------------------------------------------------------------- permissions + settings (owner)
    @r.get("/permissions")
    def permissions():
        return op.permissions.list()

    @r.post("/permissions")
    def set_permission(body: dict = Body(...)):
        return guarded(op.permissions.set_mode, str(body.get("app") or ""), str(body.get("mode") or ""))

    @r.post("/permissions/pause")
    def pause(body: dict = Body(...)):
        paused = bool(body.get("paused"))
        op.permissions.set_paused(paused)
        if paused:
            op.stop_all()
        return op.permissions.list()

    @r.get("/audit")
    def audit(limit: int = 200):
        return {"events": op.permissions.history(limit)}

    @r.get("/settings")
    def settings():
        from tmi.desktop_operator.tray import get_autostart
        return {**op.settings.all(), "start_with_windows": get_autostart()}

    @r.put("/settings")
    def update_settings(body: dict = Body(...)):
        new = guarded(op.settings.update, body)
        out = {"settings": new}
        if "start_with_windows" in body:
            from tmi.desktop_operator.tray import set_autostart
            try:
                out["start_with_windows"] = set_autostart(bool(body["start_with_windows"]))
            except OSError as exc:
                raise HTTPException(500, f"Could not change start-with-Windows: {exc}")
        shell = getattr(op, "shell", None)
        if shell is not None and any(k in body for k in ("hotkey", "ptt_hotkey", "hotkey_fallbacks", "hotkeys_enabled")):
            out["hotkeys"] = shell.bind_hotkeys()
        return out

    # ---------------------------------------------------------------- overlay window
    @r.post("/overlay/show")
    def overlay_show():
        if op.overlay is None:
            raise HTTPException(409, "The overlay needs the TMI desktop window (not a browser tab)")
        return op.overlay.show()

    @r.post("/overlay/hide")
    def overlay_hide(body: dict = Body(default={})):
        if op.overlay is None:
            op.release_target()
            return {"visible": False}
        return op.overlay.dismiss(restore_focus=bool(body.get("restore_focus", True)))

    @r.post("/overlay/mode")
    def overlay_mode(body: dict = Body(...)):
        if op.overlay is None:
            return {"mode": body.get("mode")}
        return guarded(op.overlay.set_mode, str(body.get("mode") or ""))

    return r

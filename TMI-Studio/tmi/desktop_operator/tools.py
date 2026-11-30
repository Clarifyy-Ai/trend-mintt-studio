"""Operator tools for orchestrated agents (registered through tmi.orchestrator.tools.register_provider).

Read tools (screen_context, screen_ocr, screen_capture, ui_find, verify_state) are risk_class "read".
Action tools (ui_click, ui_type, ui_keys, app_open, app_switch, app_action) are self-gated: the
ComputerActionEngine decides allow/ask/deny per app, and when it asks, the tool returns a runtime
``confirm`` pause card; the owner's approval runs ``execute_action`` which resolves that exact
pending action (re-observing the window first). Safety-policy "deny" still wins. Tool output is
fenced as untrusted by AgentRuntime, so on-screen text can never instruct the agent.
"""
from __future__ import annotations

from tmi.desktop_operator.service import get_operator

NAMES = ("screen_context", "screen_ocr", "screen_capture", "ui_find", "ui_click", "ui_type", "ui_keys", "app_open",
         "app_switch", "app_action", "verify_state")
_TREE_LIMIT = 120


def _obj(**props):
    return {"type": "object", "properties": props}


def _session(run) -> str:
    return str(((run or {}).get("ctx") or {}).get("task_id") or "agent")


def _trim_context(ctx: dict) -> dict:
    out = {k: v for k, v in ctx.items() if k not in ("tree", "monitor")}
    tree = ctx.get("tree") or []
    out["controls"] = [{k: n[k] for k in ("ref", "depth", "name", "type", "automation_id") if n.get(k) not in (None, "")}
                       | ({"secret": True} if n.get("secret") else {}) for n in tree[:_TREE_LIMIT]]
    if len(tree) > _TREE_LIMIT:
        out["controls_truncated"] = len(tree)
    if ctx.get("monitor"):
        out["monitor"] = {k: ctx["monitor"].get(k) for k in ("device", "primary", "dpi", "scale", "index")}
    return out


def _act(op, run, action: dict) -> dict:
    res = op.engine.request(action, op.target(), origin="agent:" + _session(run))
    if res.get("status") == "needs_approval":
        ap = res["approval"]
        return {"__pause__": {"kind": "confirm", "title": ap["title"],
                              "detail": f"{ap['preview']}\nWhy approval: {ap['reason']}",
                              "action": {"do": "operator_approval", "id": ap["id"]}}}
    return res


def _execute_approved(run, action, approval_id):
    op = get_operator()
    if (action or {}).get("do") != "operator_approval":
        return {"error": "unknown approved action"}
    return op.engine.resolve(str(action.get("id") or ""), "approve", origin="owner")


def build_tools(studio=None) -> list:
    from tmi.agent.runtime import AgentTool

    op = get_operator(studio)

    def screen_context(run, a):
        ctx = op.context(int(a.get("hwnd") or 0), ocr=bool(a.get("ocr")), session=_session(run),
                         max_nodes=int(a.get("max_nodes") or 0) or None)
        return _trim_context(ctx)

    def screen_ocr(run, a):
        cap = op.capture_now(str(a.get("scope") or "window"), int(a.get("hwnd") or 0), region=a.get("region"),
                             session=_session(run))
        res = op.ocr_capture(cap["id"])
        if not res.get("available"):
            return {"error": "OCR is not installed", **res}
        lines = [{"text": ln["text"], "box": ln["screen_box"]} for ln in res["lines"][:300]]
        return {"capture_id": cap["id"], "text": res["text"][:8000], "lines": lines,
                "note": "box = [x, y, width, height] in screen pixels; pass capture_id with x/y to ui_click"}

    def screen_capture(run, a):
        cap = op.capture_now(str(a.get("scope") or "window"), int(a.get("hwnd") or 0), region=a.get("region"),
                             session=_session(run))
        out = {"capture_id": cap["id"], "path": cap["path"], "rect": cap["rect"], "size": cap["size"]}
        if a.get("question"):
            out["vision"] = op.analyze(cap["id"], str(a["question"]))
        return out

    def ui_find(run, a):
        ctx = op.context(int(a.get("hwnd") or 0), session=_session(run))
        if ctx.get("error") or ctx.get("excluded"):
            return {"error": ctx.get("error") or ctx.get("summary")}
        from tmi.desktop_operator.uia import match
        hits = match(ctx.get("tree") or [], a.get("name", ""), a.get("control_type", ""), a.get("automation_id", ""))
        out = {"context_id": ctx["id"], "matches": [{k: h[k] for k in ("ref", "name", "type", "automation_id", "rect")}
                                                    for h in hits[:15]]}
        if a.get("text") or (not hits and a.get("name")):
            needle = a.get("text") or a.get("name")
            cap = op.capture_now("window", ctx["hwnd"], session=_session(run))
            res = op.ocr_capture(cap["id"])
            if res.get("available"):
                out["ocr_matches"] = op.ocr.find(res, needle)[:10]
                out["capture_id"] = cap["id"]
        return out

    def ui_click(run, a):
        action = {k: a[k] for k in ("ref", "context_id", "name", "control_type", "automation_id", "text_match", "x", "y",
                                    "capture_id", "expect") if a.get(k) not in (None, "")}
        kind = "double_click" if a.get("double") else ("right_click" if a.get("button") == "right" else "click")
        return _act(op, run, {"action": kind, **action})

    def ui_type(run, a):
        action = {k: a[k] for k in ("ref", "context_id", "name", "control_type", "automation_id", "mode", "expect")
                  if a.get(k) not in (None, "")}
        if a.get("target") and "name" not in action:
            action["name"] = a["target"]
        return _act(op, run, {"action": "type", "text": str(a.get("text") or ""), **action})

    def ui_keys(run, a):
        return _act(op, run, {"action": "keys", "keys": str(a.get("keys") or ""), "expect": a.get("expect") or {}})

    def app_open(run, a):
        if a.get("path"):
            return _act(op, run, {"action": "open_path", "path": str(a["path"])})
        return _act(op, run, {"action": "launch", "app": str(a.get("app") or "")})

    def app_switch(run, a):
        from tmi.desktop_operator import win32
        want = str(a.get("window") or "").strip()
        if not want:
            return {"error": "window (title text or handle) is required"}
        for h in win32.top_level_windows():
            ident = op.ident(h)
            if want.isdigit() and int(want) == h or (not want.isdigit() and want.lower() in ident["title"].lower()):
                if op.contexts.excluded(ident):
                    return {"error": "that window is private/excluded"}
                res = _act(op, run, {"action": "switch", "hwnd": h})
                if "__pause__" not in res and res.get("ok"):
                    op.tracker.pin(ident)  # later tools now target this window
                elif "__pause__" in res:
                    op.tracker.pin(ident)
                return res
        return {"error": f"no window titled like {want!r}"}

    def app_action(run, a):
        return _act(op, run, {"action": "app_op", "op": str(a.get("op") or ""), "args": a.get("args") or {}})

    def verify_state(run, a):
        ctx = op.context(int(a.get("hwnd") or 0), ocr=bool(a.get("ocr")), session=_session(run))
        if ctx.get("error") or ctx.get("excluded"):
            return {"verified": False, "error": ctx.get("error") or ctx.get("summary")}
        checks = {}
        if a.get("title_contains"):
            checks["title"] = a["title_contains"].lower() in (ctx.get("title") or "").lower()
        if a.get("text_contains"):
            hay = " ".join([ctx.get("visible_text") or "", (ctx.get("ocr") or {}).get("text") or "",
                            str(ctx.get("app_state") or "")]).lower()
            checks["text"] = a["text_contains"].lower() in hay
        return {"verified": all(checks.values()) if checks else None, "checks": checks, "title": ctx.get("title"),
                "app_state": ctx.get("app_state"), "focused": ctx.get("focused")}

    hwnd = {"type": "integer", "description": "Window handle; default = the app the owner opened TMI over."}
    sel = {"ref": {"type": "string", "description": "Control ref (e.g. e7) from screen_context"},
           "context_id": {"type": "string"}, "name": {"type": "string", "description": "Control name to find via UIA"},
           "control_type": {"type": "string"}, "automation_id": {"type": "string"},
           "expect": {"type": "object", "description": "{title_contains|value_contains|ocr_contains} to verify"}}
    read = dict(risk_class="read", strict=False)
    act = dict(risk_class="desktop", strict=False, self_gated=True, execute_action=_execute_approved)
    return [
        AgentTool("screen_context", "Read the active app window: title, app, focused control, selected text, visible "
                  "text and a bounded list of UI controls with refs. Private apps are never read.",
                  _obj(hwnd=hwnd, ocr={"type": "boolean", "description": "Also OCR the window"},
                       max_nodes={"type": "integer"}), screen_context, **read),
        AgentTool("screen_ocr", "Capture the window (or display/region) and read its text with free Windows OCR; "
                  "returns lines with screen boxes and a capture_id.",
                  _obj(hwnd=hwnd, scope={"type": "string", "enum": ["window", "display", "region"]},
                       region={"type": "object"}), screen_ocr, **read),
        AgentTool("screen_capture", "Capture a screenshot (window/display/region). With 'question', a local vision "
                  "model answers it if one is installed; otherwise you get a clear 'needs a vision model' message.",
                  _obj(hwnd=hwnd, scope={"type": "string", "enum": ["window", "display", "region"]},
                       region={"type": "object"}, question={"type": "string"}), screen_capture, **read),
        AgentTool("ui_find", "Find controls by name/type (UI Automation) and, if needed, text on screen (OCR).",
                  _obj(hwnd=hwnd, name={"type": "string"}, control_type={"type": "string"},
                       automation_id={"type": "string"}, text={"type": "string"}), ui_find, **read),
        AgentTool("ui_click", "Click a control (by ref/name via UIA Invoke/Toggle/Select first), or text found by "
                  "OCR (text_match), or x/y from a recent capture_id. Owner approval depends on the app permission.",
                  {"type": "object", "properties": {**sel, "text_match": {"type": "string"}, "x": {"type": "integer"},
                                                    "y": {"type": "integer"}, "capture_id": {"type": "string"},
                                                    "button": {"type": "string", "enum": ["left", "right"]},
                                                    "double": {"type": "boolean"}}}, ui_click, **act),
        AgentTool("ui_type", "Type text into a control (ref/name) or the focused field. mode=replace sets the whole "
                  "value via UIA. Never for passwords/OTP (handed to the owner).",
                  {"type": "object", "properties": {**sel, "text": {"type": "string"},
                                                    "target": {"type": "string", "description": "field name"},
                                                    "mode": {"type": "string", "enum": ["insert", "replace"]}},
                   "required": ["text"]}, ui_type, **act),
        AgentTool("ui_keys", "Press keys in the target window (pywinauto syntax: ^s = Ctrl+S, {ENTER}, %f = Alt+F).",
                  {"type": "object", "properties": {"keys": {"type": "string"}, "expect": sel["expect"]},
                   "required": ["keys"]}, ui_keys, **act),
        AgentTool("app_open", "Open an allowlisted app (notepad, calc, explorer, mspaint, excel, winword, powerpnt, "
                  "chrome, msedge) or a document/media file by absolute path with its default app.",
                  _obj(app={"type": "string"}, path={"type": "string"}), app_open, **act),
        AgentTool("app_switch", "Bring another window to the front (title text or handle) and make it the target.",
                  {"type": "object", "properties": {"window": {"type": "string"}}, "required": ["window"]},
                  app_switch, **act),
        AgentTool("app_action", "App adapter operation: notepad.read_text/write_text, explorer.current_folder/"
                  "list_items/navigate, excel.read_sheet/write_cells/save, browser.read_url.",
                  {"type": "object", "properties": {"op": {"type": "string"}, "args": {"type": "object"}},
                   "required": ["op"]}, app_action, **act),
        AgentTool("verify_state", "Re-read the window and check title/text expectations after acting.",
                  _obj(hwnd=hwnd, title_contains={"type": "string"}, text_contains={"type": "string"},
                       ocr={"type": "boolean"}), verify_state, **read),
    ]


def provider(studio) -> list:
    try:
        return build_tools(studio)
    except Exception:  # noqa: BLE001 - never break the orchestrator catalog
        return []

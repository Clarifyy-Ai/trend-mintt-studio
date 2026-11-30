"""ComputerActionEngine: Observe -> Plan -> Permission -> Execute -> Observe again -> Verify.

Execution priority: UIA patterns (Invoke / Value / Toggle / SelectionItem / ExpandCollapse / Scroll)
-> keyboard (pywinauto send_keys into the verified foreground window) -> SendInput mouse at a
UIA- or OCR-located point (DPI-correct physical pixels; the window under the point is checked first).

Safety: excluded/private apps and system security windows are refused; nothing runs while the PC
is locked or on the secure desktop (UAC/login are never automated); stale contexts and captures are
rejected; a focus change aborts typing; stop_all() cancels at the next checkpoint (typing is chunked);
external / irreversible actions always produce an approval card with a preview, routine ones run
inside an owner-granted per-app "session" permission. Agents never approve: only the owner API does.
"""
from __future__ import annotations

import hashlib
import threading
import time
import uuid
from typing import Callable

from tmi.desktop_operator import uia as U
from tmi.desktop_operator import win32
from tmi.desktop_operator.context import window_identity
from tmi.redact import redact
from tmi.tools.desktop_control import is_blocked

ACTIONS = ("click", "double_click", "right_click", "type", "keys", "scroll", "focus", "select", "toggle", "expand",
           "app_op", "launch", "open_path", "switch")
READ_ONLY_APP_OPS = True
CONTEXT_STALE_S = 90.0
CAPTURE_STALE_S = 30.0
APPROVAL_TTL_S = 300.0
ACTION_TIMEOUT_S = 30.0
TYPE_CHUNK = 24
MAX_TYPE_CHARS = 5000
BLOCKED_KEYS = ("{vk_lwin", "{lwin", "{rwin", "^%{del", "^%{delete", "^+{esc}", "%{tab}")


class ActionError(RuntimeError):
    pass


class Cancelled(ActionError):
    pass


def escape_keys(text: str) -> str:
    """Literal text -> pywinauto send_keys syntax (special chars braced, newline = ENTER, tab = TAB)."""
    out = []
    for ch in text:
        if ch in "+^%~(){}[]":
            out.append("{" + ch + "}")
        elif ch == "\n":
            out.append("{ENTER}")
        elif ch == "\r":
            continue
        elif ch == "\t":
            out.append("{TAB}")
        else:
            out.append(ch)
    return "".join(out)


class InputBackend:
    """Keyboard/mouse/foreground primitives. Tests replace it."""

    def foreground(self) -> int:
        return win32.foreground()

    def set_foreground(self, hwnd: int) -> bool:
        return win32.set_foreground(hwnd)

    def send_keys(self, keys: str) -> None:
        from pywinauto.keyboard import send_keys
        send_keys(keys, with_spaces=True, with_newlines=False, pause=0.01)

    def click(self, x: int, y: int, button: str = "left", double: bool = False) -> None:
        win32.send_click(x, y, button, double)

    def window_at(self, x: int, y: int) -> int:
        return win32.window_from_point(x, y)

    def locked(self) -> bool:
        return win32.desktop_locked()

    def launch(self, exe: str, args: list[str] | None = None) -> int:
        import subprocess
        return subprocess.Popen([exe, *(args or [])], close_fds=True).pid  # never "runas": no elevation

    def open_path(self, path: str) -> None:
        import os
        os.startfile(path)  # noqa: S606 - opens with the owner's default app, unelevated


class ComputerActionEngine:
    def __init__(self, permissions, contexts, apps, *, capture=None, ocr=None, uia_backend=None, inputs=None,
                 settings=None, ident: Callable[[int], dict] = window_identity, data_root=None):
        self.permissions = permissions
        self.contexts = contexts
        self.apps = apps
        self.capture = capture
        self.ocr = ocr
        self._uia = uia_backend
        self.inputs = inputs or InputBackend()
        self.settings = settings
        self.ident = ident
        self.data_root = data_root
        self._cancel = threading.Event()
        self._lock = threading.RLock()
        self._act_lock = threading.Lock()
        self.pending: dict[str, dict] = {}
        self.state = {"active": False, "action": "", "app": "", "started": 0.0, "last": None}
        self.listeners: list[Callable[[dict], None]] = []
        self.history: list[dict] = []
        self._approval_listeners: list[Callable[[str, dict], None]] = []  # the one inbox

    def add_approval_listener(self, fn: Callable[[str, dict], None]) -> None:
        self._approval_listeners.append(fn)

    def _approval_changed(self, status: str, item: dict) -> None:
        for fn in list(self._approval_listeners):
            try:
                fn(status, self._public(item))
            except Exception:  # noqa: BLE001
                pass

    @property
    def uia(self):
        if self._uia is None:
            self._uia = U.UIABackend()
        return self._uia

    # ------------------------------------------------------------------ state
    def _set_active(self, active: bool, action: str = "", app: str = "") -> None:
        with self._lock:
            self.state.update(active=active, action=action if active else "", app=app if active else "",
                              started=time.time() if active else 0.0)
            snap = dict(self.state)
        for fn in list(self.listeners):
            try:
                fn(snap)
            except Exception:  # noqa: BLE001
                pass

    def status(self) -> dict:
        self._expire()
        with self._lock:
            return {**dict(self.state), "cancelled": self._cancel.is_set(),
                    "pending": [self._public(p) for p in self.pending.values()]}

    def _check_cancel(self) -> None:
        if self._cancel.is_set():
            raise Cancelled("stopped by the owner")

    def stop_all(self) -> dict:
        """Kill switch: cancel the running action at its next checkpoint, drop every pending approval,
        end session grants. Owner-only."""
        self._cancel.set()
        with self._lock:
            n = len(self.pending)
            dropped = list(self.pending.values())
            self.pending.clear()
        for item in dropped:
            self._approval_changed("denied", item)
        self.permissions.revoke_all()
        self.permissions.audit("stop_all", pending_dropped=n)
        # give a running action a moment to notice, then re-arm for future requests
        end = time.monotonic() + 3
        while self.state["active"] and time.monotonic() < end:
            time.sleep(0.05)
        if self.state["active"]:
            self._set_active(False)
        self._cancel.clear()
        return {"stopped": True, "pending_dropped": n}

    # ------------------------------------------------------------------ public entry
    def request(self, action: dict, target: dict | None, origin: str = "owner", approved_id: str = "") -> dict:
        """Run one action against ``target`` (a window identity). Returns a result dict; never raises."""
        action = dict(action or {})
        try:
            if action.get("action") not in ACTIONS:
                raise ActionError(f"action must be one of {ACTIONS}")
            ident, plan = self._observe_and_plan(action, target)
            if not approved_id:
                decision, why = self.permissions.decide(ident["process"], {**action, "read_only": plan.get("read_only"),
                                                                           "target_name": plan.get("target_name", "")})
                if decision == "deny":
                    self.permissions.audit("action.denied", app=ident["process"], action=action["action"], reason=why,
                                           origin=origin)
                    return {"ok": False, "status": "denied", "error": why}
                if decision == "ask":
                    return self._ask(action, ident, plan, why, origin)
            return self._execute(action, ident, plan, origin)
        except Cancelled as exc:
            return {"ok": False, "status": "cancelled", "error": str(exc)}
        except ActionError as exc:
            self.permissions.audit("action.failed", action=action.get("action"), error=str(exc), origin=origin)
            return {"ok": False, "status": "failed", "error": redact(str(exc))}
        except Exception as exc:  # noqa: BLE001 - UIA/COM failures
            self.permissions.audit("action.error", action=action.get("action"), error=f"{type(exc).__name__}: {exc}")
            return {"ok": False, "status": "failed", "error": redact(f"{type(exc).__name__}: {exc}")[:400]}

    # ------------------------------------------------------------------ approvals
    def _public(self, p: dict) -> dict:
        return {k: p[k] for k in ("id", "title", "preview", "reason", "app", "window", "created", "expires", "origin",
                                  "kind")}

    def _expire(self) -> None:
        now = time.time()
        with self._lock:
            gone = [self.pending.pop(k) for k in [k for k, v in self.pending.items() if v["expires"] < now]]
        for item in gone:
            self._approval_changed("expired", item)

    def preview(self, action: dict, plan: dict) -> str:
        a = action["action"]
        tgt = plan.get("target_desc") or "the window"
        if a == "type":
            text = str(action.get("text") or "")
            shown = "<secret>" if action.get("secret") else redact(text)[:160]
            return f"Type “{shown}” into {tgt}" + (" (replacing its content)" if action.get("mode") == "replace" else "")
        if a == "keys":
            return f"Press {action.get('keys')} in {tgt}"
        if a == "app_op":
            args = {k: (v if k != "text" else redact(str(v))[:120]) for k, v in (action.get("args") or {}).items()}
            return f"{plan.get('adapter', 'app')}.{action.get('op')}({args})"[:300]
        if a == "launch":
            return f"Open the app {action.get('app')}"
        if a == "open_path":
            return f"Open the file {action.get('path')}"
        if a == "switch":
            return f"Switch to {tgt}"
        how = plan.get("strategy", "")
        return f"{a.replace('_', ' ').capitalize()} {tgt}" + (f" ({how})" if how else "")

    def _ask(self, action, ident, plan, why, origin) -> dict:
        self._expire()
        pid = "opa_" + uuid.uuid4().hex[:10]
        item = {"id": pid, "kind": "confirm", "title": f"Allow TMI to act in {ident.get('title') or ident['process']}?",
                "preview": self.preview(action, plan), "reason": why, "app": ident["process"],
                "window": ident.get("title", ""), "created": time.time(), "expires": time.time() + APPROVAL_TTL_S,
                "origin": origin, "_action": action, "_ident": ident}
        with self._lock:
            self.pending[pid] = item
        self._approval_changed("pending", item)
        self.permissions.audit("action.approval_requested", app=ident["process"], action=action["action"],
                               preview=item["preview"], origin=origin)
        return {"ok": False, "status": "needs_approval", "approval": self._public(item)}

    def resolve(self, approval_id: str, decision: str, origin: str = "owner") -> dict:
        """Owner answers an approval card. Approve re-observes the window first (it must be the same one)."""
        self._expire()
        with self._lock:
            item = self.pending.pop(approval_id, None)
        if item is None:
            return {"ok": False, "status": "failed", "error": "approval expired or unknown"}
        self._approval_changed("granted" if decision == "approve" else "denied", item)
        if decision != "approve":
            self.permissions.audit("action.approval_denied", app=item["app"], action=item["_action"]["action"])
            return {"ok": False, "status": "denied", "error": "The owner denied this action."}
        self.permissions.audit("action.approved", app=item["app"], action=item["_action"]["action"], by=origin)
        hwnd = item["_ident"]["hwnd"]
        now = self.ident(hwnd) if hwnd and win32.is_window(hwnd) else None
        if hwnd and (not now or now["pid"] != item["_ident"]["pid"]):
            return {"ok": False, "status": "failed", "error": "The window closed or changed after approval was asked."}
        return self.request(item["_action"], item["_ident"], origin=origin, approved_id=approval_id)

    # ------------------------------------------------------------------ observe + plan
    def _guard_window(self, ident: dict) -> None:
        if not ident or not win32.is_window(ident.get("hwnd", 0)):
            raise ActionError("the target window is gone; read the screen again")
        if is_blocked(ident.get("title", ""), ident.get("process", "")):
            raise ActionError("system or security windows (UAC, Windows Security, Task Manager, terminals...) "
                              "are never automated")
        if self.contexts.settings.is_excluded(ident.get("process", ""), ident.get("title", "")):
            raise ActionError("that app is on the private/excluded list; TMI never reads or controls it")

    def _observe_and_plan(self, action: dict, target: dict | None) -> tuple[dict, dict]:
        a = action["action"]
        if self.permissions.paused:
            raise ActionError("screen access is paused by the owner")
        if a == "launch":
            from tmi.tools.desktop_control import resolve_app
            exe = resolve_app(str(action.get("app") or ""))
            return {"hwnd": 0, "title": "", "pid": 0, "process": exe.rsplit("\\", 1)[-1].lower()}, {
                "strategy": "launch", "exe": exe, "target_desc": exe}
        if a == "open_path":
            return {"hwnd": 0, "title": "", "pid": 0, "process": "shell"}, self._plan_open_path(action)
        hwnd = int(action.get("hwnd") or (target or {}).get("hwnd") or 0)
        if not hwnd:
            raise ActionError("no target window; open the overlay over an app or pass hwnd")
        ident = self.ident(hwnd)
        self._guard_window(ident)
        if target and target.get("pid") and target.get("hwnd") == hwnd and target["pid"] != ident["pid"]:
            raise ActionError("the window changed (different process); read the screen again")
        plan: dict = {"target_desc": f"“{ident['title'][:60]}”", "window_title": ident["title"]}
        if a == "switch":
            plan["strategy"] = "foreground"
            return ident, plan
        if a == "app_op":
            adapter = self.apps.adapter_for(ident)
            op = adapter.ops().get(str(action.get("op") or ""))
            if op is None:
                raise ActionError(f"{adapter.label} has no operation {action.get('op')!r}; "
                                  f"available: {sorted(adapter.ops())}")
            plan.update(strategy="adapter", adapter=adapter.name, read_only=op.read_only,
                        target_name=str(action.get("op")))
            return ident, plan
        if a == "keys":
            keys = str(action.get("keys") or "")
            if not keys:
                raise ActionError("keys required")
            if any(k in keys.lower() for k in BLOCKED_KEYS):
                raise ActionError("system key combinations (Win, Ctrl+Alt+Del, Alt+Tab) are blocked")
            plan["strategy"] = "keyboard"
            return ident, plan
        # element-targeted actions
        self._resolve_target(action, ident, plan)
        return ident, plan

    def _plan_open_path(self, action: dict) -> dict:
        from pathlib import Path
        p = Path(str(action.get("path") or "")).expanduser()
        if not p.is_absolute():
            raise ActionError("path must be absolute")
        p = p.resolve()
        if not p.exists():
            raise ActionError("file does not exist")
        allowed = {".txt", ".md", ".csv", ".xlsx", ".xls", ".docx", ".pptx", ".pdf", ".png", ".jpg", ".jpeg", ".mp3",
                   ".wav", ".mp4", ".html", ".json"}
        if p.is_file() and p.suffix.lower() not in allowed:
            raise ActionError(f"only documents/media can be opened ({', '.join(sorted(allowed))}); never programs")
        return {"strategy": "shell_open", "path": str(p), "target_desc": p.name, "target_name": "open file"}

    def _resolve_target(self, action: dict, ident: dict, plan: dict) -> None:
        hwnd = ident["hwnd"]
        el = None
        node = None
        if action.get("ref"):
            ctx_id = str(action.get("context_id") or "")
            latest = self.contexts.latest or {}
            ctx_id = ctx_id or latest.get("id", "")
            if latest.get("id") == ctx_id and time.time() - latest.get("timestamp", 0) > CONTEXT_STALE_S:
                raise ActionError("the screen context is stale; read the screen again before acting")
            if latest.get("id") == ctx_id and latest.get("hwnd") != hwnd:
                raise ActionError("that ref belongs to a different window; read the screen again")
            el = self.contexts.element(ctx_id, str(action["ref"]))
            if el is None:
                raise ActionError(f"unknown ref {action['ref']!r}; read the screen (screen_context) first")
            node = U.element_view(self.uia, el, action["ref"], 0)
        elif action.get("name") or action.get("automation_id") or action.get("control_type"):
            root = self.uia.element_for_hwnd(hwnd)
            nodes, refs, _ = U.walk(self.uia, root, max_nodes=500, max_depth=14, budget_s=6.0)
            found = U.match(nodes, action.get("name", ""), action.get("control_type", ""), action.get("automation_id", ""))
            if not found:
                raise ActionError(f"no control named {action.get('name')!r} in this window; try screen_ocr + text_match")
            node = found[0]
            el = refs[node["ref"]]
            if len(found) > 1 and found[1]["name"].lower() == node["name"].lower() and found[1]["type"] == node["type"]:
                plan["ambiguous"] = len(found)
        elif action.get("text_match"):
            plan.update(self._ocr_locate(ident, str(action["text_match"])))
        elif action.get("x") is not None and action.get("y") is not None:
            x, y = int(action["x"]), int(action["y"])
            cap_id = str(action.get("capture_id") or "")
            if not cap_id:
                raise ActionError("coordinates need the capture_id they were read from (stale-screenshot check)")
            if self.capture is None:
                raise ActionError("capture service unavailable")
            cap = self.capture.get(cap_id)
            if time.time() - cap["created"] > CAPTURE_STALE_S:
                raise ActionError("that screenshot is stale; capture again before clicking")
            if cap.get("hwnd") == hwnd and cap.get("window_rect") and cap["window_rect"] != win32.window_rect(hwnd):
                raise ActionError("the window moved or resized since the screenshot; capture again")
            plan.update(strategy="mouse", point=[x, y], target_desc=f"point ({x}, {y})")
        else:
            if action["action"] == "type":
                plan.update(strategy="keyboard", target_desc=f"the focused field of “{ident['title'][:60]}”")
                return
            raise ActionError("say what to act on: ref, name/control_type, text_match, or x+y with capture_id")
        if el is not None:
            info = self.uia.info(el)
            if info["pid"] != ident["pid"]:
                raise ActionError("that control is not in the target window")
            if node.get("secret") and action["action"] == "type":
                raise ActionError("that is a password / code field: TMI never types passwords, OTPs or keys. "
                                  "Please type it yourself.")
            plan["element"] = el
            plan["target_name"] = node["name"]
            plan["target_desc"] = f"{node['type']} “{node['name'][:60]}”" if node["name"] else node["type"]
            plan["rect"] = info["rect"]
            plan["patterns"] = self.uia.patterns(el)

    def _ocr_locate(self, ident: dict, needle: str) -> dict:
        if self.capture is None or self.ocr is None or not self.ocr.available():
            raise ActionError("OCR is not available to find text on screen")
        cap = self.capture.capture("window", ident["hwnd"], session="act")
        try:
            res = self.ocr.recognize(cap["path"], cap["rect"])
        finally:
            self.capture.cleanup_session("act")
        hits = self.ocr.find(res, needle)
        if not hits:
            raise ActionError(f"could not find the text {needle!r} on screen")
        h = hits[0]
        return {"strategy": "mouse", "point": h["center"], "target_desc": f"text “{h['text'][:60]}” (OCR)",
                "target_name": h["text"], "ocr_hits": len(hits)}

    # ------------------------------------------------------------------ execute
    def _signature(self, ident: dict, plan: dict) -> dict:
        sig = {"title": win32.title(ident["hwnd"]) if ident.get("hwnd") else ""}
        el = plan.get("element")
        if el is not None:
            try:
                sig["value"] = self.uia.value(el)
                sig["toggle"] = self.uia.toggle_state(el)
                sig["selected"] = self.uia.is_selected(el)
                sig["name"] = self.uia.info(el)["name"]
            except Exception:  # noqa: BLE001
                sig["gone"] = True
        try:
            f = self.uia.focused()
            if f is not None:
                v = self.uia.value(f) or ""
                sig["focus"] = hashlib.sha1((self.uia.info(f)["name"] + "|" + v).encode("utf-8", "ignore")).hexdigest()
        except Exception:  # noqa: BLE001
            pass
        return sig

    def _ensure_input_ready(self, ident: dict) -> None:
        if self.inputs.locked():
            raise ActionError("the PC is locked or on a secure screen (UAC/login); TMI never acts there")
        self._check_cancel()
        if not self.inputs.set_foreground(ident["hwnd"]):
            raise ActionError("could not bring the target window to the front (focus is held by another app)")

    def _focus_guard(self, ident: dict) -> None:
        fg = self.inputs.foreground()
        if fg and fg != ident["hwnd"] and win32.root_of(fg) != ident["hwnd"]:
            raise ActionError("focus changed to another window while acting; stopped to be safe")

    def _execute(self, action: dict, ident: dict, plan: dict, origin: str) -> dict:
        if not self._act_lock.acquire(timeout=ACTION_TIMEOUT_S):
            raise ActionError("another action is still running")
        a = action["action"]
        deadline = time.monotonic() + float(action.get("timeout") or ACTION_TIMEOUT_S)
        try:
            self._set_active(True, self.preview(action, plan), ident.get("title") or ident.get("process", ""))
            self._check_cancel()
            if a not in ("app_op", "launch", "open_path") and self.inputs.locked():
                raise ActionError("the PC is locked or on a secure screen (UAC/login); TMI never acts there")
            before = self._signature(ident, plan) if ident.get("hwnd") else {}
            attempts, last_exc, result = 0, None, None
            while attempts < (1 + int(action.get("retries", 1))):
                attempts += 1
                try:
                    result = self._do(action, ident, plan, deadline)
                    break
                except (Cancelled, ActionError):
                    raise
                except Exception as exc:  # noqa: BLE001 - transient UIA/COM failure: re-resolve and retry
                    last_exc = exc
                    if time.monotonic() > deadline:
                        break
                    time.sleep(0.3)
                    if plan.get("element") is not None and action.get("name"):
                        self._resolve_target(action, ident, plan)
            if result is None:
                raise ActionError(f"action failed after {attempts} attempt(s): {last_exc}")
            if time.monotonic() > deadline:
                raise ActionError("action timed out")
            time.sleep(float(action.get("settle", 0.35)))
            verification = self._verify(action, ident, plan, before, result)
            for _ in range(3):  # apps update their UIA state lazily: re-observe a few times before failing
                if verification.get("verified") is not False or self._cancel.is_set():
                    break
                time.sleep(0.5)
                verification = self._verify(action, ident, plan, before, result)
            out = {"ok": True, "status": "done", "action": a, "strategy": plan.get("strategy"),
                   "target": plan.get("target_desc"), "result": result, "verification": verification,
                   "attempts": attempts}
            if plan.get("ambiguous"):
                out["warning"] = f"{plan['ambiguous']} controls matched; acted on the first"
            self.permissions.audit("action.done", app=ident.get("process", ""), action=a,
                                   strategy=plan.get("strategy"), target=plan.get("target_desc", ""),
                                   verified=verification.get("verified"), origin=origin,
                                   text=action.get("text") if a == "type" else None)
            self.history.append({"ts": time.time(), "action": a, "target": plan.get("target_desc"),
                                 "verified": verification.get("verified")})
            self.history = self.history[-50:]
            return out
        finally:
            self._set_active(False)
            self._act_lock.release()

    def _do(self, action: dict, ident: dict, plan: dict, deadline: float) -> dict:
        a, strat = action["action"], plan.get("strategy")
        el = plan.get("element")
        if a == "launch":
            return {"pid": self.inputs.launch(plan["exe"]), "launched": plan["exe"]}
        if a == "open_path":
            self.inputs.open_path(plan["path"])
            return {"opened": plan["path"]}
        if a == "switch":
            self._ensure_input_ready(ident)
            return {"foreground": True}
        if a == "app_op":
            adapter = self.apps.adapter_for(ident)
            return adapter.ops()[action["op"]].fn(ident, dict(action.get("args") or {}))
        if a == "keys":
            self._ensure_input_ready(ident)
            self._focus_guard(ident)
            self.inputs.send_keys(str(action["keys"]))
            return {"pressed": str(action["keys"])[:60]}
        if a == "type":
            return self._type(action, ident, plan, deadline)
        if a == "scroll":
            if el is not None and self.uia.scroll(el, str(action.get("direction") or "down"), int(action.get("amount") or 3)):
                plan["strategy"] = "uia_scroll"
                return {"scrolled": True}
            self._ensure_input_ready(ident)
            key = "{PGDN}" if str(action.get("direction") or "down") == "down" else "{PGUP}"
            self.inputs.send_keys(key * max(1, min(10, int(action.get("amount") or 1))))
            plan["strategy"] = "keyboard"
            return {"scrolled": True}
        # click family / toggle / select / expand / focus
        if el is not None:
            pats = plan.get("patterns") or []
            if a == "focus":
                if self.uia.set_focus(el):
                    plan["strategy"] = "uia_focus"
                    return {"focused": True}
            if a in ("click", "toggle") and "Toggle" in pats and self.uia.toggle(el):
                plan["strategy"] = "uia_toggle"
                return {"toggled": True}
            if a in ("click", "select") and "SelectionItem" in pats and "Invoke" not in pats and self.uia.select(el):
                plan["strategy"] = "uia_select"
                return {"selected": True}
            if a == "expand" and "ExpandCollapse" in pats and self.uia.expand(el):
                plan["strategy"] = "uia_expand"
                return {"expanded": True}
            if a == "click" and "Invoke" in pats and self.uia.invoke(el):
                plan["strategy"] = "uia_invoke"
                return {"invoked": True}
            r = plan.get("rect") or [0, 0, 0, 0]
            if r[2] <= 0 or r[3] <= 0:
                raise ActionError("the control has no on-screen position (off-screen or hidden)")
            plan["point"] = [r[0] + r[2] // 2, r[1] + r[3] // 2]
        if plan.get("point") is None:
            raise ActionError("no way to perform this action on the target")
        return self._mouse(action, ident, plan)

    def _mouse(self, action: dict, ident: dict, plan: dict) -> dict:
        x, y = plan["point"]
        self._ensure_input_ready(ident)
        under = self.inputs.window_at(x, y)
        if under and under != ident["hwnd"]:
            raise ActionError("another window covers that point; not clicking blind")
        self._check_cancel()
        a = action["action"]
        self.inputs.click(x, y, "right" if a == "right_click" else "left", double=(a == "double_click"))
        plan["strategy"] = "mouse"
        return {"clicked": [x, y]}

    def _type(self, action: dict, ident: dict, plan: dict, deadline: float) -> dict:
        text = "" if action.get("text") is None else str(action["text"])
        if len(text) > MAX_TYPE_CHARS:
            raise ActionError(f"text longer than {MAX_TYPE_CHARS} characters")
        el = plan.get("element")
        mode = action.get("mode") or "insert"
        if el is not None and mode == "replace" and "Value" in (plan.get("patterns") or []):
            if self.uia.set_value(el, text):
                plan["strategy"] = "uia_value"
                return {"typed": len(text)}
        self._ensure_input_ready(ident)
        if el is not None:
            self.uia.set_focus(el)
        plan["strategy"] = "keyboard"
        sent = 0
        for i in range(0, len(text), TYPE_CHUNK):
            self._check_cancel()
            self._focus_guard(ident)
            if time.monotonic() > deadline:
                raise ActionError(f"typing timed out after {sent} characters")
            chunk = text[i:i + TYPE_CHUNK]
            self.inputs.send_keys(escape_keys(chunk))
            sent += len(chunk)
        return {"typed": sent}

    # ------------------------------------------------------------------ verify
    def _verify(self, action: dict, ident: dict, plan: dict, before: dict, result: dict) -> dict:
        a = action["action"]
        expect = action.get("expect") or {}
        if a in ("launch", "open_path"):
            return {"verified": None, "how": "check the new window with screen_context"}
        if a == "app_op":
            v = result.get("verified") if isinstance(result, dict) else None
            return {"verified": True if plan.get("read_only") else v, "how": "adapter read-back"}
        after = self._signature(ident, plan)
        checks: list[tuple[str, bool]] = []
        if a == "switch":
            checks.append(("window is in front", self.inputs.foreground() == ident["hwnd"]))
        if a == "type":
            typed = str(action.get("text") or "")
            val = after.get("value")
            if val is None and after.get("focus") is not None:
                try:
                    val = self.uia.value(self.uia.focused())
                except Exception:  # noqa: BLE001
                    val = None
            if val is not None:
                probe = typed.replace("\r", "").replace("\n", "\r") if "\r" in (val or "") else typed
                checks.append(("text is in the field", probe[-40:] in val or typed[-40:] in val))
        if a in ("click", "toggle", "select", "expand", "double_click", "right_click", "keys", "scroll"):
            changed = any(after.get(k) != before.get(k) for k in ("title", "value", "toggle", "selected", "focus", "gone")
                          if k in after or k in before)
            checks.append(("screen changed", changed))
        if expect.get("title_contains"):
            checks.append(("title", expect["title_contains"].lower() in (after.get("title") or "").lower()))
        if expect.get("value_contains"):
            checks.append(("value", expect["value_contains"] in (after.get("value") or "")))
        if expect.get("ocr_contains") and self.capture is not None and self.ocr is not None and self.ocr.available():
            cap = self.capture.capture("window", ident["hwnd"], session="verify")
            try:
                txt = self.ocr.recognize(cap["path"], cap["rect"])["text"]
            finally:
                self.capture.cleanup_session("verify")
            checks.append(("ocr", expect["ocr_contains"].lower() in txt.lower()))
        if not checks:
            return {"verified": None, "how": "no observable state to compare"}
        ok = all(c[1] for c in checks)
        out = {"verified": ok, "checks": {n: v for n, v in checks}}
        if not ok and a in ("click", "keys", "scroll") and not expect:
            out["note"] = "No visible change detected (the app may update later or expose no state)."
        return out

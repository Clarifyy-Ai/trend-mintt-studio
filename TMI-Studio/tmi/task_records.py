"""Unified task records: one row per Auto run in the application DB (<data_dir>/studio.db, table task_records).

Each record keeps the request, attachment names, agent, provider, tools used, plan,
approvals, execution events, errors, outputs, evidence checks and the final status.
Everything written is redacted. State changes are validated against TRANSITIONS.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from tmi.redact import redact

RECEIVED, ANALYZING, PLANNING, VALIDATING = "RECEIVED", "ANALYZING", "PLANNING", "VALIDATING"
WAITING_FOR_APPROVAL, EXECUTING, VERIFYING, DELIVERING = "WAITING_FOR_APPROVAL", "EXECUTING", "VERIFYING", "DELIVERING"
COMPLETED, BLOCKED, NEEDS_USER_INPUT, PAUSED = "COMPLETED", "BLOCKED", "NEEDS_USER_INPUT", "PAUSED"
RETRYING, PARTIALLY_COMPLETED, FAILED, CANCELLED = "RETRYING", "PARTIALLY_COMPLETED", "FAILED", "CANCELLED"

TERMINAL = {COMPLETED, PARTIALLY_COMPLETED, FAILED, CANCELLED}
STATES = {RECEIVED, ANALYZING, PLANNING, VALIDATING, WAITING_FOR_APPROVAL, EXECUTING, VERIFYING, DELIVERING,
          BLOCKED, NEEDS_USER_INPUT, PAUSED, RETRYING} | TERMINAL

TRANSITIONS: dict[str, set[str]] = {
    RECEIVED: {ANALYZING, BLOCKED},
    ANALYZING: {PLANNING, BLOCKED, NEEDS_USER_INPUT},
    PLANNING: {VALIDATING, EXECUTING, WAITING_FOR_APPROVAL, DELIVERING, BLOCKED, NEEDS_USER_INPUT, PAUSED},
    VALIDATING: {EXECUTING, WAITING_FOR_APPROVAL, VERIFYING, PLANNING, BLOCKED},
    WAITING_FOR_APPROVAL: {EXECUTING, VERIFYING, PLANNING, PAUSED},
    EXECUTING: {VERIFYING, WAITING_FOR_APPROVAL, PLANNING, RETRYING, PAUSED, DELIVERING},
    VERIFYING: {VALIDATING, EXECUTING, PLANNING, DELIVERING, RETRYING},
    RETRYING: {EXECUTING, PLANNING},
    PAUSED: {PLANNING, EXECUTING, WAITING_FOR_APPROVAL},
    NEEDS_USER_INPUT: {ANALYZING, PLANNING},
    BLOCKED: {ANALYZING, DELIVERING},
    DELIVERING: {COMPLETED, PARTIALLY_COMPLETED, FAILED, BLOCKED},
}
# Any live task can be cancelled or fail.
for _s in list(TRANSITIONS):
    TRANSITIONS[_s] |= {CANCELLED, FAILED}

LIST_FIELDS = ("tools_used", "plan", "approvals", "events", "errors", "outputs", "validation", "inputs")


class InvalidTransition(ValueError):
    pass


def can_transition(current: str, new: str) -> bool:
    return new in STATES and (current == new and current not in TERMINAL or new in TRANSITIONS.get(current, set()))


class TaskStore:
    """Task records live in the application database (table ``task_records``); a legacy
    ``<data_dir>/tasks.db`` is copied in once and retired to ``tasks.db.migrated.bak``."""

    def __init__(self, data_dir, secrets: list[str] | None = None):
        from tmi.db_core import ThreadLocalConnections, app_db_path, ensure_app_schema
        from tmi.db_core.consolidate import consolidate_legacy

        self.path = app_db_path(data_dir)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.secrets = [s for s in (secrets or []) if s]
        self._lock = threading.Lock()
        self._pool = ThreadLocalConnections(self.path)  # one connection per thread (WAL)
        conn = self._pool.get()
        ensure_app_schema(conn)
        consolidate_legacy(conn, Path(data_dir), only=("tasks.db",))

    def _conn(self):
        return self._pool.get()

    def close(self) -> None:
        self._pool.close_all()

    def _clean(self, value):
        if isinstance(value, str):
            return redact(value, self.secrets)
        if isinstance(value, dict):
            return {k: self._clean(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self._clean(v) for v in value]
        return value

    def _save(self, rec: dict) -> dict:
        rec = self._clean(rec)
        rec["updated"] = time.time()
        with self._conn() as c:
            c.execute("INSERT OR REPLACE INTO task_records (id, created, updated, status, data) VALUES (?,?,?,?,?)",
                      (rec["id"], rec["created"], rec["updated"], rec["status"],
                       json.dumps(rec, ensure_ascii=False, default=str)))
        return rec

    def create(self, task_id: str, *, request: str, inputs=(), agent: str = "", provider: str = "",
               kind: str = "auto") -> dict:
        now = time.time()
        rec = {"id": task_id, "kind": kind, "created": now, "updated": now, "status": RECEIVED,
               "request": request, "agent": agent, "provider": provider, "final": "",
               **{f: [] for f in LIST_FIELDS}}
        rec["inputs"] = [Path(str(i)).name for i in inputs]  # names only, never paths/content
        rec["events"].append({"t": now, "state": RECEIVED})
        with self._lock:
            return self._save(rec)

    def get(self, task_id: str) -> dict | None:
        with self._conn() as c:
            row = c.execute("SELECT data FROM task_records WHERE id=?", (task_id,)).fetchone()
        return json.loads(row["data"]) if row else None

    def list(self, limit: int = 50) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT data FROM task_records ORDER BY created DESC LIMIT ?", (int(limit),)).fetchall()
        out = []
        for r in rows:
            d = json.loads(r["data"])
            out.append({k: d.get(k) for k in ("id", "kind", "created", "updated", "status", "request",
                                               "agent", "provider")})
        return out

    def update(self, task_id: str, *, state: str | None = None, note: str = "", **fields) -> dict:
        """Apply fields (list fields are appended to) and optionally a validated state change."""
        with self._lock:
            rec = self.get(task_id)
            if rec is None:
                raise KeyError(task_id)
            if state and state != rec["status"]:
                if not can_transition(rec["status"], state):
                    raise InvalidTransition(f"{rec['status']} -> {state}")
                rec["status"] = state
                rec["events"].append({"t": time.time(), "state": state, **({"note": note} if note else {})})
            elif note:
                rec["events"].append({"t": time.time(), "note": note})
            for key, value in fields.items():
                if key in LIST_FIELDS:
                    if key == "tools_used" and value in rec[key]:
                        continue
                    rec[key].append(value)
                else:
                    rec[key] = value
            return self._save(rec)

    def transition(self, task_id: str, state: str, note: str = "") -> dict:
        return self.update(task_id, state=state, note=note)


_STORES: dict[str, TaskStore] = {}


def store_for(data_dir, secrets: list[str] | None = None) -> TaskStore:
    key = str(Path(data_dir).resolve())
    st = _STORES.get(key)
    if st is None or not st.path.exists():
        st = _STORES[key] = TaskStore(data_dir, secrets)
    if secrets:
        st.secrets = [s for s in secrets if s]
    return st


# ---------------------------------------------------------------- evidence checks
def _check(name: str, passed, detail: str) -> dict:
    return {"id": name, "passed": passed, "detail": detail}


def verify_image(path) -> list[dict]:
    p = Path(str(path))
    checks = [_check("image_exists", p.is_file(), p.name)]
    if not p.is_file():
        return checks
    try:
        from PIL import Image

        with Image.open(p) as im:
            im.verify()
        with Image.open(p) as im:
            w, h = im.size
        checks.append(_check("image_opens", True, im.format or "ok"))
        checks.append(_check("image_dimensions", w > 0 and h > 0, f"{w}x{h}"))
    except Exception as exc:  # noqa: BLE001
        checks.append(_check("image_opens", False, f"{type(exc).__name__}"))
    return checks


def verify_video(path) -> list[dict]:
    try:
        from tmi.video_qc import inspect_video

        report = inspect_video(Path(str(path)), require_audio=False)
        return [_check("video_" + c["id"], c["passed"], c["detail"]) for c in report["checks"]]
    except Exception as exc:  # noqa: BLE001
        return [_check("video_ffprobe", False, f"{type(exc).__name__}: {exc}")]


def verify_research(result: dict) -> list[dict]:
    urls = [s.get("url") for s in (result.get("sources") or []) if isinstance(s, dict)]
    urls = [u for u in urls if isinstance(u, str) and u.startswith(("http://", "https://"))]
    return [_check("research_sources", bool(urls), f"{len(urls)} source URL(s)")]


def verify_terminal(result: dict) -> list[dict]:
    code = result.get("exit_code")
    if code is None:
        return [_check("terminal_exit_code", None, "not executed (proposal only) — unverified")]
    return [_check("terminal_exit_code", code == 0, f"exit {code}")]


def verify_tests(result: dict) -> list[dict]:
    passed = result.get("passed", result.get("tests_passed"))
    if passed is None and "returncode" in result:
        passed = result["returncode"] == 0
    if passed is None:
        return [_check("tests", None, "no test result")]
    return [_check("tests", bool(passed), "tests passed" if passed else "tests failed")]


def _result_paths(result: dict) -> list[str]:
    paths = [p for p in (result.get("paths") or []) if isinstance(p, str)]
    if isinstance(result.get("path"), str):
        paths.append(result["path"])
    return paths


def verify_tool_result(tool: str, result: dict, resolve_path=None) -> list[dict]:
    """Evidence for one tool result. Empty list = nothing to verify for this tool."""
    if not isinstance(result, dict) or "__pause__" in result:
        return []
    if result.get("error"):
        return [_check(f"{tool}_ok", False, str(result["error"])[:200])] if tool in VERIFIED_TOOLS else []
    fix = resolve_path or (lambda p: p)
    if tool == "generate_image":
        paths = _result_paths(result)
        return [dict(c, group=p) for p in paths for c in verify_image(fix(p))] or [_check("image_exists", False, "no output path")]
    if tool == "generate_video":
        paths = _result_paths(result)
        return [dict(c, group=p) for p in paths for c in verify_video(fix(p))] or [_check("video_exists", False, "no output path")]
    if tool == "web_research":
        return verify_research(result)
    if tool in ("run_terminal_command", "run_command"):
        return verify_terminal(result)
    if tool == "run_tests":
        return verify_tests(result)
    return []


VERIFIED_TOOLS = {"generate_image", "generate_video", "web_research", "run_terminal_command", "run_command",
                  "run_tests"}


def final_status(checks: list[dict], had_error: bool = False) -> str:
    """Only verified evidence counts; model text never turns a failed check into success."""
    groups: dict = {}
    for i, c in enumerate(checks):  # all checks of one output must pass for it to count
        if c.get("passed") is None:
            continue
        key = (c.get("tool"), c.get("group")) if c.get("group") else i
        groups[key] = groups.get(key, True) and c["passed"] is True
    failed = not all(groups.values()) or had_error
    passed = any(groups.values())
    if not failed:
        return COMPLETED
    return PARTIALLY_COMPLETED if passed else FAILED

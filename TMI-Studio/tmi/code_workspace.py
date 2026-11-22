"""Cursor-like code workspace: tree/read/save, pending AI edits, and the coding agent mode.

Safety rules:
- Every path goes through CodeAssist.resolve (symlinks followed, must stay inside the root).
- Writes to .git/ and .env* are refused; agent tools cannot read .env* either.
- AI edits are stored as pending diffs and only written when the owner accepts them
  (or when the owner switched on auto-accept for this session).
- Every write (save, accept) is backed up on the shared undo stack.
- run_tests only runs allowlisted commands; anything else becomes a terminal proposal
  that the owner must Run.
- File text and command output are redacted before they reach the model.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import threading
import uuid
from pathlib import Path

from tmi.tools.code_assist import (CodeAssist, WorkspaceError, _protected, atomic_write_json, parse_test_command,
                                   read_json)

TREE_IGNORE = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build",
               ".mypy_cache", ".pytest_cache", ".idea", ".tox"}
MAX_EDIT_BYTES = 512 * 1024
READ_LINES = 250
TOOL_TEXT_LIMIT = 3500
DEFAULT_MAX_ITERATIONS = 5
CODING_MAX_TURNS = 24
KEEP_FULL_TOOL_RESULTS = 8

CODING_SYSTEM = (
    "You are a careful coding agent working inside one workspace folder. Work in this loop: "
    "1) call plan once with short steps; 2) read only the line ranges you need (search first); "
    "3) change code with edit_file (exact unique old text -> new text) or write_file for new files; "
    "4) call run_tests; 5) if tests fail, read the failure, fix, and run tests again. "
    "Edits are proposed diffs the owner may accept or reject. Other shell commands are only proposed "
    "via run_command for the owner to run. Stop and summarize briefly when tests pass. Never claim "
    "something passed unless run_tests said so."
)


KEEP_DONE_EDITS = 20


def _hash(text: str | None) -> str | None:
    return None if text is None else hashlib.sha256(text.encode("utf-8")).hexdigest()


def _state_file(data_dir) -> Path | None:
    return Path(data_dir) / "code_workspace" / "state.json" if data_dir else None


class Workspace:
    def __init__(self, root, settings=None, state_dir=None):
        self.state_dir = Path(state_dir) if state_dir else (
            Path(settings.data_dir) if getattr(settings, "data_dir", None) else None)
        self.assist = CodeAssist(root, settings=settings, state_dir=self.state_dir)
        self.root = self.assist.root
        self.settings = settings
        self.edits: dict[str, dict] = {}
        self._lock = threading.Lock()
        self.__dict__["auto_accept"] = False
        self._load_state()

    def __setattr__(self, name, value):
        super().__setattr__(name, value)
        if name == "auto_accept" and "edits" in self.__dict__:
            self._save_state()  # the server flips this attribute directly

    @property
    def data_dir(self) -> Path | None:
        base = getattr(self.settings, "data_dir", None)
        return Path(base) if base else self.state_dir

    # ---- persistence ----------------------------------------------------------
    def _load_state(self) -> None:
        f = _state_file(self.state_dir)
        state = read_json(f, None) if f else None
        if not isinstance(state, dict) or state.get("root") != str(self.root):
            return
        self.__dict__["auto_accept"] = bool(state.get("auto_accept"))
        for edit in state.get("edits") or []:
            if isinstance(edit, dict) and edit.get("id") and "new" in edit:
                edit.setdefault("old", None)  # base text is not stored; base_hash guards staleness
                self.edits[edit["id"]] = edit

    def _save_state(self) -> None:
        f = _state_file(self.state_dir)
        if not f:
            return
        pending = [e for e in self.edits.values() if e["status"] == "pending"]
        done = [e for e in self.edits.values() if e["status"] != "pending"][-KEEP_DONE_EDITS:]
        keep = {e["id"] for e in pending + done}
        for k in [k for k in self.edits if k not in keep]:
            del self.edits[k]
        edits = [{k: v for k, v in e.items() if k != "old"} for e in self.edits.values()]
        try:
            atomic_write_json(f, {"root": str(self.root), "auto_accept": self.auto_accept, "edits": edits})
        except OSError:
            pass

    # ---- paths / tree -------------------------------------------------------
    def resolve(self, path: str, *, for_write: bool = False) -> Path:
        path = (path or "").replace("\\", "/").strip()
        return self.assist.resolve(path, for_write=for_write)

    def rel(self, full: Path) -> str:
        return full.relative_to(self.root).as_posix()

    def tree(self, path: str = "") -> list[dict]:
        base = self.root if not (path or "").strip(" ./") else self.resolve(path)
        if not base.is_dir():
            raise WorkspaceError(f"Not a folder: {path}")
        out = []
        for child in base.iterdir():
            if child.name in TREE_IGNORE:
                continue
            try:
                real = child.resolve()
                real.relative_to(self.root)
            except (OSError, ValueError):
                continue  # symlink escaping the workspace
            is_dir = real.is_dir()
            out.append({"name": child.name, "path": child.relative_to(self.root).as_posix(), "dir": is_dir})
        out.sort(key=lambda e: (not e["dir"], e["name"].lower()))
        return out

    # ---- read / save ----------------------------------------------------------
    def read(self, path: str) -> dict:
        full = self.resolve(path)
        if not full.is_file():
            raise WorkspaceError(f"Not a file: {path}")
        if full.stat().st_size > MAX_EDIT_BYTES:
            raise WorkspaceError(f"{path} is too large to open ({full.stat().st_size} bytes)")
        data = full.read_bytes()
        if b"\x00" in data[:8192]:
            raise WorkspaceError(f"{path} looks like a binary file")
        return {"path": self.rel(full), "text": data.decode("utf-8", errors="replace"),
                "protected": _protected(full.relative_to(self.root))}

    def _write(self, full: Path, text: str) -> None:
        original = full.read_bytes() if full.is_file() else None
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(text.encode("utf-8"))
        self.assist.push_undo({str(full): original})

    def save(self, path: str, text: str) -> dict:
        if not isinstance(text, str):
            raise WorkspaceError("text must be a string")
        if len(text.encode("utf-8")) > MAX_EDIT_BYTES:
            raise WorkspaceError("File is too large to save here")
        full = self.resolve(path, for_write=True)
        with self._lock:
            self._write(full, text)
        return {"saved": True, "path": self.rel(full), "undo_available": True}

    def undo(self) -> dict:
        with self._lock:
            return self.assist.undo()

    # ---- pending edits --------------------------------------------------------
    def current_text(self, path: str) -> str | None:
        full = self.resolve(path)
        if not full.is_file():
            return None
        return full.read_bytes().decode("utf-8", errors="replace")

    def propose(self, path: str, new_text: str, *, run_id: str = "", note: str = "") -> dict:
        full = self.resolve(path, for_write=True)
        rel = self.rel(full)
        if len(new_text.encode("utf-8")) > MAX_EDIT_BYTES:
            raise WorkspaceError("Proposed file is too large")
        old = self.current_text(rel)
        if old == new_text:
            raise WorkspaceError(f"No change for {rel}")
        diff = "".join(difflib.unified_diff((old or "").splitlines(True), new_text.splitlines(True),
                                            fromfile="/dev/null" if old is None else f"a/{rel}",
                                            tofile=f"b/{rel}"))
        edit = {"id": uuid.uuid4().hex[:10], "path": rel, "old": old, "new": new_text, "diff": diff,
                "is_new": old is None, "status": "pending", "run_id": run_id, "note": note,
                "base_hash": _hash(old)}
        with self._lock:
            self.edits[edit["id"]] = edit
            self._save_state()
        if self.auto_accept:
            self.accept(edit["id"])
        return edit

    def _edit(self, edit_id: str) -> dict:
        edit = self.edits.get(edit_id)
        if edit is None:
            raise WorkspaceError(f"Unknown edit {edit_id}")
        return edit

    def accept(self, edit_id: str) -> dict:
        with self._lock:
            edit = self._edit(edit_id)
            if edit["status"] != "pending":
                raise WorkspaceError(f"Edit is already {edit['status']}")
            full = self.resolve(edit["path"], for_write=True)
            now = full.read_bytes().decode("utf-8", errors="replace") if full.is_file() else None
            if _hash(now) != edit.get("base_hash", _hash(edit.get("old"))):
                edit["status"] = "stale"
                self._save_state()
                raise WorkspaceError(f"{edit['path']} changed since the edit was proposed; ask again")
            self._write(full, edit["new"])
            edit["status"] = "accepted"
            self._save_state()
        return public_edit(edit)

    def reject(self, edit_id: str) -> dict:
        with self._lock:
            edit = self._edit(edit_id)
            if edit["status"] == "pending":
                edit["status"] = "rejected"
                self._save_state()
        return public_edit(edit)

    def pending(self) -> list[dict]:
        return [public_edit(e) for e in self.edits.values() if e["status"] == "pending"]


def public_edit(edit: dict) -> dict:
    return {k: edit[k] for k in ("id", "path", "diff", "is_new", "status", "run_id", "note")}


# ---- registry ---------------------------------------------------------------
_CURRENT: dict[str, Workspace] = {}


def open_workspace(root, settings=None) -> Workspace:
    root = str(root or "").strip().strip('"')
    if not root:
        raise WorkspaceError("Choose a folder")
    path = Path(root).expanduser()
    if not path.is_absolute():
        raise WorkspaceError("Use an absolute folder path")
    _RESTORE["done"] = True
    ws = _CURRENT.get("ws")
    if ws is not None and ws.root == path.resolve():
        ws.settings = settings or ws.settings
        if ws.state_dir is None and ws.data_dir is not None:
            ws.state_dir = ws.data_dir
            ws._save_state()
        return ws
    ws = Workspace(path, settings=settings)
    _CURRENT["ws"] = ws
    ws._save_state()  # remember the open root
    from tmi.tools import code_assist
    code_assist._WORKSPACE["current"] = ws.assist  # existing code_* tools share the same root
    if settings is not None:
        _remember(settings, str(ws.root))
    return ws


_RESTORE: dict[str, bool] = {}


def restore(data_dir, settings=None) -> Workspace | None:
    """Reopen the workspace saved under data_dir (after an app restart)."""
    f = _state_file(data_dir)
    state = read_json(f, None) if f else None
    root = state.get("root") if isinstance(state, dict) else None
    if not root or not Path(root).is_dir():
        return None
    try:
        ws = Workspace(root, settings=settings, state_dir=data_dir)
    except (WorkspaceError, OSError):
        return None
    _CURRENT["ws"] = ws
    _RESTORE["done"] = True
    from tmi.tools import code_assist
    code_assist._WORKSPACE["current"] = ws.assist
    return ws


def current() -> Workspace:
    ws = _CURRENT.get("ws")
    if ws is None and not _RESTORE.get("done"):
        _RESTORE["done"] = True
        try:
            from tmi.paths import data_dir
            ws = restore(data_dir())
        except Exception:  # noqa: BLE001
            ws = None
    if ws is None:
        raise WorkspaceError("Open a workspace folder first")
    return ws


def _recent_file(settings) -> Path | None:
    base = getattr(settings, "data_dir", None)
    return Path(base) / "code_recent.json" if base else None


def recent(settings) -> list[str]:
    f = _recent_file(settings)
    try:
        return [str(x) for x in json.loads(f.read_text(encoding="utf-8"))][:10] if f and f.is_file() else []
    except (OSError, ValueError):
        return []


def _remember(settings, root: str) -> None:
    f = _recent_file(settings)
    if not f:
        return
    items = [root] + [r for r in recent(settings) if r != root]
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(items[:10]), encoding="utf-8")
    except OSError:
        pass


# ---- coding agent tools -----------------------------------------------------
def _redact(studio, text: str) -> str:
    from tmi.tools.terminal import redact_output
    return redact_output(text, studio.settings)


def _cap(text: str, limit: int = TOOL_TEXT_LIMIT, tail: bool = False) -> str:
    if len(text) <= limit:
        return text
    return ("...[clipped]\n" + text[-limit:]) if tail else (text[:limit] + "\n...[clipped]")


def _no_secret_file(rel: str) -> None:
    if _protected(Path(rel)):
        raise WorkspaceError(f"{rel} is protected (.env/.git) and is not shared with the model")


def _run_workspace(run) -> Workspace:
    ws = run.get("code_workspace")
    if ws is None and run.get("code_root"):  # restored after restart
        cur = _CURRENT.get("ws")
        if cur is not None and str(cur.root) == run["code_root"]:
            ws = cur
        elif run.get("data_dir") and Path(run["code_root"]).is_dir():
            ws = Workspace(run["code_root"], state_dir=run["data_dir"])
        if ws is not None:
            run["code_workspace"] = ws
    if ws is None:
        raise WorkspaceError("Coding run has no owner-selected workspace")
    return ws


def _c_plan(studio, run, args):
    steps = [str(s)[:200] for s in (args.get("steps") or []) if str(s).strip()][:12]
    if not steps:
        return {"error": "steps is required"}
    run["plan"] = steps
    return {"status": "plan recorded", "steps": len(steps)}


def _c_list(studio, run, args):
    ws = _run_workspace(run)
    glob = str(args.get("glob") or "**/*")
    files = [f for f in ws.assist.list_files(glob, limit=300)
             if not any(p in TREE_IGNORE for p in f.split("/"))]
    return {"files": files[:200], "more": len(files) > 200}


def _c_read(studio, run, args):
    ws = _run_workspace(run)
    rel = str(args.get("path") or "")
    full = ws.resolve(rel)
    _no_secret_file(ws.rel(full))
    start = int(args.get("start") or 1)
    end = args.get("end")
    end = int(end) if end else start + READ_LINES - 1
    end = min(end, start + READ_LINES - 1)
    res = ws.assist.read_file(ws.rel(full), start, end)
    numbered = "\n".join(f"{i}: {line}" for i, line in enumerate(res["text"].split("\n"), res["start"]))
    return {"path": res["path"], "start": res["start"], "end": res["end"], "total_lines": res["total_lines"],
            "text": _cap(_redact(studio, numbered))}


def _c_search(studio, run, args):
    ws = _run_workspace(run)
    hits = [h for h in ws.assist.search(str(args.get("regex") or ""), str(args.get("glob") or "**/*"))
            if not _protected(Path(h["path"]))][:40]
    return {"matches": [{**h, "text": _redact(studio, h["text"][:160])} for h in hits]}


def _edit_result(studio, run, edit: dict):
    if edit["status"] == "accepted":
        return {"status": "applied", "path": edit["path"], "note": "Auto-accept is on; the file was written."}
    return {"__pause__": {"kind": "edit", "edit_id": edit["id"], "path": edit["path"],
                          "title": f"Apply AI edit to {edit['path']}?", "detail": edit["diff"],
                          "action": {"do": "accept_edit", "edit_id": edit["id"]}}}


def _c_write(studio, run, args):
    ws = _run_workspace(run)
    content = args.get("content")
    if not isinstance(content, str):
        return {"error": "content must be a string"}
    return _edit_result(studio, run, ws.propose(str(args.get("path") or ""), content, run_id=run["id"]))


def _c_edit(studio, run, args):
    ws = _run_workspace(run)
    rel = str(args.get("path") or "")
    old_s, new_s = args.get("old"), args.get("new")
    if not isinstance(old_s, str) or not isinstance(new_s, str) or not old_s:
        return {"error": "old and new must be strings; old must not be empty"}
    text = ws.current_text(rel)
    if text is None:
        return {"error": f"{rel} does not exist; use write_file to create it"}
    count = text.count(old_s)
    if count != 1:
        return {"error": f"old text found {count} times in {rel}; include more context so it is unique"}
    return _edit_result(studio, run, ws.propose(rel, text.replace(old_s, new_s, 1), run_id=run["id"]))


def _propose_terminal(studio, run, command: str, reason: str) -> dict:
    from tmi.tools import terminal

    rec = terminal.get_manager(studio).propose(command, "powershell", str(_run_workspace(run).root), reason)
    return {"status": "proposed; not run", "id": rec["id"], "risk": rec["risk"],
            "note": "The owner must press Run in the terminal panel; you will not see the output.",
            "__ui__": {"terminal": terminal.get_manager(studio)._public(rec)}}


def _c_tests(studio, run, args):
    ws = _run_workspace(run)
    command = str(args.get("command") or "python -m pytest -q").strip()
    try:
        parse_test_command(command)
    except WorkspaceError as exc:
        out = _propose_terminal(studio, run, command, "Requested by the coding agent as a test command")
        out["note"] = f"{exc} It was proposed in the terminal panel instead. " + out["note"]
        return out
    run["test_runs"] = run.get("test_runs", 0) + 1
    res = ws.assist.run_tests(command, timeout=float(args.get("timeout") or 300))
    run["tests_passed"] = bool(res["passed"])
    output = _redact(studio, (res["stdout"] or "") + ("\n" + res["stderr"] if res["stderr"] else ""))
    return {"status": "passed" if res["passed"] else "failed", "exit_code": res["exit_code"],
            "timed_out": res["timed_out"], "iteration": run["test_runs"], "output": _cap(output, 2500, tail=True)}


def _c_command(studio, run, args):
    command = str(args.get("command") or "").strip()
    if not command:
        return {"error": "command is required"}
    return _propose_terminal(studio, run, command, str(args.get("reason") or ""))


def _tools():
    from tmi.auto_agent import AutoTool, _s

    return [
        AutoTool("plan", "Record your short step-by-step plan (shown to the owner).",
                 {"steps": {"type": "array", "items": {"type": "string"}}}, ["steps"], _c_plan),
        AutoTool("list_files", "List workspace files matching a glob.", {"glob": _s("e.g. **/*.py")}, [], _c_list),
        AutoTool("read_file", f"Read a file with line numbers (max {READ_LINES} lines per call; pass start/end).",
                 {"path": _s(), "start": {"type": "integer"}, "end": {"type": "integer"}}, ["path"], _c_read),
        AutoTool("search", "Regex search across workspace files (max 40 hits).",
                 {"regex": _s(), "glob": _s()}, ["regex"], _c_search),
        AutoTool("write_file", "Create or fully replace a file (proposed diff; owner accepts).",
                 {"path": _s(), "content": _s()}, ["path", "content"], _c_write),
        AutoTool("edit_file", "Replace one exact, unique snippet in a file (proposed diff; owner accepts).",
                 {"path": _s(), "old": _s("exact existing text"), "new": _s("replacement")},
                 ["path", "old", "new"], _c_edit),
        AutoTool("run_tests", "Run an allowlisted test command (pytest / python -m pytest / unittest / npm test).",
                 {"command": _s("default: python -m pytest -q"), "timeout": {"type": "number"}}, [], _c_tests),
        AutoTool("run_command", "Propose any other shell command; the owner decides whether to run it.",
                 {"command": _s(), "reason": _s()}, ["command", "reason"], _c_command),
    ]


CODE_TOOLS: list = []


def code_tools() -> list:
    if not CODE_TOOLS:
        CODE_TOOLS.extend(_tools())
    return CODE_TOOLS


def start_coding_run(studio, agent: dict, conv_id: str, text: str, chat_approval: str = "",
                     max_iterations: int = DEFAULT_MAX_ITERATIONS) -> dict:
    from tmi import auto_agent

    ws = current()
    if ws.data_dir is not None and ws.data_dir.resolve() != Path(studio.settings.data_dir).resolve():
        raise WorkspaceError("Selected code workspace belongs to another local profile")
    run = auto_agent.start_run(studio, agent, conv_id, text, chat_approval)
    run["code_workspace"] = ws
    run["transcript"][0] = {"role": "system", "content": CODING_SYSTEM + f"\nWorkspace root: {ws.root.name}"}
    # keep only the last 4 prior messages for coding runs (token economy)
    head, rest = run["transcript"][:1], run["transcript"][1:]
    run["transcript"] = head + rest[-5:]
    run.update(mode="code", plan=[], test_runs=0, tests_passed=None,
               max_iterations=max(1, min(int(max_iterations or DEFAULT_MAX_ITERATIONS), 20)),
               max_turns=CODING_MAX_TURNS, result_limit=TOOL_TEXT_LIMIT)
    return run


def compact_transcript(run: dict) -> None:
    """Shrink old tool results so long coding loops stay within a small context."""
    tool_items = [t for t in run["transcript"] if t["role"] == "tool"]
    for item in tool_items[:-KEEP_FULL_TOOL_RESULTS]:
        if len(item["content"]) > 200:
            item["content"] = item["content"][:200] + "... [older result elided]"


def execute_action(studio, run, action: dict) -> dict:
    if action["do"] == "accept_edit":
        edit = _run_workspace(run).accept(action["edit_id"])
        return {"status": "applied", "path": edit["path"]}
    raise ValueError(f"Unknown action {action['do']}")


def find_run_for_edit(edit_id: str) -> str | None:
    from tmi import auto_agent

    for run_id, run in auto_agent.RUNS.items():
        p = run.get("pending")
        if run["status"] == "awaiting_approval" and p and p.get("kind") == "edit" and p.get("edit_id") == edit_id:
            return run_id
    return None

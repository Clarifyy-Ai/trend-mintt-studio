"""Workspace-scoped code assistant: read, search, LLM-proposed diffs, gated patching.

Safety rules:
- Every path is resolved (following symlinks) and must stay inside the workspace root.
- Writes to .git/ and .env* files are refused.
- apply_patch needs approved=True; every touched file is backed up for undo().
- propose_fix goes through the provider adapters, so Gate.run_paid enforces
  mode, approval and budget before any request.
- run_tests only runs allowlisted argv prefixes, never with shell=True.
"""

from __future__ import annotations

import base64
import fnmatch
import hashlib
import json
import os
import tempfile
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from tmi.redact import redact

MAX_READ_BYTES = 512 * 1024
MAX_OUTPUT = 64 * 1024
MAX_SEARCH_HITS = 200
SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", ".mypy_cache", ".pytest_cache"}
ALLOWED_TEST_PREFIXES = (
    ("pytest",),
    ("python", "-m", "pytest"),
    ("python", "-m", "unittest"),
    ("npm", "test"),
)
_SHELL_META = re.compile(r"[;&|<>`$\n\r]")


UNDO_MAX_ENTRIES = 20
UNDO_MAX_BYTES = 8 * 1024 * 1024


def atomic_write_json(path, data) -> None:
    """Write JSON via temp file + os.replace so a crash never leaves a half-written file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, default=str)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def _undo_file(root: Path, state_dir) -> Path | None:
    if not state_dir:
        return None
    key = hashlib.sha1(str(root).lower().encode("utf-8")).hexdigest()[:16]
    return Path(state_dir) / "code_workspace" / f"undo-{key}.json"


class WorkspaceError(ValueError):
    pass


class PatchError(ValueError):
    pass


def _protected(rel: Path) -> bool:
    parts = [p.lower() for p in rel.parts]
    if any(part in {".git", ".aws", ".ssh", ".gnupg", ".azure"} for part in parts):
        return True
    name = parts[-1] if parts else ""
    return (name == ".env" or name.startswith(".env.")
            or name in {"credentials.json", "token.json", ".npmrc", ".pypirc", ".netrc",
                        "id_rsa", "id_ed25519"}
            or rel.suffix.lower() in {".pem", ".p12", ".pfx", ".key"})


class CodeAssist:
    def __init__(self, root, *, settings=None, gate=None, transport=None, llm_provider: str = "openai", model: str = "",
                 state_dir=None):
        root = Path(root)
        if not root.is_dir():
            raise WorkspaceError(f"Workspace root {root} is not a directory")
        self.root = root.resolve()
        self.settings = settings
        self.gate = gate
        self.transport = transport
        self.llm_provider = llm_provider
        self.model = model
        self._undo_stack: list[dict[str, bytes | None]] = []
        self._undo_path = _undo_file(self.root, state_dir or getattr(settings, "data_dir", None))
        self._load_undo()

    # ---- persistent undo stack ---------------------------------------------
    def _load_undo(self) -> None:
        if not self._undo_path:
            return
        for entry in read_json(self._undo_path, []) or []:
            try:
                self._undo_stack.append({name: (None if data is None else base64.b64decode(data))
                                         for name, data in entry.items()})
            except (TypeError, ValueError, AttributeError):
                continue

    def _save_undo(self) -> None:
        # cap by count and total size (oldest dropped first)
        del self._undo_stack[:-UNDO_MAX_ENTRIES]
        while self._undo_stack and sum(len(d or b"") for e in self._undo_stack for d in e.values()) > UNDO_MAX_BYTES:
            self._undo_stack.pop(0)
        if not self._undo_path:
            return
        data = [{name: (None if d is None else base64.b64encode(d).decode("ascii")) for name, d in e.items()}
                for e in self._undo_stack]
        try:
            atomic_write_json(self._undo_path, data)
        except OSError:
            pass

    def push_undo(self, backup: dict) -> None:
        self._undo_stack.append(backup)
        self._save_undo()

    # ---- paths -------------------------------------------------------------
    def resolve(self, path: str, *, for_write: bool = False) -> Path:
        if not isinstance(path, str) or not path.strip() or "\x00" in path:
            raise WorkspaceError("Path is empty or invalid")
        candidate = Path(path)
        if candidate.is_absolute() or candidate.drive or path.startswith(("/", "\\")):
            raise WorkspaceError(f"Absolute paths are not allowed: {path}")
        full = (self.root / candidate).resolve()  # follows symlinks
        try:
            rel = full.relative_to(self.root)
        except ValueError:
            raise WorkspaceError(f"Path escapes the workspace: {path}") from None
        if _protected(rel) or _protected(candidate):
            raise WorkspaceError(f"Secret or protected path is unavailable: {rel.as_posix()}")
        return full

    def _rel(self, full: Path) -> str:
        return full.relative_to(self.root).as_posix()

    # ---- read tools --------------------------------------------------------
    def _walk(self):
        for path in sorted(self.root.rglob("*")):
            rel = path.relative_to(self.root)
            if any(part in SKIP_DIRS for part in rel.parts):
                continue
            if _protected(rel):
                continue
            if not path.is_file():
                continue
            try:
                path.resolve().relative_to(self.root)
            except ValueError:
                continue  # symlink pointing outside
            yield path, rel.as_posix()

    def list_files(self, glob: str = "**/*", limit: int = 1000) -> list[str]:
        out = []
        for _, rel in self._walk():
            if fnmatch.fnmatch(rel, glob) or (glob.startswith("**/") and fnmatch.fnmatch(rel, glob[3:])):
                out.append(rel)
                if len(out) >= limit:
                    break
        return out

    def read_file(self, path: str, start: int | None = None, end: int | None = None) -> dict:
        full = self.resolve(path)
        if not full.is_file():
            raise WorkspaceError(f"Not a file: {path}")
        if full.stat().st_size > MAX_READ_BYTES:
            raise WorkspaceError(f"{path} is larger than {MAX_READ_BYTES} bytes")
        lines = full.read_text(encoding="utf-8", errors="replace").splitlines()
        s = max(1, int(start or 1))
        e = min(len(lines), int(end or len(lines)))
        return {"path": self._rel(full), "start": s, "end": e, "total_lines": len(lines),
                "text": "\n".join(lines[s - 1:e])}

    def search(self, regex: str, glob: str = "**/*") -> list[dict]:
        try:
            pattern = re.compile(regex)
        except re.error as exc:
            raise WorkspaceError(f"Bad regex: {exc}") from None
        hits = []
        for rel in self.list_files(glob, limit=100000):
            full = self.root / rel
            if full.stat().st_size > MAX_READ_BYTES:
                continue
            try:
                text = full.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for no, line in enumerate(text.splitlines(), 1):
                if pattern.search(line):
                    hits.append({"path": rel, "line": no, "text": line[:300]})
                    if len(hits) >= MAX_SEARCH_HITS:
                        return hits
        return hits

    # ---- LLM ---------------------------------------------------------------
    def propose_fix(self, issue_text: str, approval_id: str = "", files: list[str] | None = None) -> dict:
        if self.settings is None or self.gate is None or self.transport is None:
            raise WorkspaceError("propose_fix needs settings, gate and transport")
        from tmi import providers

        context = []
        for rel in (files or [])[:8]:
            body = self.read_file(rel)["text"][:20000]
            context.append(f"--- FILE {rel} ---\n{body}")
        prompt = (
            "You are a careful code assistant. Reply with ONLY a unified diff (---/+++ with a/ b/ "
            "prefixes, @@ hunks) that fixes the issue. Paths are relative to the workspace root.\n\n"
            f"ISSUE:\n{issue_text}\n\n" + "\n\n".join(context)
        )
        result = providers.llm_text(self.settings, self.gate, self.transport, provider=self.llm_provider,
                                    prompt=prompt, model=self.model,
                                    approval_id=approval_id, operation="code_propose_fix")
        diff = extract_diff(result.get("text", ""))
        out = {"diff": diff, "applied": False, "note": "Review, then call apply_patch with approved=true."}
        if result.get("fallback_notice"):
            out["fallback_notice"] = result["fallback_notice"]
        return out

    # ---- patching ----------------------------------------------------------
    def apply_patch(self, diff: str, approved: bool = False) -> dict:
        if approved is not True:
            raise PatchError("Patch not applied: explicit approval (approved=true) is required.")
        files = parse_unified_diff(diff)
        if not files:
            raise PatchError("No file changes found in diff")
        planned: dict[Path, bytes | None] = {}
        backup: dict[str, bytes | None] = {}
        for fp in files:
            if fp["old"] and fp["new"] and fp["old"] != fp["new"]:
                raise PatchError("Renames are not supported")
            target = fp["new"] or fp["old"]
            if not target:
                raise PatchError("Diff entry has no path")
            full = self.resolve(target, for_write=True)
            original = full.read_bytes() if full.is_file() else None
            if fp["old"] is None and original is not None:
                raise PatchError(f"{target} already exists")
            if fp["old"] is not None and original is None:
                raise PatchError(f"{target} does not exist")
            old_text = (original or b"").decode("utf-8")
            if fp["new"] is None:
                planned[full] = None
            else:
                planned[full] = _apply_hunks(old_text, fp["hunks"], target).encode("utf-8")
            backup[str(full)] = original
        # Every hunk verified before the first write.
        for full, data in planned.items():
            if data is None:
                full.unlink()
            else:
                full.parent.mkdir(parents=True, exist_ok=True)
                full.write_bytes(data)
        self.push_undo(backup)
        return {"applied": True, "files": sorted(self._rel(p) for p in planned), "undo_available": True}

    def undo(self) -> dict:
        if not self._undo_stack:
            raise PatchError("Nothing to undo")
        backup = self._undo_stack.pop()
        self._save_undo()
        restored = []
        for name, data in backup.items():
            full = Path(name)
            if data is None:
                if full.exists():
                    full.unlink()
            else:
                full.parent.mkdir(parents=True, exist_ok=True)
                full.write_bytes(data)
            restored.append(self._rel(full))
        return {"undone": True, "files": sorted(restored)}

    # ---- tests -------------------------------------------------------------
    def run_tests(self, command="pytest -q", timeout: float = 300) -> dict:
        argv = parse_test_command(command)
        if argv[0] == "pytest":
            argv = ["python", "-m", "pytest"] + argv[1:]
        if argv[0] == "python":
            resolved = sys.executable
        else:
            resolved = shutil.which(argv[0])
            if not resolved:
                raise WorkspaceError(f"{argv[0]} is not installed")
        real = [resolved] + argv[1:]
        timeout = max(1.0, min(float(timeout), 1800.0))
        secrets = self.settings.secret_values() if self.settings is not None else []
        try:
            proc = subprocess.run(real, cwd=str(self.root), capture_output=True, timeout=timeout,
                                  shell=False, stdin=subprocess.DEVNULL)
            code, out, err, timed_out = proc.returncode, proc.stdout, proc.stderr, False
        except subprocess.TimeoutExpired as exc:
            code, out, err, timed_out = None, exc.stdout or b"", exc.stderr or b"", True

        def clip(b: bytes) -> str:
            text = b.decode("utf-8", errors="replace")
            if len(text) > MAX_OUTPUT:
                text = text[-MAX_OUTPUT:]
            return redact(text, secrets)

        return {"argv": argv, "exit_code": code, "timed_out": timed_out, "passed": code == 0,
                "stdout": clip(out), "stderr": clip(err)}


# ---- helpers -----------------------------------------------------------------
def parse_test_command(command) -> list[str]:
    if isinstance(command, (list, tuple)):
        argv = [str(a) for a in command]
    else:
        if not isinstance(command, str) or _SHELL_META.search(command):
            raise WorkspaceError("Command rejected: shell metacharacters are not allowed")
        argv = shlex.split(command)
    if any(_SHELL_META.search(a) for a in argv):
        raise WorkspaceError("Command rejected: shell metacharacters are not allowed")
    if not argv:
        raise WorkspaceError("Empty command")
    head = argv[0].lower()
    if head in ("python3", "py"):
        head = "python"
    argv = [head] + argv[1:]
    for prefix in ALLOWED_TEST_PREFIXES:
        if tuple(argv[: len(prefix)]) == prefix:
            if prefix == ("npm", "test") and len(argv) > 2 and argv[2] != "--":
                raise WorkspaceError("npm test only accepts extra args after --")
            return argv
    raise WorkspaceError(
        "Command not allowed. Allowed: pytest, python -m pytest, python -m unittest, npm test"
    )


def extract_diff(text: str) -> str:
    fence = re.search(r"```(?:diff|patch)?\s*\n(.*?)```", text, re.S)
    if fence:
        text = fence.group(1)
    start = text.find("--- ")
    return text[start:].rstrip() + "\n" if start >= 0 else ""


def _strip_prefix(name: str) -> str | None:
    name = name.split("\t")[0].strip()
    if name == "/dev/null":
        return None
    if name.startswith(("a/", "b/")):
        name = name[2:]
    return name


_HUNK = re.compile(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def _is_header(lines, i) -> bool:
    return lines[i].startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ ")


def parse_unified_diff(diff: str) -> list[dict]:
    lines = diff.splitlines()
    files, i = [], 0
    while i < len(lines):
        if not _is_header(lines, i):
            i += 1
            continue
        entry = {"old": _strip_prefix(lines[i][4:]), "new": _strip_prefix(lines[i + 1][4:]), "hunks": []}
        i += 2
        while i < len(lines) and not _is_header(lines, i):
            m = _HUNK.match(lines[i])
            if not m:
                i += 1
                continue
            body = []
            i += 1
            while i < len(lines) and not lines[i].startswith("@@") and not _is_header(lines, i):
                if not lines[i].startswith("\\"):
                    body.append(lines[i])
                i += 1
            entry["hunks"].append({"old_start": int(m.group(1)), "lines": body})
        files.append(entry)
    return files


def _apply_hunks(text: str, hunks: list[dict], name: str) -> str:
    src = text.splitlines()
    trailing_nl = text.endswith("\n") or not text
    out, pos = [], 0
    for hunk in hunks:
        old = [l[1:] for l in hunk["lines"] if l[:1] in (" ", "-") or l == ""]
        new = [l[1:] for l in hunk["lines"] if l[:1] in (" ", "+") or l == ""]
        start = max(0, hunk["old_start"] - 1)
        found = None
        for delta in range(0, len(src) + 1):
            for cand in (start + delta, start - delta):
                if pos <= cand <= len(src) and src[cand:cand + len(old)] == old:
                    found = cand
                    break
            if found is not None:
                break
        if found is None:
            raise PatchError(f"Hunk at line {hunk['old_start']} does not match {name}")
        out.extend(src[pos:found])
        out.extend(new)
        pos = found + len(old)
    out.extend(src[pos:])
    result = "\n".join(out)
    return result + "\n" if (trailing_nl and out) else result


# ---- tool registry -----------------------------------------------------------
_WORKSPACE: dict[str, CodeAssist] = {}


def register_workspace(root, **kwargs) -> CodeAssist:
    _WORKSPACE["current"] = CodeAssist(root, **kwargs)
    return _WORKSPACE["current"]


def _ws() -> CodeAssist:
    if "current" not in _WORKSPACE:
        try:  # after a restart, fall back to the persisted code workspace
            from tmi import code_workspace
            _WORKSPACE["current"] = code_workspace.current().assist
            return _WORKSPACE["current"]
        except Exception:  # noqa: BLE001
            pass
        raise WorkspaceError("No workspace registered. Call register_workspace first.")
    return _WORKSPACE["current"]


def _str(desc):
    return {"type": "string", "description": desc}


TOOLS = [
    {"name": "code_list_files", "description": "List files in the registered workspace matching a glob.",
     "parameters": {"type": "object", "properties": {"glob": _str("Glob, e.g. **/*.py")}},
     "handler": lambda glob="**/*": _ws().list_files(glob)},
    {"name": "code_read_file", "description": "Read a workspace file, optionally a 1-based line range.",
     "parameters": {"type": "object", "properties": {"path": _str("Relative path"),
                    "start": {"type": "integer"}, "end": {"type": "integer"}}, "required": ["path"]},
     "handler": lambda path, start=None, end=None: _ws().read_file(path, start, end)},
    {"name": "code_search", "description": "Regex search across workspace text files.",
     "parameters": {"type": "object", "properties": {"regex": _str("Python regex"), "glob": _str("Glob filter")},
                    "required": ["regex"]},
     "handler": lambda regex, glob="**/*": _ws().search(regex, glob)},
    {"name": "code_propose_fix",
     "description": "Ask the LLM (paid, gated) for a unified diff fixing an issue. Does not apply it.",
     "parameters": {"type": "object", "properties": {"issue_text": _str("Issue description"),
                    "approval_id": _str("Granted spend approval id"),
                    "files": {"type": "array", "items": {"type": "string"}}},
                    "required": ["issue_text", "approval_id"]},
     "handler": lambda issue_text, approval_id="", files=None: _ws().propose_fix(issue_text, approval_id, files)},
    {"name": "code_apply_patch",
     "description": "Apply a unified diff inside the workspace. Requires approved=true; backs up for undo.",
     "parameters": {"type": "object", "properties": {"diff": _str("Unified diff"), "approved": {"type": "boolean"}},
                    "required": ["diff", "approved"]},
     "handler": lambda diff, approved=False: _ws().apply_patch(diff, approved)},
    {"name": "code_undo", "description": "Undo the most recent applied patch.",
     "parameters": {"type": "object", "properties": {}},
     "handler": lambda: _ws().undo()},
    {"name": "code_run_tests",
     "description": "Run an allowlisted test command (pytest, python -m pytest/unittest, npm test) with timeout.",
     "parameters": {"type": "object", "properties": {"command": _str("Test command"), "timeout": {"type": "number"}}},
     "handler": lambda command="pytest -q", timeout=300: _ws().run_tests(command, timeout)},
]

"""Owner-approved local terminal commands (PowerShell / cmd / bash).

Flow: propose -> (approve | deny) -> run. Nothing runs without an explicit
approval, except optional auto-approval of "low" risk commands when
TMI_TERMINAL_AUTO_LOW=1 (env or settings attribute terminal_auto_low).
"blocked" commands never run, approved or not. Output is clipped and redacted.
Records live in memory and are appended to <data_dir>/terminal/commands.jsonl.
Open proposals (pending / approved-not-run) are also kept in <data_dir>/terminal/open.json
so they survive a restart; approved-but-not-run records come back as pending
(a fresh approval is required). Commands containing secrets are never persisted.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from tmi.redact import redact

DEFAULT_TIMEOUT = 120
MAX_TIMEOUT = 1800
MAX_OUTPUT = 64 * 1024
SHELLS = ("powershell", "cmd", "bash")

_KEYLIKE = (
    re.compile(r"(?i)\b([A-Z0-9_]*(?:API_KEY|SECRET|TOKEN|PASSWORD|PASSWD))\s*[=:]\s*\S+"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abp]-[A-Za-z0-9\-]{10,}"),
)

_BLOCKED = [
    r"\bformat(\.com)?\s+[a-z]:", r"\bformat-volume\b", r"\bclear-disk\b", r"\bdiskpart\b", r"\bbcdedit\b",
    r"\bvssadmin\b.*\bdelete\b", r"\bwmic\b.*shadowcopy.*delete", r"\bcipher\b.*\s/w",
    r"\brm\s+(-[a-z]*\s+)*-[a-z]*r[a-z]*f?[a-z]*\s+(--no-preserve-root\s+)?/(\s|\*|$)",
    r"\brm\s+(-[a-z]*\s+)*-[a-z]*f[a-z]*r[a-z]*\s+/(\s|\*|$)",
    r"\b(remove-item|rm|del|rd|rmdir|erase)\b.*\s[\"']?[a-z]:\\?[\"']?(\s|\*|$)",
    r"\bset-mppreference\b.*-disable", r"\bdisableantispyware\b", r"\bdisablerealtimemonitoring\b",
    r"\bnetsh\b.*firewall.*\b(off|disable)", r"\bset-netfirewallprofile\b.*-enabled\s+(false|0)",
    r"\bsc(\.exe)?\s+(stop|delete|config)\s+(windefend|mpssvc|wscsvc)",
    r"\bmkfs(\.\w+)?\b", r"\bdd\b.*\bof=/dev/", r":\(\)\s*\{\s*:\|:&\s*\};:",
]
_HIGH = [
    r"(^|[;&|]\s*)format\b", r"\bremove-item\b", r"\b(rm|del|erase|rd|rmdir|ri)\b",r"\breg(\.exe)?\s+(add|delete|import)",
    r"\bset-itemproperty\b.*hk(lm|cu)", r"\bset-executionpolicy\b", r"\bshutdown\b", r"\brestart-computer\b",
    r"\bstop-computer\b", r"\bstop-process\b", r"\btaskkill\b", r"\bkill\b", r"\bnet\s+(user|localgroup)\b",
    r"\bgit\s+push\b", r"\bgit\s+reset\s+--hard\b", r"\bgit\s+clean\b", r"\b(pip|pip3|npm|pnpm|yarn|choco|winget|apt|apt-get|brew)\s+(install|uninstall|add|remove)\b",
    r"\bpython\s+-m\s+pip\s+(install|uninstall)\b",
    r"(invoke-webrequest|\biwr\b|\bcurl\b|\bwget\b|invoke-restmethod|\birm\b).*\|\s*(iex|invoke-expression|sh|bash)\b",
    r"\biex\b", r"\binvoke-expression\b", r"(^|[^>2&])>(?!>)\s*[^\s&]", r"\bset-content\b", r"\bout-file\b",
    r"\bmove-item\b", r"\b(mv|move)\b", r"\bchmod\b", r"\bchown\b", r"\bsudo\b", r"\bsetx\b",
    # SECURITY_AUDIT S10: process/service/remote-execution and scheduled-task creation
    r"\bstart-process\b", r"\binvoke-command\b", r"\bnew-service\b", r"\bsc(\.exe)?\s+(create|config|delete)\b",
    r"\bschtasks\b", r"\bregister-scheduledtask\b", r"\bnew-pssession\b", r"\benter-pssession\b",
]
_LOW = re.compile(
    r"^\s*(get-childitem|gci|dir|ls|cat|type|get-content|gc|pwd|get-location|whoami|hostname|where(\.exe)?|"
    r"which|get-command|echo|write-output|get-date|date|get-process|ps|"
    r"git\s+(status|log|diff|branch|show|remote\s+-v)|python3?\s+(--version|-V)|py\s+--version|"
    r"node\s+--version|npm\s+--version|pip\s+(--version|list|show|freeze)|ver|systeminfo|get-host|"
    r"test-path|get-item|head|tail|wc|tree)\b",
    re.IGNORECASE,
)
_CHAIN = re.compile(r"[;&|`<>\r\n]|\$\(")
# Auto-approval must use whole, fixed commands. Prefix classification is useful
# for displaying risk, but it cannot prove a shell command has no second action.
_AUTO_LOW = frozenset({
    "pwd", "get-location", "whoami", "hostname", "get-date", "date", "ver",
    "git status", "git --version", "python --version", "python -v",
    "node --version", "npm --version", "pip --version",
})


def classify(command: str) -> str:
    """Return 'blocked' | 'high' | 'medium' | 'low'. Deterministic, regex only."""
    text = (command or "").strip()
    if "\x00" in text:
        return "blocked"
    low = text.lower()
    if any(re.search(p, low) for p in _BLOCKED):
        return "blocked"
    if any(re.search(p, low) for p in _HIGH):
        return "high"
    if _LOW.match(text) and not _CHAIN.search(text) and ">" not in text:
        return "low"
    return "medium"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _get(ctx, key):
    if ctx is None:
        return None
    return ctx.get(key) if isinstance(ctx, dict) else getattr(ctx, key, None)


def _clip(text: str) -> tuple[str, bool]:
    if len(text) <= MAX_OUTPUT:
        return text, False
    return text[:MAX_OUTPUT] + "\n...[clipped]", True


def redact_output(text: str, settings=None) -> str:
    secrets = []
    if settings is not None and hasattr(settings, "secret_values"):
        try:
            secrets = list(settings.secret_values())
        except Exception:
            secrets = []
    out = redact(text or "", secrets)
    out = _KEYLIKE[0].sub(lambda m: f"{m.group(1)}=****", out)
    for pattern in _KEYLIKE[1:]:
        out = pattern.sub("****", out)
    return out


def build_argv(shell: str, command: str) -> list[str] | str:
    if shell == "powershell":
        exe = "powershell" if os.name == "nt" else "pwsh"
        return [exe, "-NoProfile", "-NonInteractive", "-Command", command]
    if shell == "cmd":
        if os.name == "nt":  # cmd parses its own line; a list would mangle inner quotes
            return f'cmd.exe /d /s /c "{command}"'
        return ["cmd", "/c", command]
    if shell == "bash":
        return ["bash", "-lc", command]
    raise ValueError(f"Unsupported shell '{shell}'. Use one of {', '.join(SHELLS)}.")


def _kill_tree(proc) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, timeout=10)
        else:
            import signal
            os.killpg(proc.pid, signal.SIGKILL)
    except Exception:
        pass
    try:
        proc.kill()
    except Exception:
        pass


class TerminalManager:
    def __init__(self, data_dir: Path, settings=None):
        self.data_dir = Path(data_dir)
        self.settings = settings
        self.log_path = self.data_dir / "terminal" / "commands.jsonl"
        self.state_path = self.data_dir / "terminal" / "open.json"
        self.records: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._load_open()

    def _load_open(self) -> None:
        from tmi.tools.code_assist import read_json

        for rec in read_json(self.state_path, []) or []:
            if not isinstance(rec, dict) or not rec.get("id") or rec.get("status") not in ("pending", "approved"):
                continue
            if rec.get("risk") == "blocked" or classify(rec.get("command", "")) == "blocked":
                continue
            if rec["status"] == "approved":  # never run on a pre-restart approval
                rec["status"] = "pending"
                rec.pop("approved_at", None)
                rec.pop("auto_approved", None)
                rec["reapproval_required"] = True
            self.records[rec["id"]] = rec
        if self.records:
            self._save_open()

    def _save_open(self) -> None:
        from tmi.tools.code_assist import atomic_write_json

        keep = []
        for rec in self.records.values():
            if rec.get("status") not in ("pending", "approved"):
                continue
            if redact_output(json.dumps(rec, ensure_ascii=False), self.settings) != json.dumps(rec, ensure_ascii=False):
                continue  # contains a secret: keep in memory only
            keep.append(rec)
        try:
            atomic_write_json(self.state_path, keep)
        except OSError:
            pass

    # ---- persistence -------------------------------------------------------
    def _log(self, record: dict, event: str) -> None:
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as fh:
                line = json.dumps({"event": event, "at": _now(), **record}, ensure_ascii=False)
                fh.write(redact_output(line, self.settings) + "\n")
        except OSError:
            pass

    def _auto_low(self) -> bool:
        flag = getattr(self.settings, "terminal_auto_low", None)
        if flag is None:
            flag = os.environ.get("TMI_TERMINAL_AUTO_LOW", "")
        return str(flag).strip().lower() in ("1", "true", "yes", "on")

    def _require(self, cmd_id: str) -> dict:
        record = self.records.get(cmd_id)
        if record is None:
            raise KeyError(f"Unknown command id '{cmd_id}'.")
        return record

    # ---- API ---------------------------------------------------------------
    def propose(self, command: str, shell: str = "powershell", cwd: str | None = None, reason: str = "") -> dict:
        command = (command or "").strip()
        if not command:
            raise ValueError("command is empty")
        shell = (shell or "powershell").lower()
        if shell not in SHELLS:
            raise ValueError(f"Unsupported shell '{shell}'. Use one of {', '.join(SHELLS)}.")
        if cwd:
            path = Path(cwd).expanduser()
            if not path.is_dir():
                raise ValueError(f"cwd does not exist or is not a directory: {cwd}")
            cwd = str(path.resolve())
        risk = classify(command)
        record = {
            "id": uuid.uuid4().hex[:12], "command": command, "shell": shell, "cwd": cwd,
            "reason": reason or "", "risk": risk, "status": "pending", "created_at": _now(),
        }
        if risk == "blocked":
            record["status"] = "blocked"
        elif risk == "low" and self._auto_low() and command.lower() in _AUTO_LOW:
            record["status"] = "approved"
            record["auto_approved"] = True
        with self._lock:
            self.records[record["id"]] = record
            self._save_open()
        self._log(record, "propose")
        return dict(record)

    def approve(self, cmd_id: str) -> dict:
        with self._lock:
            record = self._require(cmd_id)
            if record["status"] == "blocked":
                raise PermissionError("Command is blocked as destructive and cannot be approved.")
            if record["status"] != "pending":
                raise ValueError(f"Command is '{record['status']}', not pending.")
            record["status"] = "approved"
            record["approved_at"] = _now()
            record.pop("reapproval_required", None)
            self._save_open()
        self._log(record, "approve")
        return dict(record)

    def deny(self, cmd_id: str) -> dict:
        with self._lock:
            record = self._require(cmd_id)
            if record["status"] in ("pending", "approved"):
                record["status"] = "denied"
                record["denied_at"] = _now()
                self._save_open()
                self._log(record, "deny")
        return dict(record)

    def run(self, cmd_id: str, timeout: float | None = None) -> dict:
        with self._lock:
            record = self._require(cmd_id)
            if record["risk"] == "blocked" or record["status"] == "blocked":
                raise PermissionError("Blocked command; it will never run.")
            if record["status"] != "approved":
                raise PermissionError(f"Command is '{record['status']}'; it must be approved before it runs.")
            if record["cwd"] and not Path(record["cwd"]).is_dir():
                raise ValueError(f"cwd no longer exists: {record['cwd']}")
            record["status"] = "running"
            self._save_open()  # a running command is never re-offered after restart
        try:
            timeout = float(timeout) if timeout else DEFAULT_TIMEOUT
        except (TypeError, ValueError):
            timeout = DEFAULT_TIMEOUT
        timeout = max(1.0, min(timeout, MAX_TIMEOUT))
        argv = build_argv(record["shell"], record["command"])
        started = time.monotonic()
        timed_out = False
        try:
            popen_kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
            proc = subprocess.Popen(
                argv, cwd=record["cwd"] or None, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                stdin=subprocess.DEVNULL, shell=False, **popen_kw,
            )
            try:
                stdout_b, stderr_b = proc.communicate(timeout=timeout)
                code = proc.returncode
            except subprocess.TimeoutExpired:
                timed_out = True
                _kill_tree(proc)
                try:
                    stdout_b, stderr_b = proc.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    stdout_b, stderr_b = b"", b""
                code = None
        except FileNotFoundError as exc:
            stdout_b, stderr_b, code = b"", f"Shell not found: {exc}".encode(), None
        duration = round(time.monotonic() - started, 3)
        stdout, c1 = _clip(redact_output(stdout_b.decode("utf-8", errors="replace"), self.settings))
        stderr, c2 = _clip(redact_output(stderr_b.decode("utf-8", errors="replace"), self.settings))
        record.update({
            "status": "timeout" if timed_out else "done", "exit_code": code, "stdout": stdout, "stderr": stderr,
            "clipped": c1 or c2, "duration_s": duration, "timed_out": timed_out, "finished_at": _now(),
        })
        self._log(record, "run")
        return dict(record)

    def list_pending(self) -> list[dict]:
        return [self._public(r) for r in self.records.values() if r["status"] in ("pending", "approved")]

    def _public(self, record: dict) -> dict:
        out = dict(record)
        out["command"] = redact_output(out["command"], self.settings)
        return out

    def history(self, limit: int = 50) -> list[dict]:
        limit = max(1, min(int(limit or 50), 500))
        items = []
        if self.log_path.is_file():
            for line in self.log_path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    items.append(json.loads(line))
                except ValueError:
                    continue
        return items[-limit:]


_MANAGERS: dict[str, TerminalManager] = {}


def get_manager(ctx=None) -> TerminalManager:
    existing = _get(ctx, "terminal")
    if isinstance(existing, TerminalManager):
        return existing
    settings = _get(ctx, "settings")
    base = _get(ctx, "data_dir") or getattr(settings, "data_dir", None)
    if not base:
        from tmi.paths import data_dir
        base = data_dir()
    key = str(Path(base).resolve())
    mgr = _MANAGERS.get(key)
    if mgr is None:
        mgr = _MANAGERS[key] = TerminalManager(Path(base), settings)
    elif settings is not None:
        mgr.settings = settings
    return mgr


def _wrap(fn):
    def handler(ctx, args: dict) -> dict:
        try:
            return {"ok": True, **fn(get_manager(ctx), args or {})}
        except (KeyError, ValueError, PermissionError) as exc:
            return {"ok": False, "error": str(exc).strip("'\"")}
    return handler


_ID = {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]}

TOOLS = [
    {
        "name": "terminal_propose",
        "description": "Propose a shell command to run on the owner's machine. Never runs it; the owner must approve. Returns id and risk (low/medium/high/blocked).",
        "parameters": {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "shell": {"type": "string", "enum": list(SHELLS), "default": "powershell"},
                "cwd": {"type": "string", "description": "Existing working directory (optional)."},
                "reason": {"type": "string", "description": "Why this command is needed."},
            },
            "required": ["command", "reason"],
        },
        "handler": _wrap(lambda m, a: {"command": m.propose(a.get("command", ""), a.get("shell") or "powershell", a.get("cwd"), a.get("reason", ""))}),
    },
    {
        "name": "terminal_approve",
        "description": "Owner approval of a pending command (UI/owner action only).",
        "parameters": _ID,
        "handler": _wrap(lambda m, a: {"command": m.approve(a.get("id", ""))}),
    },
    {
        "name": "terminal_deny",
        "description": "Deny a pending command.",
        "parameters": _ID,
        "handler": _wrap(lambda m, a: {"command": m.deny(a.get("id", ""))}),
    },
    {
        "name": "terminal_run",
        "description": "Run an approved command. Refuses unapproved or blocked commands. Returns redacted stdout/stderr, exit code, duration.",
        "parameters": {
            "type": "object",
            "properties": {"id": {"type": "string"}, "timeout": {"type": "integer", "minimum": 1, "maximum": MAX_TIMEOUT, "default": DEFAULT_TIMEOUT}},
            "required": ["id"],
        },
        "handler": _wrap(lambda m, a: {"result": m.run(a.get("id", ""), a.get("timeout"))}),
    },
    {
        "name": "terminal_list",
        "description": "List pending/approved commands waiting to run.",
        "parameters": {"type": "object", "properties": {}},
        "handler": _wrap(lambda m, a: {"pending": m.list_pending()}),
    },
    {
        "name": "terminal_history",
        "description": "Recent terminal events from the JSON log.",
        "parameters": {"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 500, "default": 50}}},
        "handler": _wrap(lambda m, a: {"history": m.history(a.get("limit", 50))}),
    },
]

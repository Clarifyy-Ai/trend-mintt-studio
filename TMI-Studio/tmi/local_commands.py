"""Audited, read-only local diagnostics with exact argv and verified results.

This is deliberately not a general shell. A future modifying command adapter
must have its own permission, approval, scope, and result contract.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from tmi.pipeline import episode_paths
from tmi.redact import redact
from tmi.util import now


_PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
_MAX_OUTPUT = 64 * 1024
_COMMANDS = {
    "python_version": ("python", ("--version",), re.compile(r"\bPython\s+\d+\.\d+")),
    "ffmpeg_version": ("ffmpeg", ("-version",), re.compile(r"\bffmpeg version\s+\S+")),
    "ffprobe_version": ("ffprobe", ("-version",), re.compile(r"\bffprobe version\s+\S+")),
    "git_version": ("git", ("--version",), re.compile(r"\bgit version\s+\d+")),
}


def _working_directory(ctx, project_id: str | None) -> Path:
    if project_id is None:
        return ctx.settings.project_root.resolve()
    if not isinstance(project_id, str) or not _PROJECT.fullmatch(project_id):
        raise ValueError("Invalid project ID")
    episodes = (ctx.settings.data_dir / "episodes").resolve()
    folder = episode_paths(ctx.settings.data_dir, project_id)["episode"].parent.resolve()
    if not folder.is_relative_to(episodes) or not (folder / "episode.json").is_file():
        raise ValueError("Select an existing episode project")
    return folder


def _executable(ctx, name: str) -> Path | None:
    if name == "python" and not getattr(sys, "frozen", False):
        path = Path(sys.executable).resolve()
        return path if path.is_file() else None
    if name in {"ffmpeg", "ffprobe"}:
        bundled = ctx.settings.project_root / "tools" / f"{name}.exe"
        if bundled.is_file():
            return bundled.resolve()
    selected = shutil.which(name)
    return Path(selected).resolve() if selected else None


def available_diagnostics(ctx, project_id: str | None = None) -> list[dict]:
    """Describe exact read-only commands available in the selected local scope."""
    _working_directory(ctx, project_id)
    return [{"command_id": command_id, "classification": "READ_ONLY",
             "available": _executable(ctx, name) is not None,
             "purpose": f"Check installed {name} version"}
            for command_id, (name, _, _) in _COMMANDS.items()]


def _read_stream(stream, target: bytearray, truncated: list[bool]) -> None:
    try:
        while chunk := stream.read(4096):
            room = max(0, _MAX_OUTPUT - len(target))
            target.extend(chunk[:room])
            if len(chunk) > room:
                truncated[0] = True
    finally:
        stream.close()


def _isolated_environment() -> dict[str, str]:
    # Provider credentials and other process environment values are not handed
    # to a diagnostic child. The Windows runtime needs only these variables.
    allowed = ("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "COMSPEC")
    return {key: value for key in allowed if (value := os.environ.get(key)) is not None}


def run_diagnostic(ctx, command_id: str, project_id: str | None = None,
                   timeout_s: int = 15) -> dict:
    """Execute one known read-only command and persist its observed result."""
    if command_id not in _COMMANDS:
        raise ValueError("Unknown diagnostic; arbitrary commands are unavailable")
    if type(timeout_s) is not int or not 1 <= timeout_s <= 60:
        raise ValueError("Timeout must be an integer between 1 and 60 seconds")
    cwd = _working_directory(ctx, project_id)
    name, fixed_args, expected = _COMMANDS[command_id]
    executable = _executable(ctx, name)
    argv = [str(executable), *fixed_args] if executable else [name, *fixed_args]
    started = now()
    started_clock = time.monotonic()
    stdout = bytearray()
    stderr = bytearray()
    truncated = [False]
    exit_code: int | None = None
    error_code = ""
    status = "UNAVAILABLE" if executable is None else "UNKNOWN"
    if executable is None:
        error_code = "TOOL_NOT_INSTALLED"
    else:
        options = {"cwd": str(cwd), "env": _isolated_environment(), "stdin": subprocess.DEVNULL,
                   "stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "shell": False}
        if os.name == "nt":
            options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            process = subprocess.Popen(argv, **options)
            readers = [threading.Thread(target=_read_stream, args=(process.stdout, stdout, truncated),
                                        daemon=True),
                       threading.Thread(target=_read_stream, args=(process.stderr, stderr, truncated),
                                        daemon=True)]
            for reader in readers:
                reader.start()
            try:
                exit_code = process.wait(timeout=timeout_s)
            except subprocess.TimeoutExpired:
                process.kill()
                exit_code = process.wait(timeout=5)
                status, error_code = "TIMEOUT", "COMMAND_TIMEOUT"
            for reader in readers:
                reader.join(timeout=5)
            if status != "TIMEOUT":
                raw = (stdout + b"\n" + stderr).decode("utf-8", errors="replace")
                if exit_code != 0:
                    status, error_code = "FAILED", "NONZERO_EXIT"
                elif truncated[0] or not expected.search(raw):
                    status, error_code = "UNKNOWN", "OUTPUT_NOT_VERIFIED"
                else:
                    status = "VERIFIED_SUCCESS"
        except OSError:
            status, error_code = "UNAVAILABLE", "TOOL_LAUNCH_FAILED"
    secrets = ctx.settings.secret_values()
    record = {"id": uuid.uuid4().hex[:12], "command_id": command_id,
              "project_id": project_id or "", "argv": argv, "cwd": str(cwd),
              "status": status, "exit_code": exit_code,
              "stdout": redact(stdout.decode("utf-8", errors="replace"), secrets),
              "stderr": redact(stderr.decode("utf-8", errors="replace"), secrets),
              "output_truncated": truncated[0], "verified": status == "VERIFIED_SUCCESS",
              "error_code": error_code, "started_at": started, "finished_at": now(),
              "duration_ms": round((time.monotonic() - started_clock) * 1000)}
    return ctx.db.record_command_execution(record)


def list_command_executions(ctx, project_id: str | None = None, limit: int = 50) -> list[dict]:
    _working_directory(ctx, project_id)
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError("Limit must be 1–500")
    return ctx.db.command_executions(project_id, limit)

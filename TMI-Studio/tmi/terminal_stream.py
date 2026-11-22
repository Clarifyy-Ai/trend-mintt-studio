"""Streaming runner for approved terminal commands.

Runs an approved TerminalManager record's process itself so stdout/stderr can be
delivered line by line (SSE in the web UI). Reuses terminal.py's argv building,
redaction and process-tree kill; the final result is written back into the
manager's record and its JSONL history, same shape as TerminalManager.run().
"""
from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from pathlib import Path

from tmi.tools import terminal as term

MAX_BYTES = 64 * 1024
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*(\x07|\x1b\\)|\x1b[@-Z\\-_]")

_RUNS: dict[str, "StreamRun"] = {}
_RUNS_LOCK = threading.Lock()


def strip_ansi(text: str) -> str:
    return _ANSI.sub("", text)


class StreamRun:
    def __init__(self, mgr, cmd_id: str):
        self.mgr, self.cmd_id = mgr, cmd_id
        self.events: list[dict] = []
        self.cond = threading.Condition()
        self.proc = None
        self.done = False
        self.stopped = False
        self.size = 0
        self.clipped = False
        self.out: dict[str, list[str]] = {"stdout": [], "stderr": []}

    # ---- events ------------------------------------------------------------
    def _emit(self, event: dict) -> None:
        with self.cond:
            self.events.append(event)
            self.cond.notify_all()

    def _line(self, stream: str, raw: bytes) -> None:
        # Readers hand over whole lines only, so secrets are never split across
        # emitted chunks (the partial tail is held back until its newline/EOF).
        text = strip_ansi(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
        text = term.redact_output(text, self.mgr.settings)
        with self.cond:
            if self.clipped:
                return
            if self.size + len(text) + 1 > MAX_BYTES:
                self.clipped = True
                text, stream = "...[clipped]", "stderr"
            self.size += len(text) + 1
            self.out[stream].append(text)
        self._emit({"type": "line", "stream": stream, "text": text})

    def _reader(self, pipe, stream: str) -> None:
        try:
            for raw in iter(pipe.readline, b""):
                self._line(stream, raw)
        except (OSError, ValueError):
            pass
        finally:
            try:
                pipe.close()
            except OSError:
                pass

    def iter_events(self, start: int = 0, poll: float = 15.0):
        """Yield events from index `start`; yields None as a keep-alive tick."""
        i = start
        while True:
            with self.cond:
                while i >= len(self.events) and not self.done:
                    if not self.cond.wait(poll):
                        break
                batch = self.events[i:]
                finished = self.done
            if not batch and not finished:
                yield None
                continue
            for ev in batch:
                i += 1
                yield ev
            if finished and i >= len(self.events):
                return

    # ---- lifecycle ---------------------------------------------------------
    def run(self, timeout: float) -> None:
        rec = self.mgr.records[self.cmd_id]
        started = time.monotonic()
        code, timed_out = None, False
        try:
            argv = term.build_argv(rec["shell"], rec["command"])
            kw = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {"start_new_session": True}
            self.proc = subprocess.Popen(argv, cwd=rec["cwd"] or None, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                         stdin=subprocess.DEVNULL, shell=False, **kw)
            readers = [threading.Thread(target=self._reader, args=(self.proc.stdout, "stdout"), daemon=True),
                       threading.Thread(target=self._reader, args=(self.proc.stderr, "stderr"), daemon=True)]
            for t in readers:
                t.start()
            if self.stopped:  # Stop arrived before the process existed
                term._kill_tree(self.proc)
            try:
                code = self.proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                term._kill_tree(self.proc)
                try:
                    self.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            for t in readers:
                t.join(timeout=5)
            if self.stopped or timed_out:
                code = None
        except Exception as exc:  # noqa: BLE001 - shell missing, bad argv, ...
            msg = term.redact_output(f"Failed to start: {exc}", self.mgr.settings)
            self.out["stderr"].append(msg)
            self._emit({"type": "error", "message": msg})
        status = "stopped" if self.stopped else "timeout" if timed_out else "done"
        rec.update({
            "status": status, "exit_code": code, "stdout": "\n".join(self.out["stdout"]),
            "stderr": "\n".join(self.out["stderr"]), "clipped": self.clipped,
            "duration_s": round(time.monotonic() - started, 3), "timed_out": timed_out,
            "finished_at": term._now(),
        })
        try:
            self.mgr._log(rec, "run")
        except Exception:  # noqa: BLE001
            pass
        with self.cond:
            self.events.append({"type": "exit", "code": code, "status": status})
            self.done = True
            self.cond.notify_all()

    def stop(self) -> bool:
        if self.done:
            return False
        self.stopped = True
        if self.proc is not None:
            term._kill_tree(self.proc)
        return True


def start(mgr, cmd_id: str, timeout: float | None = None) -> StreamRun:
    """Start an approved command in the background. Raises like TerminalManager.run()."""
    try:
        timeout = float(timeout) if timeout else term.DEFAULT_TIMEOUT
    except (TypeError, ValueError):
        timeout = term.DEFAULT_TIMEOUT
    timeout = max(1.0, min(timeout, term.MAX_TIMEOUT))
    with mgr._lock:
        rec = mgr.records.get(cmd_id)
        if rec is None:
            raise KeyError(f"Unknown command id '{cmd_id}'.")
        if rec.get("risk") == "blocked" or rec.get("status") == "blocked":
            raise PermissionError("Blocked command; it will never run.")
        if rec.get("status") != "approved":
            raise PermissionError(f"Command is '{rec.get('status')}'; it must be approved before it runs.")
        if rec.get("cwd") and not Path(rec["cwd"]).is_dir():
            raise ValueError(f"cwd no longer exists: {rec['cwd']}")
        run = StreamRun(mgr, cmd_id)
        rec["status"] = "running"
        mgr._save_open()
        with _RUNS_LOCK:
            _RUNS[cmd_id] = run
    threading.Thread(target=run.run, args=(timeout,), daemon=True).start()
    return run


def get(cmd_id: str) -> StreamRun | None:
    return _RUNS.get(cmd_id)

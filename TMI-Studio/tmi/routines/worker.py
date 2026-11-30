"""One background worker thread for everything that runs on a clock.

The routines engine (schedule tick + folder polling) and the legacy ``tmi.scheduler.Scheduler``
register periodic jobs here instead of each owning a thread. The worker lives in the server
process, so routines keep running whether or not the chat window is open. ``stop()`` is a
graceful shutdown: no new job starts, the job in progress finishes, then the thread exits.
The thread also exits by itself once the last job is unregistered.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

log = logging.getLogger("tmi.routines.worker")


@dataclass
class _Job:
    name: str
    fn: Callable[[], object]
    period: float
    next_due: float = 0.0
    runs: int = 0
    errors: int = 0
    last_run: float | None = None
    last_error: str = ""
    running: bool = field(default=False)


class BackgroundWorker:
    def __init__(self, name: str = "tmi-routines-worker"):
        self.name = name
        self._jobs: dict[str, _Job] = {}
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.started_at: float | None = None
        self.last_loop: float | None = None

    # ------------------------------------------------------------ jobs ---
    def register(self, name: str, fn: Callable[[], object], period: float, *, run_now: bool = False) -> None:
        with self._lock:
            self._jobs[name] = _Job(name, fn, max(0.005, float(period)),
                                    next_due=time.monotonic() + (0 if run_now else max(0.005, float(period))))
            self._ensure_thread()
        self._wake.set()

    def unregister(self, name: str) -> None:
        with self._lock:
            self._jobs.pop(name, None)
            empty = not self._jobs
        if empty:
            self.stop()

    def has(self, name: str) -> bool:
        with self._lock:
            return name in self._jobs

    def wake(self) -> None:
        """Run every job on the next loop (e.g. after a webhook or a config change)."""
        with self._lock:
            for j in self._jobs.values():
                j.next_due = 0.0
        self._wake.set()

    # --------------------------------------------------------- lifecycle ---
    def _ensure_thread(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self.started_at = time.time()
        self._thread = threading.Thread(target=self._loop, name=self.name, daemon=True)
        self._thread.start()

    @property
    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def stop(self, timeout: float = 10.0) -> bool:
        """Graceful: let the running job finish, then exit. Returns True when the thread stopped."""
        self._stop.set()
        self._wake.set()
        t = self._thread
        if t and t is not threading.current_thread():
            t.join(timeout)
        stopped = not (t and t.is_alive())
        if stopped:
            self._thread = None
        return stopped

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.last_loop = time.time()
            now = time.monotonic()
            with self._lock:
                due = [j for j in self._jobs.values() if j.next_due <= now and not j.running]
                waits = [j.next_due - now for j in self._jobs.values() if j.next_due > now]
            for job in due:
                if self._stop.is_set():
                    break
                job.running = True
                try:
                    job.fn()
                    job.last_error = ""
                except Exception as e:  # noqa: BLE001 - one bad job never kills the worker
                    job.errors += 1
                    job.last_error = f"{type(e).__name__}: {e}"[:300]
                    log.exception("background job %s failed", job.name)
                finally:
                    job.running = False
                    job.runs += 1
                    job.last_run = time.time()
                    job.next_due = time.monotonic() + job.period
            with self._lock:
                if not self._jobs:
                    break
                waits = [j.next_due - time.monotonic() for j in self._jobs.values()]
            self._wake.wait(max(0.005, min(waits) if waits else 1.0))
            self._wake.clear()

    def status(self) -> dict:
        with self._lock:
            jobs = [{"name": j.name, "period_seconds": j.period, "runs": j.runs, "errors": j.errors,
                     "last_run": j.last_run, "last_error": j.last_error, "running": j.running}
                    for j in self._jobs.values()]
        return {"alive": self.alive, "started_at": self.started_at, "last_loop": self.last_loop, "jobs": jobs}


_default: BackgroundWorker | None = None
_default_lock = threading.Lock()


def default_worker() -> BackgroundWorker:
    global _default
    with _default_lock:
        if _default is None:
            _default = BackgroundWorker()
        return _default

"""Thread-based worker that runs handlers for leased jobs.

Handlers: ``fn(ctx: JobContext) -> result``. Raise ``PermanentError`` to fail without retry,
any other exception to retry with backoff. Long handlers should call ``ctx.check()``
periodically; it raises ``JobCancelled`` once cancellation is requested or the lease is lost.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import traceback
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from tmi.queue.store import JobStore

log = logging.getLogger(__name__)


class JobCancelled(Exception):
    pass


class PermanentError(Exception):
    """Fail the job now, skipping remaining retries."""


@dataclass
class JobContext:
    job: dict[str, Any]
    store: JobStore
    worker_id: str
    lease_seconds: float
    _lease_lost: threading.Event = field(default_factory=threading.Event)

    @property
    def id(self) -> str:
        return self.job["id"]

    @property
    def payload(self) -> dict[str, Any]:
        return self.job["payload"]

    def cancelled(self) -> bool:
        return self._lease_lost.is_set() or self.store.is_cancel_requested(self.id)

    def check(self) -> None:
        if self.cancelled():
            raise JobCancelled(self.id)


Handler = Callable[[JobContext], Any]
Hook = Callable[[str, dict[str, Any]], None]


class Worker:
    def __init__(self, store: JobStore | None = None, *, handlers: dict[str, Handler] | None = None,
                 queues: tuple[str, ...] = ("default",), lease_seconds: float = 60.0,
                 poll_interval: float = 0.5, concurrency: int = 1,
                 on_event: Hook | None = None, worker_id: str | None = None):
        self.store = store or JobStore()
        self.handlers: dict[str, Handler] = dict(handlers or {})
        self.queues = queues
        self.lease_seconds = lease_seconds
        self.poll_interval = poll_interval
        self.concurrency = max(1, concurrency)
        self.on_event = on_event
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._threads: list[threading.Thread] = []

    def register(self, kind: str, handler: Handler | None = None):
        if handler is not None:
            self.handlers[kind] = handler
            return handler

        def deco(fn: Handler) -> Handler:
            self.handlers[kind] = fn
            return fn
        return deco

    # -- lifecycle -----------------------------------------------------------------
    def start(self) -> "Worker":
        self._stop.clear()
        for i in range(self.concurrency):
            t = threading.Thread(target=self._loop, name=f"tmi-queue-worker-{i}", daemon=True)
            t.start()
            self._threads.append(t)
        return self

    def stop(self, timeout: float = 10.0) -> None:
        self._stop.set()
        self._wake.set()
        for t in self._threads:
            t.join(timeout)
        self._threads.clear()

    def notify(self) -> None:
        """Wake idle workers (call after enqueue for low latency)."""
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                ran = self.run_once()
            except Exception:  # pragma: no cover - defensive: never kill the thread
                log.exception("queue worker loop error")
                ran = False
            if not ran:
                self._wake.wait(self.poll_interval)
                self._wake.clear()

    # -- one job -------------------------------------------------------------------
    def run_once(self) -> bool:
        """Claim and run one job synchronously. Returns True if a job was processed."""
        job = self.store.claim(self.worker_id, queues=self.queues, kinds=list(self.handlers),
                               lease_seconds=self.lease_seconds)
        if job is None:
            return False
        ctx = JobContext(job, self.store, self.worker_id, self.lease_seconds)
        self._emit("job.started", job)
        hb_stop = threading.Event()
        hb = threading.Thread(target=self._heartbeat, args=(ctx, hb_stop), daemon=True)
        hb.start()
        try:
            result = self.handlers[job["kind"]](ctx)
        except JobCancelled:
            self.store.cancelled(ctx.id, self.worker_id)
            self._emit("job.cancelled", job)
        except PermanentError as exc:
            self.store.fail(ctx.id, self.worker_id, str(exc), retry=False)
            self._emit("job.failed", {**job, "error": str(exc)})
        except Exception as exc:
            status = self.store.fail(ctx.id, self.worker_id,
                                     f"{exc!r}\n{traceback.format_exc()}")
            self._emit("job.retrying" if status == "queued" else "job." + (status or "lost"),
                       {**job, "error": repr(exc)})
        else:
            if self.store.complete(ctx.id, self.worker_id, result):
                self._emit("job.succeeded", {**job, "result": result})
            else:
                self._emit("job.lost", job)
        finally:
            hb_stop.set()
            hb.join(1.0)
        return True

    def _heartbeat(self, ctx: JobContext, stop: threading.Event) -> None:
        interval = max(0.05, self.lease_seconds / 3)
        while not stop.wait(interval):
            if not self.store.heartbeat(ctx.id, self.worker_id, self.lease_seconds):
                ctx._lease_lost.set()
                return

    def _emit(self, name: str, job: dict[str, Any]) -> None:
        if self.on_event:
            try:
                self.on_event(name, job)
            except Exception:  # pragma: no cover
                log.exception("queue on_event hook failed")

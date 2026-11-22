"""Two lanes so a long render cannot block chat, and chat cannot block a render."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable

from tmi.db import Database
from tmi.redact import redact


class JobCancelled(Exception):
    """Raised by a cooperative checkpoint before the next unit of work."""


class JobRunner:
    def __init__(self, db: Database, secrets: list[str] | None = None):
        self.db = db
        self.secrets = secrets or []
        self.handlers: dict[str, Callable[[dict], dict]] = {}
        self.retryable: set[str] = set()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._threads: list[threading.Thread] = []
        self._current = threading.local()

    def register(self, kind: str, handler, *, retryable: bool = False) -> None:
        self.handlers[kind] = handler
        if retryable:
            self.retryable.add(kind)

    def start(self, lanes: tuple[str, ...] = ("interactive", "production")) -> None:
        for lane in lanes:
            thread = threading.Thread(target=self._loop, args=(lane,), name=f"tmi-{lane}", daemon=True)
            thread.start()
            self._threads.append(thread)

    def stop(self, timeout: float = 1.0) -> bool:
        self._stop.set()
        self._wake.set()
        deadline = time.monotonic() + max(0.0, timeout)
        for thread in self._threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        return not any(thread.is_alive() for thread in self._threads)

    def cancel(self, job_id: str) -> dict:
        row = self.db.cancel_job(job_id)
        if row is None:
            raise ValueError("Job does not exist")
        self._wake.set()
        return row

    def retry(self, job_id: str) -> dict:
        row = self.db.get_job(job_id)
        if row is None:
            raise ValueError("Job does not exist")
        if row["kind"] not in self.retryable:
            raise ValueError("This job kind is not safe to retry automatically")
        payload = row.get("payload") or {}
        if self._paid_payload(payload):
            raise ValueError("Paid jobs need a new operation-specific approval before retry")
        updated = self.db.retry_job(job_id)
        self._wake.set()
        return updated

    @staticmethod
    def _paid_payload(value) -> bool:
        if isinstance(value, dict):
            if value.get("mode") == "live":
                return True
            for key, item in value.items():
                if (key.endswith("approval_id") or key in ("approval_id", "live_approval")) and item:
                    return True
                if JobRunner._paid_payload(item):
                    return True
        elif isinstance(value, list):
            return any(JobRunner._paid_payload(item) for item in value)
        return False

    def report_progress(self, done: int, total: int, message: str = "") -> None:
        job_id = getattr(self._current, "job_id", None)
        if not job_id:
            raise RuntimeError("Progress can only be reported from a job handler")
        if done < total:
            self.check_cancelled()
        self.db.set_job_progress(job_id, done, total, redact(message, self.secrets))

    def check_cancelled(self) -> None:
        job_id = getattr(self._current, "job_id", None)
        if not job_id:
            raise RuntimeError("Cancellation can only be checked from a job handler")
        row = self.db.get_job(job_id)
        if row and row["cancel_requested"]:
            raise JobCancelled("Cancelled before the next work unit")

    def enqueue(self, kind: str, payload: dict, *, lane: str) -> str:
        job_id = self.db.enqueue_job(lane=lane, kind=kind, payload=payload)
        self._wake.set()
        return job_id

    def _loop(self, lane: str) -> None:
        while not self._stop.is_set():
            job = self.db.claim_job(lane)
            if not job:
                self._wake.wait(0.05)
                self._wake.clear()
                continue
            handler = self.handlers.get(job["kind"])
            self._current.job_id = job["id"]
            try:
                if handler is None:
                    raise RuntimeError(f"No handler for job kind {job['kind']}")
                self.check_cancelled()
                result = handler(job["payload"])
                self.db.finish_job(job["id"], result if result is not None else {"ok": True})
            except JobCancelled:
                self.db.mark_job_cancelled(job["id"])
            except Exception as exc:
                self.db.fail_job(job["id"], redact(str(exc), self.secrets))
            finally:
                self._current.job_id = None
            self._wake.set()

    def wait(self, job_id: str, timeout: float = 30.0) -> dict:
        deadline = time.time() + timeout
        while time.time() < deadline:
            job = self.db.get_job(job_id)
            if job and job["status"] in ("done", "error", "cancelled", "interrupted"):
                return job
            time.sleep(0.02)
        job = self.db.get_job(job_id)
        if not job:
            raise TimeoutError(job_id)
        return job

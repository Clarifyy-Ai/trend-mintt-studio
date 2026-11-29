"""Durable job store over tmi.store: enqueue, lease-based claim, heartbeat, retry, cancel.

Claims are atomic via a conditional UPDATE (compare-and-set on status/lease), so many
workers (threads or processes) can share one SQLite file safely. A job whose lease
expires (worker crashed) becomes claimable again and counts as a failed attempt.
"""

from __future__ import annotations

import time
from typing import Any, Callable, Iterable

from sqlalchemy import and_, or_, select, update

from tmi.store import Job, session_scope

QUEUED, RUNNING, SUCCEEDED, FAILED, CANCELLED = "queued", "running", "succeeded", "failed", "cancelled"
TERMINAL = frozenset({SUCCEEDED, FAILED, CANCELLED})

Clock = Callable[[], float]


def backoff_seconds(attempt: int, base: float = 2.0, cap: float = 300.0) -> float:
    """Exponential backoff for the given (1-based) failed attempt: base * 2^(n-1), capped."""
    return min(cap, base * (2 ** max(0, attempt - 1)))


class JobStore:
    def __init__(self, url: str | None = None, clock: Clock = time.time,
                 backoff: Callable[[int], float] = backoff_seconds):
        self.url = url
        self.clock = clock
        self.backoff = backoff

    # -- producer side -------------------------------------------------------------
    def enqueue(self, kind: str, payload: dict | None = None, *, queue: str = "default",
                priority: int = 0, max_attempts: int = 3, delay: float = 0.0) -> str:
        now = self.clock()
        job = Job(kind=kind, queue=queue, payload=payload or {}, status=QUEUED, priority=priority,
                  attempts=0, max_attempts=max(1, max_attempts), run_at=now + delay,
                  cancel_requested=False, created_at=now, updated_at=now)
        with session_scope(self.url) as s:
            s.add(job)
            s.flush()
            return job.id

    def get(self, job_id: str) -> dict[str, Any] | None:
        with session_scope(self.url) as s:
            job = s.get(Job, job_id)
            return job.to_dict() if job else None

    def list(self, *, status: str | None = None, queue: str | None = None,
             limit: int = 100) -> list[dict[str, Any]]:
        q = select(Job).order_by(Job.created_at.desc()).limit(limit)
        if status:
            q = q.where(Job.status == status)
        if queue:
            q = q.where(Job.queue == queue)
        with session_scope(self.url) as s:
            return [j.to_dict() for j in s.scalars(q)]

    def cancel(self, job_id: str) -> bool:
        """Queued jobs are cancelled at once; running jobs get cancel_requested and the
        worker stops them cooperatively. Returns False if the job is already terminal."""
        now = self.clock()
        with session_scope(self.url) as s:
            res = s.execute(update(Job).where(Job.id == job_id, Job.status == QUEUED)
                            .values(status=CANCELLED, cancel_requested=True, finished_at=now,
                                    updated_at=now))
            if res.rowcount:
                return True
            res = s.execute(update(Job).where(Job.id == job_id, Job.status == RUNNING)
                            .values(cancel_requested=True, updated_at=now))
            return bool(res.rowcount)

    def is_cancel_requested(self, job_id: str) -> bool:
        with session_scope(self.url) as s:
            return bool(s.scalar(select(Job.cancel_requested).where(Job.id == job_id)))

    # -- worker side ---------------------------------------------------------------
    def claim(self, worker_id: str, *, queues: Iterable[str] = ("default",),
              kinds: Iterable[str] | None = None, lease_seconds: float = 60.0) -> dict | None:
        """Lease the next due job, or None. Expired leases are reclaimed (and if that
        exhausts max_attempts the job is failed instead of re-run)."""
        queues = list(queues)
        kinds = list(kinds) if kinds is not None else None
        for _ in range(10):  # retry on lost races
            now = self.clock()
            self._reap_expired(now)
            cond = [Job.queue.in_(queues), Job.status == QUEUED, Job.run_at <= now,
                    Job.cancel_requested.is_(False)]
            if kinds is not None:
                cond.append(Job.kind.in_(kinds))
            with session_scope(self.url) as s:
                cand = s.execute(select(Job.id, Job.attempts).where(*cond)
                                 .order_by(Job.priority.desc(), Job.run_at, Job.created_at)
                                 .limit(1)).first()
                if cand is None:
                    return None
                res = s.execute(update(Job).where(Job.id == cand.id, Job.status == QUEUED)
                                .values(status=RUNNING, lease_owner=worker_id,
                                        lease_expires_at=now + lease_seconds,
                                        attempts=Job.attempts + 1, updated_at=now))
                if res.rowcount != 1:
                    continue
                s.flush()
                job = s.get(Job, cand.id)
                s.refresh(job)
                return job.to_dict()
        return None

    def heartbeat(self, job_id: str, worker_id: str, lease_seconds: float = 60.0) -> bool:
        """Extend the lease. False means the lease was lost (reclaimed) - stop working."""
        now = self.clock()
        with session_scope(self.url) as s:
            res = s.execute(update(Job).where(Job.id == job_id, Job.status == RUNNING,
                                              Job.lease_owner == worker_id)
                            .values(lease_expires_at=now + lease_seconds, updated_at=now))
            return bool(res.rowcount)

    def complete(self, job_id: str, worker_id: str, result: Any = None) -> bool:
        return self._finish(job_id, worker_id, status=SUCCEEDED, result=result)

    def cancelled(self, job_id: str, worker_id: str) -> bool:
        return self._finish(job_id, worker_id, status=CANCELLED)

    def fail(self, job_id: str, worker_id: str, error: str, *, retry: bool = True) -> str | None:
        """Record a failure. Re-queues with backoff while attempts remain (and retry is
        True); otherwise marks failed. Returns the new status, or None if lease lost."""
        now = self.clock()
        with session_scope(self.url) as s:
            job = s.get(Job, job_id)
            if job is None or job.status != RUNNING or job.lease_owner != worker_id:
                return None
            job.last_error = error[-4000:]
            job.lease_owner = None
            job.lease_expires_at = None
            job.updated_at = now
            if retry and not job.cancel_requested and job.attempts < job.max_attempts:
                job.status = QUEUED
                job.run_at = now + self.backoff(job.attempts)
            else:
                job.status = CANCELLED if job.cancel_requested else FAILED
                job.finished_at = now
            return job.status

    # -- internals -----------------------------------------------------------------
    def _finish(self, job_id: str, worker_id: str, *, status: str, result: Any = None) -> bool:
        now = self.clock()
        with session_scope(self.url) as s:
            res = s.execute(update(Job).where(Job.id == job_id, Job.status == RUNNING,
                                              Job.lease_owner == worker_id)
                            .values(status=status, result=result, lease_owner=None,
                                    lease_expires_at=None, finished_at=now, updated_at=now))
            return bool(res.rowcount)

    def _reap_expired(self, now: float) -> None:
        expired = and_(Job.status == RUNNING, Job.lease_expires_at.is_not(None),
                       Job.lease_expires_at < now)
        with session_scope(self.url) as s:
            s.execute(update(Job).where(expired, or_(Job.attempts >= Job.max_attempts,
                                                     Job.cancel_requested.is_(True)))
                      .values(status=FAILED, last_error="lease expired", lease_owner=None,
                              lease_expires_at=None, finished_at=now, updated_at=now))
            s.execute(update(Job).where(expired)
                      .values(status=QUEUED, last_error="lease expired", lease_owner=None,
                              lease_expires_at=None, run_at=now, updated_at=now))

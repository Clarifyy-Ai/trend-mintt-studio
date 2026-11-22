"""Persistent job control does not repeat paid work after a restart."""

import threading

import pytest

from tmi.db import Database
from tmi.jobs import JobRunner
from tmi.studio import Studio


def test_queued_job_cancels_without_running(tmp_path):
    db = Database(tmp_path / "studio.db")
    runner = JobRunner(db)
    called = []
    runner.register("local", lambda payload: called.append(payload))
    job_id = runner.enqueue("local", {"x": 1}, lane="production")
    assert runner.cancel(job_id)["status"] == "cancelled"
    runner.start(("production",))
    assert runner.wait(job_id)["status"] == "cancelled"
    assert called == []
    runner.stop()
    db.close()


def test_running_job_reports_progress_and_stops_at_checkpoint(tmp_path):
    db = Database(tmp_path / "studio.db")
    runner = JobRunner(db)
    reached = threading.Event()
    resume = threading.Event()

    def work(_payload):
        runner.report_progress(1, 3, "First step complete")
        reached.set()
        assert resume.wait(3)
        runner.report_progress(2, 3, "Second step")
        return {"unexpected": True}

    runner.register("local", work)
    runner.start(("production",))
    job_id = runner.enqueue("local", {}, lane="production")
    assert reached.wait(3)
    running = runner.cancel(job_id)
    assert running["status"] == "running"
    assert running["cancel_requested"] == 1
    resume.set()
    stopped = runner.wait(job_id, timeout=3)
    assert stopped["status"] == "cancelled"
    assert stopped["progress_done"] == 1
    assert stopped["progress_total"] == 3
    assert stopped["result"] is None
    runner.stop()
    db.close()


def test_retry_requires_explicit_safe_kind_and_rejects_paid_payload(tmp_path):
    db = Database(tmp_path / "studio.db")
    runner = JobRunner(db)
    attempts = []

    def flaky(payload):
        attempts.append(payload)
        if len(attempts) == 1:
            raise RuntimeError("Recoverable local failure")
        return {"ok": True}

    runner.register("local", flaky, retryable=True)
    runner.start(("production",))
    job_id = runner.enqueue("local", {"input": "safe"}, lane="production")
    assert runner.wait(job_id, timeout=3)["status"] == "error"
    assert runner.retry(job_id)["attempt"] == 2
    assert runner.wait(job_id, timeout=3)["status"] == "done"
    assert len(attempts) == 2

    runner.stop()
    paid_id = runner.enqueue("local", {"approval_id": "spent-or-unknown"}, lane="production")
    # Stop this job before it starts so its approval cannot be reused on retry.
    runner.cancel(paid_id)
    with pytest.raises(ValueError, match="Paid jobs need"):
        runner.retry(paid_id)
    db.close()


def test_restart_marks_running_job_interrupted_without_replaying_it(tmp_path):
    data = tmp_path / "data"
    db = Database(data / "studio.db")
    queued = db.enqueue_job(lane="production", kind="local", payload={"free": True})
    claimed = db.claim_job("production")
    assert claimed["id"] == queued
    db.close()

    studio = Studio.open(project=tmp_path, data_path=data, use_process_env=False)
    try:
        row = studio.db.get_job(queued)
        assert row["status"] == "interrupted"
        assert row["attempt"] == 1
        assert not any(item["status"] == "queued" for item in studio.db.jobs())
    finally:
        studio.close()

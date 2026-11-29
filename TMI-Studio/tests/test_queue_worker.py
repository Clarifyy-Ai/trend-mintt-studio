import threading
import time

import pytest

from tmi import store as db
from tmi.queue import (CANCELLED, FAILED, SUCCEEDED, JobStore, PermanentError, Worker)


@pytest.fixture
def store():
    yield JobStore(backoff=lambda n: 0.0)
    db.dispose_all()


def wait_for(pred, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def test_run_once_success_and_events(store):
    events = []
    w = Worker(store, on_event=lambda n, j: events.append(n))
    w.register("add", lambda ctx: ctx.payload["a"] + ctx.payload["b"])
    jid = store.enqueue("add", {"a": 2, "b": 3})
    assert w.run_once()
    assert store.get(jid)["result"] == 5
    assert events == ["job.started", "job.succeeded"]
    assert not w.run_once()


def test_retries_then_succeeds(store):
    calls = []
    w = Worker(store)

    @w.register("flaky")
    def flaky(ctx):
        calls.append(1)
        if len(calls) < 3:
            raise ValueError("transient")
        return "ok"

    jid = store.enqueue("flaky", max_attempts=3)
    while w.run_once():
        pass
    job = store.get(jid)
    assert job["status"] == SUCCEEDED and job["attempts"] == 3


def test_permanent_error_skips_retries(store):
    w = Worker(store, handlers={"x": lambda ctx: (_ for _ in ()).throw(PermanentError("nope"))})
    jid = store.enqueue("x", max_attempts=5)
    w.run_once()
    job = store.get(jid)
    assert job["status"] == FAILED and job["attempts"] == 1 and job["last_error"] == "nope"


def test_unregistered_kind_not_claimed(store):
    w = Worker(store, handlers={"a": lambda ctx: None})
    store.enqueue("b")
    assert not w.run_once()


def test_threaded_worker_and_cooperative_cancel(store):
    started = threading.Event()

    def long(ctx):
        started.set()
        while True:
            ctx.check()
            time.sleep(0.02)

    w = Worker(store, handlers={"long": long, "quick": lambda ctx: "q"},
               poll_interval=0.05, concurrency=2, lease_seconds=5).start()
    try:
        jid = store.enqueue("long")
        quick = store.enqueue("quick")
        w.notify()
        assert started.wait(5)
        assert wait_for(lambda: store.get(quick)["status"] == SUCCEEDED)
        assert store.cancel(jid)
        assert wait_for(lambda: store.get(jid)["status"] == CANCELLED)
    finally:
        w.stop()


def test_heartbeat_keeps_lease_alive(store):
    def slow(ctx):
        time.sleep(0.6)
        return "done"

    w = Worker(store, handlers={"slow": slow}, lease_seconds=0.3)
    jid = store.enqueue("slow")
    thief = threading.Thread(target=lambda: (time.sleep(0.4), store.claim("thief")))
    thief.start()
    w.run_once()
    thief.join()
    job = store.get(jid)
    assert job["status"] == SUCCEEDED and job["attempts"] == 1


def test_many_jobs_concurrent_workers_no_double_run(store):
    seen = []
    lock = threading.Lock()

    def rec(ctx):
        with lock:
            seen.append(ctx.id)

    ids = [store.enqueue("rec") for _ in range(20)]
    workers = [Worker(store, handlers={"rec": rec}, poll_interval=0.02).start() for _ in range(3)]
    try:
        assert wait_for(lambda: all(store.get(i)["status"] == SUCCEEDED for i in ids), 20)
    finally:
        for w in workers:
            w.stop()
    assert sorted(seen) == sorted(ids)

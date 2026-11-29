import pytest

from tmi import store as db
from tmi.queue import CANCELLED, FAILED, QUEUED, RUNNING, SUCCEEDED, JobStore, backoff_seconds


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def store(clock):
    yield JobStore(clock=clock)
    db.dispose_all()


def test_enqueue_claim_complete(store):
    jid = store.enqueue("render", {"x": 1})
    job = store.claim("w1")
    assert job["id"] == jid and job["status"] == RUNNING and job["attempts"] == 1
    assert job["payload"] == {"x": 1} and job["lease_owner"] == "w1"
    assert store.claim("w2") is None
    assert store.complete(jid, "w1", {"ok": True})
    done = store.get(jid)
    assert done["status"] == SUCCEEDED and done["result"] == {"ok": True}


def test_priority_and_delay(store, clock):
    low = store.enqueue("a", priority=0)
    high = store.enqueue("a", priority=5)
    later = store.enqueue("a", priority=9, delay=30)
    assert store.claim("w")["id"] == high
    assert store.claim("w")["id"] == low
    assert store.claim("w") is None
    clock.t += 31
    assert store.claim("w")["id"] == later


def test_kind_and_queue_filters(store):
    store.enqueue("a", queue="render")
    b = store.enqueue("b")
    assert store.claim("w", kinds=["a"]) is None
    assert store.claim("w", kinds=["b"])["id"] == b
    assert store.claim("w", queues=["render"])["kind"] == "a"


def test_retry_with_backoff_then_fail(store, clock):
    jid = store.enqueue("x", max_attempts=2)
    store.claim("w")
    assert store.fail(jid, "w", "e1") == QUEUED
    job = store.get(jid)
    assert job["run_at"] == clock.t + backoff_seconds(1)
    assert store.claim("w") is None
    clock.t += backoff_seconds(1)
    store.claim("w")
    assert store.fail(jid, "w", "e2") == FAILED
    assert store.get(jid)["last_error"] == "e2"


def test_fail_without_retry(store):
    jid = store.enqueue("x", max_attempts=5)
    store.claim("w")
    assert store.fail(jid, "w", "bad", retry=False) == FAILED


def test_backoff_caps():
    assert backoff_seconds(1) == 2 and backoff_seconds(3) == 8
    assert backoff_seconds(50) == 300


def test_expired_lease_is_reclaimed(store, clock):
    jid = store.enqueue("x", max_attempts=3)
    store.claim("dead", lease_seconds=10)
    clock.t += 11
    job = store.claim("alive")
    assert job["id"] == jid and job["lease_owner"] == "alive" and job["attempts"] == 2
    # the dead worker can no longer finish or heartbeat
    assert not store.complete(jid, "dead")
    assert not store.heartbeat(jid, "dead")
    assert store.heartbeat(jid, "alive")


def test_expired_lease_on_last_attempt_fails(store, clock):
    jid = store.enqueue("x", max_attempts=1)
    store.claim("dead", lease_seconds=10)
    clock.t += 11
    assert store.claim("alive") is None
    assert store.get(jid)["status"] == FAILED


def test_cancel_queued_and_running(store):
    q = store.enqueue("x")
    assert store.cancel(q)
    assert store.get(q)["status"] == CANCELLED
    assert store.claim("w") is None
    r = store.enqueue("x")
    store.claim("w")
    assert store.cancel(r) and store.is_cancel_requested(r)
    assert store.get(r)["status"] == RUNNING
    assert store.fail(r, "w", "stopped") == CANCELLED  # no retry after cancel
    assert not store.cancel(r)


def test_list(store):
    store.enqueue("x")
    store.enqueue("y", queue="other")
    assert len(store.list()) == 2
    assert [j["kind"] for j in store.list(queue="other")] == ["y"]
    assert len(store.list(status=QUEUED)) == 2


def test_durable_across_engine_restart(store):
    jid = store.enqueue("x", {"keep": True})
    db.dispose_all()
    assert JobStore().get(jid)["payload"] == {"keep": True}

import asyncio
import threading

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmi.events import EventBus, create_events_router


def test_sync_subscribe_patterns_and_unsubscribe():
    bus = EventBus()
    got = []
    unsub = bus.subscribe("job.*", lambda e: got.append(e.topic))
    bus.publish("job.started")
    bus.publish("chat.delta")
    unsub()
    bus.publish("job.done")
    assert got == ["job.started"]
    assert bus.subscriber_count == 0


def test_failing_subscriber_does_not_break_others():
    bus = EventBus()
    got = []
    bus.subscribe("*", lambda e: 1 / 0)
    bus.subscribe("*", lambda e: got.append(e.data))
    bus.publish("x", 1)
    assert got == [1]


def test_event_ids_increase():
    bus = EventBus()
    assert bus.publish("a").id < bus.publish("b").id


def test_async_subscription_from_other_thread():
    bus = EventBus()

    async def main():
        async with bus.subscribe_async("job.*") as sub:
            t = threading.Thread(target=lambda: (bus.publish("chat.x"), bus.publish("job.y", 7)))
            t.start()
            ev = await sub.get(timeout=5)
            t.join()
            return ev

    ev = asyncio.run(main())
    assert ev.topic == "job.y" and ev.data == 7
    assert bus.subscriber_count == 0


def test_async_subscription_drops_oldest_when_full():
    bus = EventBus()

    async def main():
        sub = bus.subscribe_async("*", maxsize=2)
        for i in range(5):
            bus.publish("t", i)
        await asyncio.sleep(0)
        out = [(await sub.get(1)).data, (await sub.get(1)).data]
        sub.close()
        return out, sub.dropped

    out, dropped = asyncio.run(main())
    assert out == [3, 4] and dropped == 3


def _app(bus, **kw):
    app = FastAPI()
    app.include_router(create_events_router(bus, **kw))
    return app


def test_ws_streams_subscribed_events():
    bus = EventBus()
    with TestClient(_app(bus)) as client, client.websocket_connect("/ws") as ws:
        assert ws.receive_json() == {"type": "hello", "topics": ["*"]}
        ws.send_json({"type": "subscribe", "topics": ["job.*"]})
        assert ws.receive_json()["topics"] == ["job.*"]
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}
        bus.publish("chat.delta", "no")
        bus.publish("job.done", {"id": "j1"})
        msg = ws.receive_json()
        assert msg["type"] == "event" and msg["topic"] == "job.done" and msg["data"] == {"id": "j1"}
        ws.send_text("not json")
        assert ws.receive_json()["type"] == "error"
    assert bus.subscriber_count == 0


def test_ws_authorize_rejects():
    import pytest
    from starlette.websockets import WebSocketDisconnect

    bus = EventBus()
    with TestClient(_app(bus, authorize=lambda ws: False)) as client:
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect("/ws") as ws:
                ws.receive_json()
        assert exc.value.code == 1008

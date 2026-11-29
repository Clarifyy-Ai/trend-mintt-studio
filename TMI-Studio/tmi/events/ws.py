"""FastAPI router exposing the event bus over a websocket at ``/ws``.

Protocol (JSON text frames):
  client -> {"type": "subscribe", "topics": ["job.*", "chat.*"]}   (default: all topics)
  client -> {"type": "ping"}                                       -> {"type": "pong"}
  server -> {"type": "event", "topic": ..., "data": ..., "id": n, "ts": t}
  server -> {"type": "hello", "topics": [...]} on connect and after each subscribe
"""

from __future__ import annotations

import asyncio
import json
from typing import Awaitable, Callable

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from tmi.events.bus import EventBus, get_bus

Authorizer = Callable[[WebSocket], Awaitable[bool] | bool]


def create_events_router(bus: EventBus | None = None, *, path: str = "/ws",
                         authorize: Authorizer | None = None,
                         default_topics: tuple[str, ...] = ("*",)) -> APIRouter:
    """Build the router. ``authorize(ws)`` may veto a connection (closed with 1008)
    before it is accepted - pass the server's auth check here when wiring in."""
    router = APIRouter()

    @router.websocket(path)
    async def events_ws(ws: WebSocket) -> None:
        the_bus = bus or get_bus()
        if authorize is not None:
            ok = authorize(ws)
            if asyncio.iscoroutine(ok):
                ok = await ok
            if not ok:
                await ws.close(code=1008)
                return
        await ws.accept()
        sub = the_bus.subscribe_async(*default_topics)
        await ws.send_json({"type": "hello", "topics": list(sub.patterns)})

        async def pump() -> None:
            async for event in sub:
                await ws.send_json({"type": "event", **event.to_dict()})

        sender = asyncio.create_task(pump())
        try:
            while True:
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                except ValueError:
                    await ws.send_json({"type": "error", "error": "invalid json"})
                    continue
                kind = msg.get("type") if isinstance(msg, dict) else None
                if kind == "subscribe":
                    topics = msg.get("topics") or ["*"]
                    if not isinstance(topics, list) or not all(isinstance(t, str) for t in topics):
                        await ws.send_json({"type": "error", "error": "topics must be strings"})
                        continue
                    sub.set_patterns(topics)
                    await ws.send_json({"type": "hello", "topics": topics})
                elif kind == "ping":
                    await ws.send_json({"type": "pong"})
                else:
                    await ws.send_json({"type": "error", "error": "unknown message type"})
        except WebSocketDisconnect:
            pass
        finally:
            sub.close()
            sender.cancel()
            try:
                await sender
            except (asyncio.CancelledError, Exception):
                pass

    return router

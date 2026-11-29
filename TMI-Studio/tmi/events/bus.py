"""In-process pub/sub. Topics are dotted strings; subscriptions use fnmatch patterns
("job.*", "*"). publish() is thread-safe and may be called from worker threads; async
subscribers receive events on their own event loop."""

from __future__ import annotations

import asyncio
import fnmatch
import itertools
import logging
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Event:
    topic: str
    data: Any = None
    id: int = 0
    ts: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _matches(patterns: tuple[str, ...], topic: str) -> bool:
    return any(fnmatch.fnmatchcase(topic, p) for p in patterns)


class Subscription:
    """Async iterator of events (bounded; oldest dropped when a slow consumer falls behind)."""

    def __init__(self, bus: "EventBus", patterns: tuple[str, ...], maxsize: int):
        self.bus = bus
        self.patterns = patterns
        self.loop = asyncio.get_running_loop()
        self.queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=maxsize)
        self.dropped = 0
        self.closed = False

    def set_patterns(self, patterns) -> None:
        self.patterns = tuple(patterns)

    def _offer(self, event: Event) -> None:  # runs on self.loop
        if self.closed or not _matches(self.patterns, event.topic):
            return
        if self.queue.full():
            self.queue.get_nowait()
            self.dropped += 1
        self.queue.put_nowait(event)

    def deliver(self, event: Event) -> None:
        try:
            self.loop.call_soon_threadsafe(self._offer, event)
        except RuntimeError:  # loop closed
            self.close()

    async def get(self, timeout: float | None = None) -> Event:
        return await asyncio.wait_for(self.queue.get(), timeout)

    def __aiter__(self):
        return self

    async def __anext__(self) -> Event:
        if self.closed:
            raise StopAsyncIteration
        return await self.queue.get()

    def close(self) -> None:
        self.closed = True
        self.bus._remove_async(self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.close()


class EventBus:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._sync: dict[int, tuple[tuple[str, ...], Callable[[Event], None]]] = {}
        self._async: set[Subscription] = set()
        self._tokens = itertools.count(1)

    def publish(self, topic: str, data: Any = None) -> Event:
        event = Event(topic=topic, data=data, id=next(self._ids))
        with self._lock:
            sync = list(self._sync.values())
            subs = list(self._async)
        for patterns, cb in sync:
            if _matches(patterns, topic):
                try:
                    cb(event)
                except Exception:
                    log.exception("event subscriber failed for %s", topic)
        for sub in subs:
            sub.deliver(event)
        return event

    def subscribe(self, pattern: str | tuple[str, ...], callback: Callable[[Event], None]
                  ) -> Callable[[], None]:
        """Synchronous callback (runs in the publisher's thread). Returns an unsubscribe fn."""
        patterns = (pattern,) if isinstance(pattern, str) else tuple(pattern)
        token = next(self._tokens)
        with self._lock:
            self._sync[token] = (patterns, callback)

        def unsubscribe() -> None:
            with self._lock:
                self._sync.pop(token, None)
        return unsubscribe

    def subscribe_async(self, *patterns: str, maxsize: int = 1000) -> Subscription:
        """Must be called inside a running event loop."""
        sub = Subscription(self, patterns or ("*",), maxsize)
        with self._lock:
            self._async.add(sub)
        return sub

    def _remove_async(self, sub: Subscription) -> None:
        with self._lock:
            self._async.discard(sub)

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._sync) + len(self._async)


_default: EventBus | None = None
_default_lock = threading.Lock()


def get_bus() -> EventBus:
    global _default
    with _default_lock:
        if _default is None:
            _default = EventBus()
        return _default

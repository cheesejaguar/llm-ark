"""Thread-safe in-process event broker feeding the SSE endpoint."""

from __future__ import annotations

import asyncio
import itertools
import json
import threading
import time


class Broker:
    def __init__(self, history: int = 200):
        self._subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = []
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._recent: list[dict] = []
        self._history = history

    def publish(self, topic: str, **data) -> None:
        event = {"id": next(self._ids), "topic": topic, "ts": time.time(), **data}
        with self._lock:
            self._recent.append(event)
            del self._recent[: -self._history]
            subscribers = list(self._subscribers)
        for loop, queue in subscribers:
            try:
                loop.call_soon_threadsafe(_put_nowait, queue, event)
            except RuntimeError:
                pass

    def subscribe(self) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=500)
        loop = asyncio.get_running_loop()
        with self._lock:
            self._subscribers.append((loop, queue))
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers = [(lp, q) for (lp, q) in self._subscribers if q is not queue]

    def since(self, last_id: int) -> list[dict]:
        with self._lock:
            return [e for e in self._recent if e["id"] > last_id]


def _put_nowait(queue: asyncio.Queue, event: dict) -> None:
    try:
        queue.put_nowait(event)
    except asyncio.QueueFull:
        pass


def sse_format(event: dict) -> str:
    return f"id: {event['id']}\nevent: {event['topic']}\ndata: {json.dumps(event, default=str)}\n\n"

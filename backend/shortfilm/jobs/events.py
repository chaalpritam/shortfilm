"""In-process pub/sub for live updates (jobs, assets), streamed to the UI over SSE."""

import asyncio
from typing import Any


class EventBus:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._subscribers: set[tuple[str | None, asyncio.Queue]] = set()

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def subscribe(self, project_id: str | None = None) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self._subscribers.add((project_id, queue))
        return queue

    def unsubscribe(self, queue: asyncio.Queue) -> None:
        self._subscribers = {s for s in self._subscribers if s[1] is not queue}

    def publish(self, event: dict[str, Any]) -> None:
        """Safe to call from the event loop or from worker threads."""
        if self._loop is None or self._loop.is_closed():
            return
        self._loop.call_soon_threadsafe(self._dispatch, event)

    def _dispatch(self, event: dict[str, Any]) -> None:
        project_id = event.get("project_id")
        for wanted, queue in list(self._subscribers):
            if wanted is None or wanted == project_id:
                try:
                    queue.put_nowait(event)
                except asyncio.QueueFull:
                    pass  # slow client; it will resync from the REST endpoints

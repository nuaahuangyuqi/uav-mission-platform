import asyncio
import math
from collections.abc import Iterator
from contextlib import contextmanager

from .clock import ClockProvider
from .models import EventType, SystemEvent

DEBOUNCE_SECONDS = 1.0
IMMEDIATE_EVENTS = {
    "EMERGENCY_STOP", "NODE_FAILED", "DRONE_OFFLINE", "MANUAL_TAKEOVER", "NODE_SUCCEEDED", "GOAL_ACHIEVED",
}


class EventBus:
    def __init__(self, clock: ClockProvider, *, debounce_seconds: float = DEBOUNCE_SECONDS) -> None:
        if not math.isfinite(debounce_seconds) or debounce_seconds < 0:
            raise ValueError("debounce_seconds 须为非负有限数")
        self._clock = clock
        self._debounce_seconds = debounce_seconds
        self._subscriptions: set[asyncio.Queue[SystemEvent]] = set()
        self._last_published: dict[tuple[str, EventType, str | None], float] = {}

    @contextmanager
    def subscribe(self) -> Iterator[asyncio.Queue[SystemEvent]]:
        queue: asyncio.Queue[SystemEvent] = asyncio.Queue()
        self._subscriptions.add(queue)
        try:
            yield queue
        finally:
            self._subscriptions.remove(queue)

    async def publish(self, event: SystemEvent) -> bool:
        now = self._clock.now()
        if event.event_type not in IMMEDIATE_EVENTS and event.severity != "CRITICAL":
            key = (event.source, event.event_type, event.dedup_key)
            previous = self._last_published.get(key)
            if previous is not None and now - previous < self._debounce_seconds:
                return False
            self._last_published[key] = now
        for queue in self._subscriptions:
            queue.put_nowait(event.model_copy(deep=True))
        return True

"""Typed in-memory SSE pub/sub bus with bounded subscriber queues.

The bus is deliberately process-local: ApplyOS runs as a single-user local
control plane, so a fan-out over ``asyncio.Queue`` is sufficient and keeps the
zero-cost constraint intact. Slow subscribers never grow memory without bound;
the oldest queued event is dropped before the newest one is inserted.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import suppress
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Protocol

from pydantic import BeforeValidator, Field, JsonValue
from sse_starlette.sse import EventSourceResponse

from apply_os.domain.models import StrictModel

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping

__all__ = [
    "HEARTBEAT_INTERVAL_SECONDS",
    "DisconnectAware",
    "EventBus",
    "ServerEvent",
    "SseEventName",
    "build_event_source_response",
    "event_stream",
]


HEARTBEAT_INTERVAL_SECONDS = 15.0
_DEFAULT_QUEUE_SIZE = 256


class SseEventName(StrEnum):
    """Exact typed SSE event names from ``docs/API_CONTRACTS.md``."""

    JOB_DISCOVERED = "job.discovered"
    AGENT_STEP = "agent.step"
    AGENT_FIELD_FILLED = "agent.field_filled"
    AGENT_HITL_REQUIRED = "agent.hitl_required"
    QUOTA_UPDATED = "quota.updated"
    JOB_COMPLETED = "job.completed"


def _coerce_event_name(value: object) -> object:
    if isinstance(value, SseEventName):
        return value
    if isinstance(value, str):
        return SseEventName(value)
    return value


SseEventNameValue = Annotated[SseEventName, BeforeValidator(_coerce_event_name)]


class ServerEvent(StrictModel):
    """One validated event ready for ``EventSourceResponse``."""

    event: SseEventNameValue
    data: dict[str, JsonValue] = Field(default_factory=dict)

    def to_sse(self) -> dict[str, str]:
        """Serialize to the dict shape consumed by ``sse-starlette``."""
        return {
            "event": self.event.value,
            "data": json.dumps(
                self.data,
                ensure_ascii=True,
                separators=(",", ":"),
                sort_keys=True,
            ),
        }


class DisconnectAware(Protocol):
    """Minimal request surface needed to observe client disconnects."""

    async def is_disconnected(self) -> bool: ...


class EventBus:
    """Fan-out broadcaster with deterministic bounded-queue semantics."""

    def __init__(
        self,
        *,
        max_queue_size: int = _DEFAULT_QUEUE_SIZE,
    ) -> None:
        if max_queue_size < 1:
            raise ValueError("max_queue_size must be at least 1")
        self._max_queue_size = max_queue_size
        self._lock = asyncio.Lock()
        self._subscribers: set[asyncio.Queue[ServerEvent | None]] = set()

    @property
    def subscriber_count(self) -> int:
        """Number of currently attached streams (safe on the event loop)."""
        return len(self._subscribers)

    @property
    def max_queue_size(self) -> int:
        return self._max_queue_size

    async def subscribe(self) -> asyncio.Queue[ServerEvent | None]:
        """Attach a bounded queue; callers must unsubscribe in ``finally``."""
        queue: asyncio.Queue[ServerEvent | None] = asyncio.Queue(maxsize=self._max_queue_size)
        async with self._lock:
            self._subscribers.add(queue)
        return queue

    async def unsubscribe(self, queue: asyncio.Queue[ServerEvent | None]) -> None:
        """Detach a queue exactly once; idempotent for disconnect races."""
        async with self._lock:
            self._subscribers.discard(queue)

    async def publish(self, event: ServerEvent) -> None:
        """Broadcast one event, dropping the oldest item from a full queue."""
        async with self._lock:
            subscribers = tuple(self._subscribers)
        for queue in subscribers:
            if queue.full():
                with suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:  # pragma: no cover - defensive race guard
                continue

    async def emit(
        self,
        event: SseEventName,
        data: Mapping[str, JsonValue] | None = None,
    ) -> ServerEvent:
        """Validate and broadcast typed data; returns the published event."""
        published = ServerEvent(event=event, data=dict(data or {}))
        await self.publish(published)
        return published

    async def aclose(self) -> None:
        """Wake every stream with a sentinel and detach all subscribers."""
        async with self._lock:
            subscribers = tuple(self._subscribers)
            self._subscribers.clear()
        for queue in subscribers:
            if queue.full():
                with suppress(asyncio.QueueEmpty):
                    queue.get_nowait()
            try:
                queue.put_nowait(None)
            except asyncio.QueueFull:  # pragma: no cover - defensive race guard
                continue


async def event_stream(
    queue: asyncio.Queue[ServerEvent | None],
    *,
    heartbeat_seconds: float = HEARTBEAT_INTERVAL_SECONDS,
) -> AsyncIterator[dict[str, str]]:
    """Yield typed events plus SSE comment heartbeats while the queue is idle."""
    if heartbeat_seconds <= 0:
        raise ValueError("heartbeat_seconds must be positive")
    while True:
        try:
            async with asyncio.timeout(heartbeat_seconds):
                event = await queue.get()
        except TimeoutError:
            yield {"comment": "heartbeat"}
            continue
        if event is None:
            return
        yield event.to_sse()


async def _subscribed_event_stream(
    request: DisconnectAware,
    bus: EventBus,
    *,
    heartbeat_seconds: float,
) -> AsyncIterator[dict[str, str]]:
    queue = await bus.subscribe()
    try:
        async for chunk in event_stream(queue, heartbeat_seconds=heartbeat_seconds):
            if await request.is_disconnected():
                return
            yield chunk
    finally:
        await bus.unsubscribe(queue)


def build_event_source_response(
    request: DisconnectAware,
    bus: EventBus,
    *,
    heartbeat_seconds: float = HEARTBEAT_INTERVAL_SECONDS,
) -> EventSourceResponse:
    """Build the streaming response with explicit heartbeat and cleanup.

    ``ping=0`` disables the library's own keep-alive task: the generator already
    emits a typed ``heartbeat`` comment every 15 seconds, so a second keep-alive
    source would only duplicate frames.
    """
    return EventSourceResponse(
        _subscribed_event_stream(
            request,
            bus,
            heartbeat_seconds=heartbeat_seconds,
        ),
        ping=0,
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )

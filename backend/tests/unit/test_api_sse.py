"""Offline tests for the typed SSE bus, stream generator, and stream route."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from pydantic import ValidationError
from sse_starlette.sse import EventSourceResponse

from apply_os.api.sse import (
    HEARTBEAT_INTERVAL_SECONDS,
    EventBus,
    ServerEvent,
    SseEventName,
    build_event_source_response,
    event_stream,
)
from tests.unit.api_factories import api_client, build_api_harness

pytestmark = pytest.mark.unit


class _PreloadedBus(EventBus):
    """Bus double that queues scripted events for the next subscriber."""

    def __init__(self, events: list[ServerEvent | None]) -> None:
        super().__init__(max_queue_size=8)
        self._preloaded = events

    async def subscribe(self) -> asyncio.Queue[ServerEvent | None]:
        queue = await super().subscribe()
        for event in self._preloaded:
            queue.put_nowait(event)
        return queue


class _DisconnectingRequest:
    async def is_disconnected(self) -> bool:
        return True


def _event(name: SseEventName, **data: Any) -> ServerEvent:
    return ServerEvent(event=name, data=data)


def test_sse_event_names_match_the_contract() -> None:
    assert {event.value for event in SseEventName} == {
        "job.discovered",
        "agent.step",
        "agent.field_filled",
        "agent.hitl_required",
        "quota.updated",
        "job.completed",
    }
    assert HEARTBEAT_INTERVAL_SECONDS == 15.0


def test_server_event_serializes_sorted_compact_json() -> None:
    event = ServerEvent(
        event="quota.updated",
        data={
            "provider": "groq",
            "used_ratio": 0.5,
            "reserve_mode_active": False,
            "resets_at": "2026-01-02T00:00:00+00:00",
        },
    )

    assert event.to_sse() == {
        "event": "quota.updated",
        "data": (
            '{"provider":"groq","reserve_mode_active":false,'
            '"resets_at":"2026-01-02T00:00:00+00:00","used_ratio":0.5}'
        ),
    }


def test_server_event_rejects_unknown_names_and_fields() -> None:
    with pytest.raises(ValidationError):
        ServerEvent(event="job.exploded")
    with pytest.raises(ValidationError):
        ServerEvent(event="job.discovered", data={}, secret="leak")


def test_event_bus_rejects_zero_sized_queues() -> None:
    with pytest.raises(ValueError):
        EventBus(max_queue_size=0)


async def test_event_bus_fans_out_and_unsubscribe_is_idempotent() -> None:
    bus = EventBus()
    first = await bus.subscribe()
    second = await bus.subscribe()
    assert bus.subscriber_count == 2

    published = await bus.emit(SseEventName.QUOTA_UPDATED, {"provider": "groq"})

    for queue in (first, second):
        received = queue.get_nowait()
        assert received is not None
        assert received.event is SseEventName.QUOTA_UPDATED
        assert json.loads(received.to_sse()["data"]) == {"provider": "groq"}
    assert published is not None and published.event is SseEventName.QUOTA_UPDATED

    await bus.unsubscribe(first)
    await bus.unsubscribe(first)
    assert bus.subscriber_count == 1
    await bus.unsubscribe(second)
    assert bus.subscriber_count == 0


async def test_event_bus_drops_oldest_event_when_queue_is_full() -> None:
    bus = EventBus(max_queue_size=2)
    queue = await bus.subscribe()

    for index in range(3):
        await bus.emit(SseEventName.AGENT_STEP, {"run_id": str(index)})

    first = queue.get_nowait()
    second = queue.get_nowait()
    assert first is not None and second is not None
    assert json.loads(first.to_sse()["data"]) == {"run_id": "1"}
    assert json.loads(second.to_sse()["data"]) == {"run_id": "2"}


async def test_event_bus_aclose_wakes_streams_and_detaches() -> None:
    bus = EventBus()
    queue = await bus.subscribe()

    await bus.aclose()

    assert queue.get_nowait() is None
    assert bus.subscriber_count == 0
    await bus.emit(SseEventName.JOB_COMPLETED, {"run_id": "run-1"})


async def test_event_stream_yields_events_until_sentinel() -> None:
    queue: asyncio.Queue[ServerEvent | None] = asyncio.Queue()
    queue.put_nowait(_event(SseEventName.JOB_DISCOVERED, job_id="job-1"))
    queue.put_nowait(None)

    stream = event_stream(queue, heartbeat_seconds=0.05)
    chunks = [chunk async for chunk in stream]

    assert len(chunks) == 1
    assert chunks[0]["event"] == "job.discovered"
    assert json.loads(chunks[0]["data"]) == {"job_id": "job-1"}


async def test_event_stream_emits_comment_heartbeat_while_idle() -> None:
    queue: asyncio.Queue[ServerEvent | None] = asyncio.Queue()
    stream = event_stream(queue, heartbeat_seconds=0.01)

    assert await anext(stream) == {"comment": "heartbeat"}

    queue.put_nowait(None)
    with pytest.raises(StopAsyncIteration):
        await anext(stream)


async def test_event_stream_rejects_non_positive_heartbeat() -> None:
    queue: asyncio.Queue[ServerEvent | None] = asyncio.Queue()
    stream = event_stream(queue, heartbeat_seconds=0)

    with pytest.raises(ValueError):
        await anext(stream)


async def test_subscribed_stream_cleans_up_when_client_disconnects() -> None:
    bus = _PreloadedBus([_event(SseEventName.AGENT_STEP, run_id="run-1")])
    response = build_event_source_response(_DisconnectingRequest(), bus)

    with pytest.raises(StopAsyncIteration):
        await anext(response.body_iterator)

    assert bus.subscriber_count == 0


async def test_stream_route_streams_typed_event_and_detaches() -> None:
    harness = await build_api_harness()
    bus = _PreloadedBus(
        [
            _event(
                SseEventName.JOB_DISCOVERED,
                job_id="job-1",
                company="Acme",
                title="Backend Engineer",
                domain_tag="swe_backend",
                ats_provider="greenhouse",
                fit_score=88.5,
                hard_filter_passed=True,
            ),
            None,
        ]
    )
    harness.container.events = bus
    async with api_client(harness) as client:
        response = await client.get("/api/v1/stream/events")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    assert event_line(response.text, "event") == "job.discovered"
    assert '"company":"Acme"' in response.text
    assert bus.subscriber_count == 0


async def test_build_event_source_response_disables_framework_pings() -> None:
    response = build_event_source_response(_DisconnectingRequest(), EventBus())

    assert isinstance(response, EventSourceResponse)
    assert response.ping_interval == 0


def event_line(payload: str, field: str) -> str | None:
    prefix = f"{field}: "
    for line in payload.splitlines():
        if line.startswith(prefix):
            return line[len(prefix) :]
    return None

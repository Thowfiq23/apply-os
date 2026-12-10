---
name: fastapi-async-backend
description: Async FastAPI REST endpoints, Pydantic v2 strict validation, sse-starlette streaming, and APScheduler background workers.
---

# Async FastAPI Backend

Use this skill when building or reviewing the ApplyOS control plane.

## Async Execution Rules

- Keep the event loop non-blocking. Offload CPU-bound work:

```python
await asyncio.to_thread(fastembed_model.embed, texts)
await asyncio.to_thread(typst.compile, template_path, output_path)
```

- Use `httpx.AsyncClient` with explicit timeouts:

```python
httpx.AsyncClient(
    timeout=httpx.Timeout(connect=10.0, read=30.0, write=30.0, pool=10.0),
)
```

- Reuse one client per application lifespan and inject `httpx.AsyncBaseTransport` so `respx` can run offline unit tests.

## Validation

- All request/response payloads use Pydantic v2 models with:

```python
model_config = ConfigDict(extra="forbid", strict=True)
```

- Map every failure to an `ApplyErrorCode` and structured JSON error response; never raise bare strings.

## SSE

- Implement an `asyncio.Queue` pub/sub event bus in `api/sse.py`.
- Serve `EventSourceResponse` from `GET /api/v1/stream/events`.
- Emit a heartbeat ping every 15 seconds.
- Broadcast job state transitions, HITL triggers, quota updates, and completion events.

## Scheduler

- Use `APScheduler` for the priority worker, expiry sweep, and provider reset wake-ups.
- The scheduler must respect the 80/20 quota reserve and per-ATS randomized cooldown jitter.
- Long-running work belongs in background tasks/workers, never inside a request handler.

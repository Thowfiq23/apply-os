"""Server-Sent Events stream route."""

from __future__ import annotations

from fastapi import APIRouter, Request
from sse_starlette.sse import EventSourceResponse  # noqa: TC002  # FastAPI resolves return annotations

from ..deps import ContainerDep  # noqa: TC001  # FastAPI resolves this at runtime
from ..sse import build_event_source_response

__all__ = ["router"]

router = APIRouter(prefix="/stream", tags=["stream"])


@router.get("/events", response_model=None)
async def stream_events(request: Request, container: ContainerDep) -> EventSourceResponse:
    """Attach to the process-local typed event fan-out."""
    return build_event_source_response(request, container.events)

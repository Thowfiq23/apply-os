"""Explicit discovery trigger route."""

from __future__ import annotations

from fastapi import APIRouter, status

from apply_os.discovery.models import DiscoveryRunSummary

from ..deps import ContainerDep  # noqa: TC001  # FastAPI resolves this at runtime
from ..schemas import DiscoveryRunRequest  # noqa: TC001  # FastAPI resolves this at runtime

__all__ = ["router"]

router = APIRouter(prefix="/discovery", tags=["discovery"])


@router.post("/run", response_model=DiscoveryRunSummary, status_code=status.HTTP_202_ACCEPTED)
async def run_discovery(
    payload: DiscoveryRunRequest,
    container: ContainerDep,
) -> DiscoveryRunSummary:
    """Trigger scrape, hard filtering, and semantic scoring outside the scheduler."""
    return await container.discovery.run(
        sources=payload.sources,
        queries=payload.queries,
    )

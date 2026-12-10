"""Knowledge vault, experience chunk, resume preview, and Q&A memory routes."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID  # noqa: TC003  # FastAPI resolves path annotations at runtime

import structlog
from fastapi import APIRouter, Query, Response, status

from apply_os.db.vault_repo import VaultNotFoundError
from apply_os.domain.models import (
    ApplyErrorCode,
    DomainTag,
    ExperienceCategory,
    ExperienceChunkModel,
    QAMemoryModel,
    ResumeTrack,
    TrackScope,
)
from apply_os.resume.compiler import TypstCompileError
from apply_os.resume.selector import select_resume_plan

from ..deps import ApiContainer, ContainerDep  # noqa: TC001  # FastAPI resolves these at runtime
from ..errors import ApiError
from ..schemas import (
    ChunkCreateRequest,
    ChunkUpdateRequest,
    DeleteResponse,
    QAMemoryUpdateRequest,
    ResumePreviewRequest,
    VaultResponse,
    VaultUpdateRequest,
)

__all__ = ["qa_router", "router"]

logger = structlog.get_logger(__name__)
router = APIRouter(prefix="/vault", tags=["vault"])
qa_router = APIRouter(prefix="/qa-memory", tags=["qa-memory"])


async def _active_chunk_count(container: ApiContainer) -> int:
    return len(await container.vault.list_chunks())


@router.get("", response_model=VaultResponse)
async def get_vault(container: ContainerDep) -> VaultResponse:
    """Return the full vault plus the active experience-chunk count."""
    vault = await container.vault.get_vault()
    if vault is None:
        raise ApiError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
            detail="knowledge vault is not configured",
        )
    return VaultResponse.from_vault(vault, active_chunk_count=await _active_chunk_count(container))


@router.put("", response_model=VaultResponse)
async def update_vault(payload: VaultUpdateRequest, container: ContainerDep) -> VaultResponse:
    """Patch validated vault identity/profile/preferences fields."""
    vault = await container.vault.get_vault()
    if vault is None:
        raise ApiError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
            detail="knowledge vault is not configured",
        )
    updates = {
        name: getattr(payload, name)
        for name in payload.model_fields_set
        if getattr(payload, name) is not None
    }
    updated = vault.model_copy(update=updates, deep=True)
    stored = await container.vault.upsert_vault(updated)
    return VaultResponse.from_vault(stored, active_chunk_count=await _active_chunk_count(container))


@router.get("/chunks", response_model=list[ExperienceChunkModel])
async def list_chunks(
    container: ContainerDep,
    category: Annotated[ExperienceCategory | None, Query()] = None,
    track_tag: Annotated[ResumeTrack | None, Query()] = None,
) -> list[ExperienceChunkModel]:
    """List active chunks, optionally narrowed by category and track tag."""
    return await container.vault.list_chunks(category=category, track_tag=track_tag)


@router.post(
    "/chunks",
    response_model=ExperienceChunkModel,
    status_code=status.HTTP_201_CREATED,
)
async def create_chunk(
    payload: ChunkCreateRequest,
    container: ContainerDep,
) -> ExperienceChunkModel:
    """Create a verified chunk; the store computes the 384-dim embedding."""
    return await container.vault.create_chunk(
        category=payload.category,
        title=payload.title,
        content=payload.content,
        organization=payload.organization,
        date_range=payload.date_range,
        tech_stack=payload.tech_stack,
        track_tags=payload.track_tags,
        metrics_json=payload.metrics_json,
    )


@router.patch("/chunks/{chunk_id}", response_model=ExperienceChunkModel)
async def update_chunk(
    chunk_id: UUID,
    payload: ChunkUpdateRequest,
    container: ContainerDep,
) -> ExperienceChunkModel:
    """Patch chunk fields and force an embedding recomputation."""
    try:
        return await container.vault.update_chunk(
            chunk_id,
            category=payload.category,
            title=payload.title,
            content=payload.content,
            organization=payload.organization,
            date_range=payload.date_range,
            tech_stack=payload.tech_stack,
            track_tags=payload.track_tags,
            metrics_json=payload.metrics_json,
        )
    except VaultNotFoundError as exc:
        raise ApiError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
            detail="experience chunk not found",
        ) from exc
    except ValueError as exc:
        raise ApiError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
            detail=str(exc),
        ) from exc


@router.delete("/chunks/{chunk_id}", response_model=DeleteResponse)
async def delete_chunk(chunk_id: UUID, container: ContainerDep) -> DeleteResponse:
    """Soft-delete a chunk by flipping ``is_active`` to false."""
    if not await container.vault.soft_delete_chunk(chunk_id):
        raise ApiError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
            detail="experience chunk not found",
        )
    return DeleteResponse(deleted=True)


@router.post("/resume/preview", response_model=None)
async def preview_resume(payload: ResumePreviewRequest, container: ContainerDep) -> Response:
    """Compile and stream one of the four track presets as a PDF."""
    vault = await container.vault.get_vault()
    if vault is None:
        raise ApiError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
            detail="knowledge vault is not configured",
        )
    chunks = await container.vault.list_chunks()
    plan = select_resume_plan(
        vault,
        chunks,
        DomainTag(payload.resume_track.value),
        payload.jd_text or "",
    )
    try:
        result = await container.resume_compiler.compile_async(vault, plan, chunks)
    except TypstCompileError as exc:
        logger.warning(
            "resume_preview_compile_failed",
            error_code=ApplyErrorCode.TYPST_COMPILE_ERROR.value,
            error_type=type(exc).__name__,
        )
        raise ApiError(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            error_code=ApplyErrorCode.TYPST_COMPILE_ERROR,
            detail="resume preview compilation failed",
        ) from exc
    return Response(
        content=result.pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": (f'inline; filename="preview_{result.resume_track.value}.pdf"'),
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@qa_router.get("", response_model=list[QAMemoryModel])
async def list_qa_memory(
    container: ContainerDep,
    track_scope: Annotated[TrackScope | None, Query()] = None,
) -> list[QAMemoryModel]:
    """List learned Q&A entries, including ``all`` scope when filtered."""
    return await container.vault.list_qa_memory(track_scope=track_scope)


@qa_router.patch("/{qa_id}", response_model=QAMemoryModel)
async def update_qa_memory(
    qa_id: UUID,
    payload: QAMemoryUpdateRequest,
    container: ContainerDep,
) -> QAMemoryModel:
    """Approve or edit one learned Q&A entry."""
    memories = await container.vault.list_qa_memory()
    memory = next((entry for entry in memories if entry.id == qa_id), None)
    if memory is None:
        raise ApiError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
            detail="Q&A memory entry not found",
        )
    updates = {
        name: getattr(payload, name)
        for name in payload.model_fields_set
        if getattr(payload, name) is not None
    }
    updated = memory.model_copy(update=updates, deep=True)
    return await container.vault.upsert_qa_memory(updated)


@qa_router.delete("/{qa_id}", response_model=DeleteResponse)
async def delete_qa_memory(qa_id: UUID, container: ContainerDep) -> DeleteResponse:
    """Hard-delete one learned Q&A entry."""
    if not await container.vault.delete_qa_memory(qa_id):
        raise ApiError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
            detail="Q&A memory entry not found",
        )
    return DeleteResponse(deleted=True)

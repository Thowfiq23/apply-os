"""Discovery trigger and Applied Jobs CRM routes."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID  # noqa: TC003  # FastAPI resolves path annotations at runtime

import structlog
from fastapi import APIRouter, Query, status

from apply_os.discovery.ats_detector import detect_ats_provider
from apply_os.discovery.deduplicator import compute_external_hash
from apply_os.domain.models import (
    ApplyErrorCode,
    AtsProvider,
    DomainTag,
    JobRecordModel,
    JobStatus,
    ResumeTrack,
)
from apply_os.scoring.matcher import classify_domain_tag
from apply_os.storage import ArtifactStoreError

from ..deps import ContainerDep, JobSortField
from ..errors import ApiError, DuplicateJobError
from ..schemas import JobDetailResponse, JobPatchRequest, ManualJobCreateRequest

__all__ = ["router"]

logger = structlog.get_logger(__name__)
router = APIRouter(tags=["jobs"])

_MANUAL_STATUSES = frozenset(
    {
        JobStatus.OA_RECEIVED,
        JobStatus.INTERVIEW,
        JobStatus.REJECTED_COMPANY,
        JobStatus.OFFER,
    }
)


def _parse_statuses(raw: str | None) -> list[JobStatus]:
    if raw is None or not raw.strip():
        return []
    parsed: list[JobStatus] = []
    for token in raw.split(","):
        candidate = token.strip()
        if not candidate:
            continue
        try:
            parsed.append(JobStatus(candidate))
        except ValueError as exc:
            raise ApiError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
                detail=f"unknown job status: {candidate}",
            ) from exc
    return parsed


@router.post(
    "/jobs/manual",
    response_model=JobRecordModel,
    status_code=status.HTTP_201_CREATED,
)
async def create_manual_job(
    payload: ManualJobCreateRequest,
    container: ContainerDep,
) -> JobRecordModel:
    """Detect the ATS provider and queue an operator-supplied job immediately."""
    now = container.clock()
    domain_text = payload.jd_text
    domain_tag = (
        payload.domain_tag
        if payload.domain_tag is not None
        else classify_domain_tag(payload.title, domain_text)
    )
    job = JobRecordModel(
        external_hash=compute_external_hash(payload.company, payload.title, None),
        source="manual",
        ats_provider=detect_ats_provider(payload.apply_url),
        company=payload.company,
        title=payload.title,
        domain_tag=domain_tag,
        apply_url=payload.apply_url,
        jd_text=domain_text,
        apply_deadline=payload.apply_deadline,
        is_starred=payload.is_starred,
        hard_filter_passed=True,
        status=JobStatus.QUEUED,
        created_at=now,
        updated_at=now,
    )
    try:
        return await container.jobs.create_job(job)
    except DuplicateJobError as exc:
        raise ApiError(
            status_code=status.HTTP_409_CONFLICT,
            error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
            detail="a manual job with this company and title already exists",
        ) from exc


@router.get("/jobs", response_model=list[JobRecordModel])
async def list_jobs(
    container: ContainerDep,
    company: Annotated[str | None, Query()] = None,
    domain: Annotated[DomainTag | None, Query()] = None,
    resume_track: Annotated[ResumeTrack | None, Query()] = None,
    ats_provider: Annotated[AtsProvider | None, Query()] = None,
    status_filter: Annotated[str | None, Query(alias="status")] = None,
    min_fit_score: Annotated[float | None, Query(ge=0, le=100)] = None,
    sort_by: Annotated[JobSortField, Query()] = JobSortField.PRIORITY_SCORE,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[JobRecordModel]:
    """Return the filtered, sorted CRM job table."""
    return await container.jobs.list_jobs(
        company=company,
        domain_tag=domain,
        resume_track=resume_track,
        ats_provider=ats_provider,
        statuses=_parse_statuses(status_filter),
        min_fit_score=min_fit_score,
        sort_by=sort_by,
        limit=limit,
        offset=offset,
    )


async def _signed_url(container: ContainerDep, path: str | None) -> str | None:
    if path is None:
        return None
    try:
        return await container.artifacts.create_signed_url(path)
    except ArtifactStoreError as exc:
        logger.warning(
            "artifact_signed_url_failed",
            error_code=ApplyErrorCode.NETWORK_TIMEOUT.value,
            error_type=type(exc).__name__,
        )
        return None


@router.get("/jobs/{job_id}", response_model=JobDetailResponse)
async def get_job_detail(job_id: UUID, container: ContainerDep) -> JobDetailResponse:
    """Return full job details, audit rows, and short-lived artifact links."""
    job = await container.jobs.get_job(job_id)
    if job is None:
        raise ApiError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
            detail="job not found",
        )
    runs = await container.applications.list_runs(job_id, limit=10)
    latest = runs[0] if runs else None
    return JobDetailResponse(
        job=job,
        application_logs=runs,
        resume_pdf_url=(
            None if latest is None else await _signed_url(container, latest.resume_storage_path)
        ),
        screenshot_url=(
            None if latest is None else await _signed_url(container, latest.screenshot_storage_path)
        ),
    )


@router.patch("/jobs/{job_id}", response_model=JobRecordModel)
async def patch_job(
    job_id: UUID,
    payload: JobPatchRequest,
    container: ContainerDep,
) -> JobRecordModel:
    """Toggle CRM fields or record a manual post-application status."""
    job = await container.jobs.get_job(job_id)
    if job is None:
        raise ApiError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
            detail="job not found",
        )

    updates: dict[str, object] = {}
    fields_set = payload.model_fields_set
    if "is_starred" in fields_set and payload.is_starred is not None:
        updates["is_starred"] = payload.is_starred
    if "apply_deadline" in fields_set:
        updates["apply_deadline"] = payload.apply_deadline
    if "domain_tag" in fields_set and payload.domain_tag is not None:
        updates["domain_tag"] = payload.domain_tag
    if "status" in fields_set and payload.status is not None:
        if payload.status not in _MANUAL_STATUSES:
            raise ApiError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
                detail=(
                    "manual status must be one of: oa_received, interview, rejected_company, offer"
                ),
            )
        updates["status"] = payload.status

    updated = job.model_copy(
        update={**updates, "updated_at": container.clock()},
        deep=True,
    )
    stored = await container.jobs.update_job(updated)
    if stored is None:
        raise ApiError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ApplyErrorCode.CRITIC_VALIDATION_FAILED,
            detail="job not found",
        )
    return stored

"""Conversion analytics derived from the application audit trail."""

from __future__ import annotations

from fastapi import APIRouter

from apply_os.domain.models import JobStatus

from ..deps import ContainerDep, JobConversionRow  # noqa: TC001  # FastAPI resolves these at runtime
from ..schemas import ConversionAnalyticsResponse, ConversionStageCounts

__all__ = ["router"]

router = APIRouter(prefix="/analytics", tags=["analytics"])

_APPLIED_STAGES = frozenset(
    {
        JobStatus.APPLIED,
        JobStatus.OA_RECEIVED,
        JobStatus.INTERVIEW,
        JobStatus.OFFER,
        JobStatus.REJECTED_COMPANY,
    }
)
_OA_STAGES = frozenset({JobStatus.OA_RECEIVED, JobStatus.INTERVIEW, JobStatus.OFFER})
_INTERVIEW_STAGES = frozenset({JobStatus.INTERVIEW, JobStatus.OFFER})
_OFFER_STAGES = frozenset({JobStatus.OFFER})


def _stage_counts(status: JobStatus) -> ConversionStageCounts | None:
    if status not in _APPLIED_STAGES:
        return None
    return ConversionStageCounts(
        applied=1,
        oa_received=1 if status in _OA_STAGES else 0,
        interview=1 if status in _INTERVIEW_STAGES else 0,
        offer=1 if status in _OFFER_STAGES else 0,
    )


def _accumulate(
    groups: dict[str, ConversionStageCounts],
    key: str,
    counts: ConversionStageCounts,
) -> None:
    bucket = groups.get(key)
    if bucket is None:
        groups[key] = counts.model_copy(deep=True)
        return
    bucket.applied += counts.applied
    bucket.oa_received += counts.oa_received
    bucket.interview += counts.interview
    bucket.offer += counts.offer


def _add_to_total(total: ConversionStageCounts, counts: ConversionStageCounts) -> None:
    total.applied += counts.applied
    total.oa_received += counts.oa_received
    total.interview += counts.interview
    total.offer += counts.offer


def _row_key(row: JobConversionRow) -> tuple[str, str, str]:
    return (
        "unknown" if row.resume_track is None else row.resume_track.value,
        row.domain_tag.value,
        row.ats_provider.value,
    )


@router.get("/conversion", response_model=ConversionAnalyticsResponse)
async def conversion_analytics(container: ContainerDep) -> ConversionAnalyticsResponse:
    """Return cumulative funnel counts grouped by track, domain, and ATS."""
    total = ConversionStageCounts()
    by_resume_track: dict[str, ConversionStageCounts] = {}
    by_domain_tag: dict[str, ConversionStageCounts] = {}
    by_ats_provider: dict[str, ConversionStageCounts] = {}

    for row in await container.jobs.conversion_rows():
        counts = _stage_counts(row.status)
        if counts is None:
            continue
        track_key, domain_key, ats_key = _row_key(row)
        _add_to_total(total, counts)
        _accumulate(by_resume_track, track_key, counts)
        _accumulate(by_domain_tag, domain_key, counts)
        _accumulate(by_ats_provider, ats_key, counts)

    return ConversionAnalyticsResponse(
        total=total,
        by_resume_track=by_resume_track,
        by_domain_tag=by_domain_tag,
        by_ats_provider=by_ats_provider,
    )

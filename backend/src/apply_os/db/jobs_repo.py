"""Transactional queue repository for ``jobs_catalog``.

The repository keeps SQL construction separate from execution: the claim
statement is a pure builder so its ``FOR UPDATE SKIP LOCKED`` semantics can be
unit-tested without a database. :class:`InMemoryJobQueueStore` mirrors the same
ordering rules for offline worker tests.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Protocol

from sqlalchemy import Select, and_, case, or_, select, update

from apply_os.db.models import JobCatalog
from apply_os.domain.models import (
    ApplyErrorCode,
    AtsProvider,
    DomainTag,
    JobRecordModel,
    JobStatus,
)
from apply_os.domain.priority import is_critical_lane

if TYPE_CHECKING:
    from collections.abc import Collection, Sequence
    from uuid import UUID

    from sqlalchemy.ext.asyncio import AsyncSession
    from sqlalchemy.sql import ColumnElement

    from apply_os.domain.models import ResumeTrack

__all__ = [
    "InMemoryJobQueueStore",
    "JobQueueStore",
    "PostgresJobQueueStore",
    "build_claim_next_job_statement",
]

_EXPIRABLE_STATUSES = (JobStatus.QUEUED.value, JobStatus.DISCOVERED.value)
_CRITICAL_HORIZON = timedelta(hours=24)


class JobQueueStore(Protocol):
    """Persistence boundary for the deadline-aware queue worker."""

    async def expire_stale_jobs(self, now: datetime) -> int:
        """Mark queued/discovered jobs whose deadline passed as expired."""
        ...

    async def claim_next_job(
        self,
        now: datetime,
        blocked_providers: Collection[AtsProvider] = (),
        *,
        include_paused_quota: bool = False,
    ) -> JobRecordModel | None:
        """Atomically claim one eligible job and mark it running."""
        ...

    async def transition_job_status(
        self,
        job_id: UUID,
        status: JobStatus,
        *,
        error_code: ApplyErrorCode | None = None,
        langgraph_thread_id: str | None = None,
        resume_track_used: ResumeTrack | None = None,
        resume_variant_hash: str | None = None,
        now: datetime,
    ) -> JobRecordModel | None:
        """Apply a status transition, returning the updated job."""
        ...

    async def get_job(self, job_id: UUID) -> JobRecordModel | None:
        """Fetch one job by primary key."""
        ...

    async def list_jobs(
        self,
        *,
        status: JobStatus | None = None,
        ats_provider: AtsProvider | None = None,
        domain_tag: DomainTag | None = None,
        min_fit_score: float | None = None,
        is_starred: bool | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[JobRecordModel]:
        """List jobs with optional CRM-style filters."""
        ...


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def build_claim_next_job_statement(
    now: datetime,
    blocked_providers: Collection[AtsProvider] = (),
    *,
    include_paused_quota: bool = False,
) -> Select[JobCatalog]:
    """Build the canonical priority pull query for Postgres.

    Critical-lane rows (starred or due within 24 hours) sort ahead of all other
    eligible rows; within a lane the highest priority and oldest job wins. The
    row lock uses ``SKIP LOCKED`` so concurrent workers never wait on each
    other and never claim the same row. ``PAUSED_QUOTA`` rows rejoin the queue
    only when the caller confirms quota is available again.
    """
    critical_horizon = now + _CRITICAL_HORIZON
    critical_lane = or_(
        JobCatalog.is_starred.is_(True),
        and_(
            JobCatalog.apply_deadline.is_not(None),
            JobCatalog.apply_deadline <= critical_horizon,
        ),
    )

    eligible_statuses = [JobStatus.QUEUED.value]
    if include_paused_quota:
        eligible_statuses.append(JobStatus.PAUSED_QUOTA.value)

    conditions: list[ColumnElement[bool]] = [
        JobCatalog.status.in_(eligible_statuses),
        JobCatalog.hard_filter_passed.is_(True),
        or_(
            JobCatalog.apply_deadline.is_(None),
            JobCatalog.apply_deadline > now,
        ),
    ]
    if blocked_providers:
        conditions.append(
            JobCatalog.ats_provider.not_in([provider.value for provider in blocked_providers])
        )

    return (
        select(JobCatalog)
        .where(*conditions)
        .order_by(
            case((critical_lane, 0), else_=1).asc(),
            JobCatalog.priority_score.desc(),
            JobCatalog.created_at.asc(),
        )
        .limit(1)
        .with_for_update(skip_locked=True)
    )


def _row_to_model(row: JobCatalog) -> JobRecordModel:
    embedding = list(row.jd_embedding) if row.jd_embedding is not None else None
    return JobRecordModel(
        id=row.id,
        external_hash=row.external_hash,
        source=row.source,
        ats_provider=AtsProvider(row.ats_provider),
        company=row.company,
        title=row.title,
        domain_tag=DomainTag(row.domain_tag),
        location=row.location,
        is_remote=row.is_remote,
        apply_url=row.apply_url,
        jd_text=row.jd_text,
        jd_embedding=embedding,
        posted_at=row.posted_at,
        apply_deadline=row.apply_deadline,
        is_starred=row.is_starred,
        hard_filter_passed=row.hard_filter_passed,
        hard_filter_reason=row.hard_filter_reason,
        fit_score=float(row.fit_score),
        estimated_tokens=row.estimated_tokens,
        priority_score=float(row.priority_score),
        status=JobStatus(row.status),
        langgraph_thread_id=row.langgraph_thread_id,
        last_error_code=(
            ApplyErrorCode(row.last_error_code) if row.last_error_code is not None else None
        ),
        last_error_detail=row.last_error_detail,
        attempt_count=row.attempt_count,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class InMemoryJobQueueStore:
    """Deterministic in-memory mirror of the Postgres queue semantics."""

    def __init__(self, jobs: Sequence[JobRecordModel] | None = None) -> None:
        self._jobs: dict[UUID, JobRecordModel] = {
            job.id: job.model_copy(deep=True) for job in jobs or []
        }

    @property
    def jobs(self) -> list[JobRecordModel]:
        return [job.model_copy(deep=True) for job in self._jobs.values()]

    async def expire_stale_jobs(self, now: datetime) -> int:
        expired = 0
        for job in self._jobs.values():
            if job.status.value not in _EXPIRABLE_STATUSES:
                continue
            if job.apply_deadline is None or _as_utc(job.apply_deadline) > _as_utc(now):
                continue
            job.status = JobStatus.EXPIRED
            job.updated_at = now
            expired += 1
        return expired

    async def claim_next_job(
        self,
        now: datetime,
        blocked_providers: Collection[AtsProvider] = (),
        *,
        include_paused_quota: bool = False,
    ) -> JobRecordModel | None:
        blocked = set(blocked_providers)
        eligible_statuses = {JobStatus.QUEUED}
        if include_paused_quota:
            eligible_statuses.add(JobStatus.PAUSED_QUOTA)
        eligible = [
            job
            for job in self._jobs.values()
            if job.status in eligible_statuses
            and job.hard_filter_passed
            and job.ats_provider not in blocked
            and (job.apply_deadline is None or _as_utc(job.apply_deadline) > _as_utc(now))
        ]
        if not eligible:
            return None

        claimed = min(eligible, key=lambda job: _claim_sort_key(job, now))
        claimed.status = JobStatus.RUNNING
        claimed.attempt_count += 1
        claimed.updated_at = now
        return claimed.model_copy(deep=True)

    async def transition_job_status(
        self,
        job_id: UUID,
        status: JobStatus,
        *,
        error_code: ApplyErrorCode | None = None,
        langgraph_thread_id: str | None = None,
        resume_track_used: ResumeTrack | None = None,
        resume_variant_hash: str | None = None,
        now: datetime,
    ) -> JobRecordModel | None:
        # jobs_catalog has no resume columns; these values are reserved for the
        # application_logs writer introduced in a later phase.
        del resume_track_used, resume_variant_hash
        job = self._jobs.get(job_id)
        if job is None:
            return None
        job.status = status
        job.last_error_code = error_code
        if langgraph_thread_id is not None:
            job.langgraph_thread_id = langgraph_thread_id
        job.updated_at = now
        return job.model_copy(deep=True)

    async def get_job(self, job_id: UUID) -> JobRecordModel | None:
        job = self._jobs.get(job_id)
        return None if job is None else job.model_copy(deep=True)

    async def list_jobs(
        self,
        *,
        status: JobStatus | None = None,
        ats_provider: AtsProvider | None = None,
        domain_tag: DomainTag | None = None,
        min_fit_score: float | None = None,
        is_starred: bool | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[JobRecordModel]:
        _validate_pagination(limit, offset)
        filtered = [
            job
            for job in self._jobs.values()
            if (status is None or job.status is status)
            and (ats_provider is None or job.ats_provider is ats_provider)
            and (domain_tag is None or job.domain_tag is domain_tag)
            and (min_fit_score is None or job.fit_score >= min_fit_score)
            and (is_starred is None or job.is_starred is is_starred)
        ]
        ordered = sorted(filtered, key=_created_then_priority_sort_key)
        return [job.model_copy(deep=True) for job in ordered[offset : offset + limit]]


def _claim_sort_key(job: JobRecordModel, now: datetime) -> tuple[int, float, datetime]:
    created_at = (
        _as_utc(job.created_at) if job.created_at is not None else datetime.min.replace(tzinfo=UTC)
    )
    return (
        0 if is_critical_lane(job, now) else 1,
        -job.priority_score,
        created_at,
    )


def _created_then_priority_sort_key(
    job: JobRecordModel,
) -> tuple[float, datetime]:
    created_at = (
        _as_utc(job.created_at) if job.created_at is not None else datetime.min.replace(tzinfo=UTC)
    )
    return (-job.priority_score, created_at)


def _validate_pagination(limit: int, offset: int) -> None:
    if limit < 0:
        raise ValueError("limit must be non-negative")
    if offset < 0:
        raise ValueError("offset must be non-negative")


class PostgresJobQueueStore:
    """Async SQLAlchemy repository over ``jobs_catalog``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def build_claim_next_job_statement(
        self,
        now: datetime,
        blocked_providers: Collection[AtsProvider] = (),
        *,
        include_paused_quota: bool = False,
    ) -> Select[JobCatalog]:
        return build_claim_next_job_statement(
            now,
            blocked_providers,
            include_paused_quota=include_paused_quota,
        )

    async def expire_stale_jobs(self, now: datetime) -> int:
        statement = (
            update(JobCatalog)
            .where(
                JobCatalog.status.in_(_EXPIRABLE_STATUSES),
                JobCatalog.apply_deadline.is_not(None),
                JobCatalog.apply_deadline <= now,
            )
            .values(status=JobStatus.EXPIRED.value, updated_at=now)
            .returning(JobCatalog.id)
        )
        result = await self._session.execute(statement)
        expired = len(result.scalars().all())
        await self._session.commit()
        return expired

    async def claim_next_job(
        self,
        now: datetime,
        blocked_providers: Collection[AtsProvider] = (),
        *,
        include_paused_quota: bool = False,
    ) -> JobRecordModel | None:
        async with self._session.begin():
            result = await self._session.execute(
                self.build_claim_next_job_statement(
                    now,
                    blocked_providers,
                    include_paused_quota=include_paused_quota,
                )
            )
            row = result.scalar_one_or_none()
            if row is None:
                return None
            row.status = JobStatus.RUNNING.value
            row.attempt_count += 1
            row.updated_at = now
            return _row_to_model(row)

    async def transition_job_status(
        self,
        job_id: UUID,
        status: JobStatus,
        *,
        error_code: ApplyErrorCode | None = None,
        langgraph_thread_id: str | None = None,
        resume_track_used: ResumeTrack | None = None,
        resume_variant_hash: str | None = None,
        now: datetime,
    ) -> JobRecordModel | None:
        # jobs_catalog has no resume columns; these values are reserved for the
        # application_logs writer introduced in a later phase.
        del resume_track_used, resume_variant_hash
        row = await self._session.get(JobCatalog, job_id)
        if row is None:
            return None
        row.status = status.value
        row.last_error_code = None if error_code is None else error_code.value
        if langgraph_thread_id is not None:
            row.langgraph_thread_id = langgraph_thread_id
        row.updated_at = now
        model = _row_to_model(row)
        await self._session.commit()
        return model

    async def get_job(self, job_id: UUID) -> JobRecordModel | None:
        row = await self._session.get(JobCatalog, job_id)
        return None if row is None else _row_to_model(row)

    async def list_jobs(
        self,
        *,
        status: JobStatus | None = None,
        ats_provider: AtsProvider | None = None,
        domain_tag: DomainTag | None = None,
        min_fit_score: float | None = None,
        is_starred: bool | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[JobRecordModel]:
        _validate_pagination(limit, offset)
        statement = select(JobCatalog)
        if status is not None:
            statement = statement.where(JobCatalog.status == status.value)
        if ats_provider is not None:
            statement = statement.where(JobCatalog.ats_provider == ats_provider.value)
        if domain_tag is not None:
            statement = statement.where(JobCatalog.domain_tag == domain_tag.value)
        if min_fit_score is not None:
            statement = statement.where(JobCatalog.fit_score >= min_fit_score)
        if is_starred is not None:
            statement = statement.where(JobCatalog.is_starred.is_(is_starred))
        statement = (
            statement.order_by(
                JobCatalog.priority_score.desc(),
                JobCatalog.created_at.asc(),
            )
            .limit(limit)
            .offset(offset)
        )
        result = await self._session.execute(statement)
        return [_row_to_model(row) for row in result.scalars().all()]

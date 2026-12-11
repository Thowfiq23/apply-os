"""Persistence boundary for the immutable ``application_logs`` audit table.

The repository stores only artifact object paths, never local filesystem paths or
raw binary payloads. Both the in-memory double and the SQLAlchemy implementation
share the same strict :class:`ApplicationRunRecord` contract.
"""

from __future__ import annotations

import re
from datetime import UTC
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Any, Protocol
from uuid import UUID, uuid4

from pydantic import BeforeValidator, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from apply_os.db.models import ApplicationLog
from apply_os.domain.models import (
    BrowserTier,
    CriticReport,
    DatetimeValue,
    QATranscriptEntry,
    ResumeTrack,
    RunMode,
    StrictModel,
    UUIDValue,
)

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "ApplicationLogStore",
    "ApplicationLogStoreError",
    "ApplicationOutcome",
    "ApplicationOutcomeValue",
    "ApplicationRunRecord",
    "InMemoryApplicationLogStore",
    "PostgresApplicationLogStore",
    "utc_day_start",
]

_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


class ApplicationOutcome(StrEnum):
    """Terminal outcomes recorded in ``application_logs.outcome``."""

    APPLIED = "applied"
    DRY_RUN_PASSED = "dry_run_passed"
    FAILED = "failed"


def _coerce_outcome(value: object) -> object:
    if isinstance(value, ApplicationOutcome):
        return value
    if isinstance(value, str):
        return ApplicationOutcome(value)
    return value


ApplicationOutcomeValue = Annotated[
    ApplicationOutcome,
    BeforeValidator(_coerce_outcome),
]


class ApplicationRunRecord(StrictModel):
    """One immutable application audit row."""

    id: UUIDValue = Field(default_factory=uuid4)
    job_id: UUIDValue
    run_mode: str
    browser_tier_used: str
    resume_track: str
    resume_variant_hash: str = ""
    selected_chunk_ids: list[UUIDValue] = Field(default_factory=list)
    resume_storage_path: str | None = None
    screenshot_storage_path: str | None = None
    qa_transcript: list[QATranscriptEntry] = Field(default_factory=list)
    critic_report: CriticReport | None = None
    total_tokens_used: int = Field(default=0, ge=0)
    duration_ms: int = Field(default=0, ge=0)
    outcome: ApplicationOutcomeValue
    trace_file_path: str | None = None
    applied_at: DatetimeValue

    @field_validator("run_mode")
    @classmethod
    def _known_run_mode(cls, value: str) -> str:
        RunMode(value)
        return value

    @field_validator("browser_tier_used")
    @classmethod
    def _known_browser_tier(cls, value: str) -> str:
        BrowserTier(value)
        return value

    @field_validator("resume_track")
    @classmethod
    def _known_resume_track(cls, value: str) -> str:
        ResumeTrack(value)
        return value

    @field_validator("resume_variant_hash")
    @classmethod
    def _valid_hash(cls, value: str) -> str:
        if value and _HASH_RE.fullmatch(value) is None:
            raise ValueError("resume_variant_hash must be empty or a lowercase sha256 hex digest")
        return value


class ApplicationLogStoreError(RuntimeError):
    """Typed failure raised when the audit row cannot be persisted."""


class ApplicationLogStore(Protocol):
    """Injected persistence boundary for completed application runs."""

    async def record_run(self, record: ApplicationRunRecord) -> ApplicationRunRecord: ...

    async def list_runs(
        self,
        job_id: UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ApplicationRunRecord]: ...

    async def count_applied_since(self, since: datetime) -> int: ...


class InMemoryApplicationLogStore:
    """Deterministic offline double preserving the repository ordering rules."""

    def __init__(self) -> None:
        self._records: dict[UUID, ApplicationRunRecord] = {}

    async def record_run(self, record: ApplicationRunRecord) -> ApplicationRunRecord:
        stored = record.model_copy(deep=True)
        self._records[stored.id] = stored
        return stored.model_copy(deep=True)

    async def list_runs(
        self,
        job_id: UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ApplicationRunRecord]:
        _validate_pagination(limit, offset)
        rows = [record for record in self._records.values() if record.job_id == job_id]
        rows.sort(key=lambda record: (record.applied_at, str(record.id)), reverse=True)
        return [record.model_copy(deep=True) for record in rows[offset : offset + limit]]

    async def count_applied_since(self, since: datetime) -> int:
        return sum(
            1
            for record in self._records.values()
            if record.outcome is ApplicationOutcome.APPLIED
            and _as_utc(record.applied_at) >= _as_utc(since)
        )


class PostgresApplicationLogStore:
    """Async SQLAlchemy repository over ``application_logs``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record_run(self, record: ApplicationRunRecord) -> ApplicationRunRecord:
        row = ApplicationLog(
            id=record.id,
            job_id=record.job_id,
            run_mode=record.run_mode,
            browser_tier_used=record.browser_tier_used,
            resume_track=record.resume_track,
            resume_variant_hash=record.resume_variant_hash,
            selected_chunk_ids=list(record.selected_chunk_ids),
            resume_storage_path=record.resume_storage_path,
            screenshot_storage_path=record.screenshot_storage_path,
            qa_transcript=[entry.model_dump(mode="json") for entry in record.qa_transcript],
            critic_report=(
                {} if record.critic_report is None else record.critic_report.model_dump(mode="json")
            ),
            total_tokens_used=record.total_tokens_used,
            duration_ms=record.duration_ms,
            outcome=record.outcome.value,
            trace_file_path=record.trace_file_path,
            applied_at=record.applied_at,
        )
        try:
            self._session.add(row)
            await self._session.flush()
            await self._session.commit()
        except SQLAlchemyError as exc:
            await self._session.rollback()
            raise ApplicationLogStoreError("application_logs insert failed") from exc
        return record.model_copy(deep=True)

    async def list_runs(
        self,
        job_id: UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ApplicationRunRecord]:
        _validate_pagination(limit, offset)
        statement = (
            select(ApplicationLog)
            .where(ApplicationLog.job_id == job_id)
            .order_by(ApplicationLog.applied_at.desc(), ApplicationLog.id.asc())
            .limit(limit)
            .offset(offset)
        )
        try:
            result = await self._session.execute(statement)
        except SQLAlchemyError as exc:
            raise ApplicationLogStoreError("application_logs query failed") from exc
        return [_row_to_record(row) for row in result.scalars().all()]

    async def count_applied_since(self, since: datetime) -> int:
        statement = select(func.count(ApplicationLog.id)).where(
            ApplicationLog.outcome == ApplicationOutcome.APPLIED.value,
            ApplicationLog.applied_at >= since,
        )
        try:
            result = await self._session.execute(statement)
        except SQLAlchemyError as exc:
            raise ApplicationLogStoreError("application_logs count query failed") from exc
        return int(result.scalar_one())


def _row_to_record(row: ApplicationLog) -> ApplicationRunRecord:
    critic_raw: dict[str, Any] = row.critic_report or {}
    return ApplicationRunRecord(
        id=row.id,
        job_id=row.job_id,
        run_mode=row.run_mode,
        browser_tier_used=row.browser_tier_used,
        resume_track=row.resume_track,
        resume_variant_hash=row.resume_variant_hash.rstrip(),
        selected_chunk_ids=list(row.selected_chunk_ids),
        resume_storage_path=row.resume_storage_path,
        screenshot_storage_path=row.screenshot_storage_path,
        qa_transcript=[QATranscriptEntry.model_validate(entry) for entry in row.qa_transcript],
        critic_report=CriticReport.model_validate(critic_raw) if critic_raw else None,
        total_tokens_used=row.total_tokens_used,
        duration_ms=row.duration_ms,
        outcome=ApplicationOutcome(row.outcome),
        trace_file_path=row.trace_file_path,
        applied_at=row.applied_at,
    )


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def utc_day_start(moment: datetime) -> datetime:
    """Return the inclusive UTC midnight boundary for ``moment``."""
    return _as_utc(moment).replace(hour=0, minute=0, second=0, microsecond=0)


def _validate_pagination(limit: int, offset: int) -> None:
    if limit < 0:
        raise ValueError("limit must be non-negative")
    if offset < 0:
        raise ValueError("offset must be non-negative")

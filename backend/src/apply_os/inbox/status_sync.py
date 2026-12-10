"""Deterministic mapping of ATS status emails onto ``jobs_catalog.status``.

Classification is pure regex work over the sanitized subject and body. A status
email is only applied when the sender is on the documented ATS allowlist, exactly
one active job matches the company name, and the transition is legal. Raw email
content is never logged; only a truncated subject hash is emitted for audit.
"""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

import structlog

from apply_os.domain.models import (
    ApplyErrorCode,
    JobRecordModel,
    JobStatus,
    JobStatusValue,
    StrictModel,
    UUIDValue,
)
from apply_os.inbox.models import ParsedEmail, is_ats_sender, sender_domain

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from uuid import UUID

__all__ = [
    "InMemoryStatusSyncStore",
    "StatusSyncOutcome",
    "StatusSyncResult",
    "StatusSyncService",
    "StatusSyncStore",
    "StatusSyncStoreError",
    "classify_status_email",
    "match_jobs_for_email",
]

logger = structlog.get_logger(__name__)

_OFFER_RE = re.compile(
    r"\b(?:job offer|offer letter|offer of employment|pleased to offer|"
    r"delighted to offer|we are offering you)\b",
    re.IGNORECASE,
)
_REJECTION_RE = re.compile(
    r"\b(?:unfortunately|not moving forward|unable to move forward|not selected|"
    r"regret to inform|unsuccessful|no longer under consideration|"
    r"decided not to proceed|will not be proceeding)\b",
    re.IGNORECASE,
)
_INTERVIEW_RE = re.compile(
    r"\b(?:schedule an interview|interview invitation|invite you to interview|"
    r"phone screen|technical screen|technical interview|hiring manager|"
    r"interview availability|interview scheduled|next round)\b",
    re.IGNORECASE,
)
_OA_RE = re.compile(
    r"\b(?:online assessment|coding assessment|coding challenge|take[- ]home|"
    r"hackerrank|codesignal|codility|assessment link)\b",
    re.IGNORECASE,
)

_SYNCABLE_STATUSES = frozenset(
    {
        JobStatus.APPLIED,
        JobStatus.OA_RECEIVED,
        JobStatus.INTERVIEW,
        JobStatus.OFFER,
    }
)

_ALLOWED_TRANSITIONS: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.APPLIED: frozenset(
        {
            JobStatus.OA_RECEIVED,
            JobStatus.INTERVIEW,
            JobStatus.REJECTED_COMPANY,
            JobStatus.OFFER,
        }
    ),
    JobStatus.OA_RECEIVED: frozenset(
        {
            JobStatus.INTERVIEW,
            JobStatus.REJECTED_COMPANY,
            JobStatus.OFFER,
        }
    ),
    JobStatus.INTERVIEW: frozenset(
        {
            JobStatus.REJECTED_COMPANY,
            JobStatus.OFFER,
        }
    ),
    JobStatus.OFFER: frozenset(),
}


class StatusSyncOutcome(StrEnum):
    """Terminal result of processing one status email."""

    UPDATED = "updated"
    UNCHANGED = "unchanged"
    IGNORED_SENDER = "ignored_sender"
    NO_SIGNAL = "no_signal"
    UNMATCHED = "unmatched"
    AMBIGUOUS = "ambiguous"
    SKIPPED_TRANSITION = "skipped_transition"


class StatusSyncResult(StrictModel):
    """Sanitized summary safe to log, trace, or return through an API boundary."""

    outcome: StatusSyncOutcome
    job_id: UUIDValue | None = None
    status: JobStatusValue | None = None
    sender_domain: str | None = None


class StatusSyncStoreError(RuntimeError):
    """Typed failure from the injected ``jobs_catalog`` status boundary."""

    error_code: ApplyErrorCode = ApplyErrorCode.NETWORK_TIMEOUT


class StatusSyncStore(Protocol):
    """Narrow persistence boundary used by the status synchronizer."""

    async def list_jobs_for_status_sync(self) -> Sequence[JobRecordModel]: ...

    async def update_job_status(
        self,
        job_id: UUID,
        status: JobStatus,
        *,
        now: datetime,
    ) -> bool: ...


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _normalize(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", " ", text.casefold())
    return " ".join(cleaned.split())


def _company_key(company: str) -> str:
    tokens = _normalize(company).split()
    while tokens and tokens[-1] in {
        "inc",
        "llc",
        "ltd",
        "limited",
        "corp",
        "corporation",
        "pvt",
        "private",
    }:
        tokens.pop()
    return " ".join(tokens)


def classify_status_email(email: ParsedEmail) -> JobStatus | None:
    """Map one sanitized email to a canonical job status using regex only."""
    text = f"{email.subject}\n{email.body_text}"
    if _OFFER_RE.search(text):
        return JobStatus.OFFER
    if _REJECTION_RE.search(text):
        return JobStatus.REJECTED_COMPANY
    if _INTERVIEW_RE.search(text):
        return JobStatus.INTERVIEW
    if _OA_RE.search(text):
        return JobStatus.OA_RECEIVED
    return None


def match_jobs_for_email(
    email: ParsedEmail,
    jobs: Sequence[JobRecordModel],
) -> tuple[JobRecordModel, ...]:
    """Return the longest matching company names; multiple hits mean ambiguity."""
    haystack = _normalize(f"{email.subject} {email.body_text}")
    best: list[JobRecordModel] = []
    best_length = 0
    for job in jobs:
        key = _company_key(job.company)
        if len(key) < 3 or key not in haystack:
            continue
        if len(key) > best_length:
            best = [job]
            best_length = len(key)
        elif len(key) == best_length:
            best.append(job)
    return tuple(best)


class InMemoryStatusSyncStore:
    """Deterministic offline double over the ``jobs_catalog`` status boundary."""

    def __init__(self, jobs: Sequence[JobRecordModel]) -> None:
        self._jobs: dict[UUID, JobRecordModel] = {job.id: job.model_copy(deep=True) for job in jobs}

    async def list_jobs_for_status_sync(self) -> list[JobRecordModel]:
        return [
            job.model_copy(deep=True)
            for job in self._jobs.values()
            if job.status in _SYNCABLE_STATUSES
        ]

    async def update_job_status(
        self,
        job_id: UUID,
        status: JobStatus,
        *,
        now: datetime,
    ) -> bool:
        job = self._jobs.get(job_id)
        if job is None:
            raise StatusSyncStoreError(f"job {job_id} does not exist")
        if job.status is status:
            return False
        self._jobs[job_id] = job.model_copy(update={"status": status, "updated_at": now})
        return True

    async def get_job(self, job_id: UUID) -> JobRecordModel | None:
        job = self._jobs.get(job_id)
        return None if job is None else job.model_copy(deep=True)


class StatusSyncService:
    """Classify, match, and persist ATS status emails without any LLM call."""

    def __init__(
        self,
        *,
        store: StatusSyncStore,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        self._store = store
        self._clock = clock

    async def sync(self, email: ParsedEmail) -> StatusSyncResult:
        domain = sender_domain(email.sender)
        if domain is None or not is_ats_sender(email.sender):
            return self._result(
                StatusSyncOutcome.IGNORED_SENDER,
                email,
                sender_domain=domain,
            )

        status = classify_status_email(email)
        if status is None:
            return self._result(
                StatusSyncOutcome.NO_SIGNAL,
                email,
                sender_domain=domain,
            )

        try:
            jobs = await self._store.list_jobs_for_status_sync()
        except StatusSyncStoreError as exc:
            logger.warning(
                "status_sync_store_failed",
                operation="list",
                error_type=type(exc).__name__,
                error_code=exc.error_code.value,
            )
            raise

        matches = match_jobs_for_email(email, jobs)
        if not matches:
            return self._result(
                StatusSyncOutcome.UNMATCHED,
                email,
                sender_domain=domain,
                status=status,
            )
        if len(matches) > 1:
            return self._result(
                StatusSyncOutcome.AMBIGUOUS,
                email,
                sender_domain=domain,
                status=status,
            )

        job = matches[0]
        if job.status is status:
            return self._result(
                StatusSyncOutcome.UNCHANGED,
                email,
                sender_domain=domain,
                status=status,
                job_id=job.id,
            )
        allowed = _ALLOWED_TRANSITIONS.get(job.status, frozenset())
        if status not in allowed:
            return self._result(
                StatusSyncOutcome.SKIPPED_TRANSITION,
                email,
                sender_domain=domain,
                status=status,
                job_id=job.id,
            )

        try:
            changed = await self._store.update_job_status(job.id, status, now=self._clock())
        except StatusSyncStoreError as exc:
            logger.warning(
                "status_sync_store_failed",
                operation="update",
                job_id=str(job.id),
                error_type=type(exc).__name__,
                error_code=exc.error_code.value,
            )
            raise

        return self._result(
            StatusSyncOutcome.UPDATED if changed else StatusSyncOutcome.UNCHANGED,
            email,
            sender_domain=domain,
            status=status,
            job_id=job.id,
        )

    def _result(
        self,
        outcome: StatusSyncOutcome,
        email: ParsedEmail,
        *,
        sender_domain: str | None,
        status: JobStatus | None = None,
        job_id: UUID | None = None,
    ) -> StatusSyncResult:
        logger.info(
            "status_sync_processed",
            outcome=outcome.value,
            sender_domain=sender_domain,
            status=None if status is None else status.value,
            job_id=None if job_id is None else str(job_id),
            subject_hash=hashlib.sha256(email.subject.encode("utf-8")).hexdigest()[:16],
        )
        return StatusSyncResult(
            outcome=outcome,
            job_id=job_id,
            status=status,
            sender_domain=sender_domain,
        )

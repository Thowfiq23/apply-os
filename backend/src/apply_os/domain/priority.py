"""Pure deadline-aware priority scoring.

The caller always supplies ``now``; this module never reads the system clock.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from apply_os.domain.models import JobRecordModel

__all__ = [
    "compute_priority_score",
    "deadline_urgency",
    "freshness_score",
    "is_critical_lane",
    "is_expired",
    "token_efficiency",
]


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def deadline_urgency(deadline: datetime | None, now: datetime) -> float:
    """Map time remaining until the deadline into the documented urgency buckets."""
    if deadline is None:
        return 35.0

    hours_remaining = (_as_utc(deadline) - _as_utc(now)).total_seconds() / 3600.0
    if hours_remaining <= 24.0:
        return 100.0
    if hours_remaining <= 48.0:
        return 80.0
    if hours_remaining <= 72.0:
        return 55.0
    return 40.0


def freshness_score(posted_at: datetime | None, now: datetime) -> float:
    """Score freshness: 100 for the first day, then decay 8 points per day."""
    if posted_at is None:
        return 50.0

    age_days = (_as_utc(now) - _as_utc(posted_at)).total_seconds() / 86400.0
    if age_days <= 1.0:
        return 100.0
    return max(10.0, 100.0 - 8.0 * (age_days - 1.0))


def token_efficiency(estimated_tokens: int) -> float:
    """Reward jobs whose application is expected to consume fewer LLM tokens."""
    if estimated_tokens <= 500:
        return 100.0
    if estimated_tokens >= 3000:
        return 20.0
    return 100.0 - 80.0 * (estimated_tokens - 500) / 2500.0


def compute_priority_score(job: JobRecordModel, now: datetime) -> float:
    """Compute P = 0.40*U + 0.40*F + 0.15*R + 0.05*E."""
    fit = min(100.0, max(0.0, job.fit_score))
    score = (
        0.40 * deadline_urgency(job.apply_deadline, now)
        + 0.40 * fit
        + 0.15 * freshness_score(job.posted_at, now)
        + 0.05 * token_efficiency(job.estimated_tokens)
    )
    return round(score, 2)


def is_critical_lane(job: JobRecordModel, now: datetime) -> bool:
    """Critical lane: starred, or due within the next 24 hours."""
    if job.is_starred:
        return True
    if job.apply_deadline is None:
        return False
    return _as_utc(job.apply_deadline) <= _as_utc(now) + timedelta(hours=24)


def is_expired(job: JobRecordModel, now: datetime) -> bool:
    """A job expires once its deadline is at or before ``now``."""
    if job.apply_deadline is None:
        return False
    return _as_utc(job.apply_deadline) <= _as_utc(now)

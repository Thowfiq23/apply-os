"""Deterministic factories for queue and scheduler unit tests."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from apply_os.domain.models import (
    AtsProvider,
    DomainTag,
    JobRecordModel,
    JobStatus,
)

_NOW = datetime(2025, 1, 5, 12, tzinfo=UTC)


def make_job_record(**overrides: Any) -> JobRecordModel:
    """Build a queued, hard-filter-passing job with deterministic defaults."""
    values: dict[str, Any] = {
        "external_hash": "a" * 64,
        "source": "greenhouse",
        "ats_provider": AtsProvider.GREENHOUSE,
        "company": "Acme",
        "title": "Backend Engineer",
        "domain_tag": DomainTag.SWE_BACKEND,
        "location": "Bengaluru",
        "is_remote": False,
        "apply_url": "https://boards.greenhouse.io/acme/jobs/1",
        "jd_text": "Build FastAPI backend services with PostgreSQL and Python.",
        "posted_at": _NOW - timedelta(days=2),
        "apply_deadline": None,
        "is_starred": False,
        "hard_filter_passed": True,
        "hard_filter_reason": None,
        "fit_score": 80.0,
        "estimated_tokens": 1500,
        "priority_score": 75.0,
        "status": JobStatus.QUEUED,
        "attempt_count": 0,
        "created_at": _NOW - timedelta(hours=1),
        "updated_at": _NOW - timedelta(hours=1),
    }
    values.update(overrides)
    return JobRecordModel(**values)

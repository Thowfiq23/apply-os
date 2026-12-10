"""Offline unit tests for the deadline-aware priority scoring formula."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from apply_os.domain.priority import (
    compute_priority_score,
    deadline_urgency,
    freshness_score,
    is_critical_lane,
    is_expired,
    token_efficiency,
)
from tests.unit.domain_factories import NOW, make_job


@pytest.mark.unit
@pytest.mark.parametrize(
    ("hours", "expected"),
    [
        (0.5, 100.0),
        (24.0, 100.0),
        (24.01, 80.0),
        (48.0, 80.0),
        (48.01, 55.0),
        (72.0, 55.0),
        (72.01, 40.0),
        (240.0, 40.0),
    ],
)
def test_deadline_urgency_buckets(hours: float, expected: float) -> None:
    deadline = NOW + timedelta(hours=hours)

    assert deadline_urgency(deadline, NOW) == expected


@pytest.mark.unit
def test_deadline_urgency_defaults_to_35_when_absent() -> None:
    assert deadline_urgency(None, NOW) == 35.0


@pytest.mark.unit
def test_overdue_deadline_remains_critical() -> None:
    assert deadline_urgency(NOW - timedelta(hours=2), NOW) == 100.0


@pytest.mark.unit
@pytest.mark.parametrize(
    ("hours", "expected"),
    [
        (0.0, 100.0),
        (12.0, 100.0),
        (24.0, 100.0),
        (48.0, 92.0),
        (72.0, 84.0),
        (240.0, 28.0),
        (720.0, 10.0),
    ],
)
def test_freshness_decays_eight_points_per_day_to_floor(hours: float, expected: float) -> None:
    posted_at = NOW - timedelta(hours=hours)

    assert freshness_score(posted_at, NOW) == expected


@pytest.mark.unit
def test_freshness_defaults_to_50_when_posted_at_is_absent() -> None:
    assert freshness_score(None, NOW) == 50.0


@pytest.mark.unit
@pytest.mark.parametrize(
    ("tokens", "expected"),
    [
        (0, 100.0),
        (500, 100.0),
        (1750, 60.0),
        (3000, 20.0),
        (9000, 20.0),
    ],
)
def test_token_efficiency_scales_linearly(tokens: int, expected: float) -> None:
    assert token_efficiency(tokens) == expected


@pytest.mark.unit
def test_priority_score_uses_documented_weighting() -> None:
    job = make_job(
        fit_score=80.0,
        estimated_tokens=1750,
        posted_at=NOW - timedelta(hours=48),
        apply_deadline=NOW + timedelta(hours=12),
    )

    assert compute_priority_score(job, NOW) == pytest.approx(88.8)


@pytest.mark.unit
def test_priority_score_handles_missing_dates_and_low_fit() -> None:
    job = make_job(fit_score=0.0, estimated_tokens=500)

    expected = 0.40 * 35.0 + 0.40 * 0.0 + 0.15 * 50.0 + 0.05 * 100.0
    assert compute_priority_score(job, NOW) == pytest.approx(expected)


@pytest.mark.unit
def test_priority_score_accepts_naive_datetimes_deterministically() -> None:
    naive_now = datetime(2026, 1, 1, 12, 0)
    job = make_job(
        posted_at=datetime(2025, 12, 31, 12, 0),
        apply_deadline=datetime(2026, 1, 2, 12, 0),
    )

    aware_job = make_job(
        posted_at=datetime(2025, 12, 31, 12, 0, tzinfo=UTC),
        apply_deadline=datetime(2026, 1, 2, 12, 0, tzinfo=UTC),
    )

    assert compute_priority_score(job, naive_now) == compute_priority_score(aware_job, NOW)


@pytest.mark.unit
def test_starred_job_is_always_critical_lane() -> None:
    job = make_job(is_starred=True, apply_deadline=NOW + timedelta(days=30))

    assert is_critical_lane(job, NOW) is True


@pytest.mark.unit
@pytest.mark.parametrize(
    ("hours", "expected"),
    [
        (0.0, True),
        (24.0, True),
        (24.001, False),
        (-2.0, True),
    ],
)
def test_critical_lane_uses_24_hour_window(hours: float, expected: bool) -> None:
    job = make_job(apply_deadline=NOW + timedelta(hours=hours))

    assert is_critical_lane(job, NOW) is expected


@pytest.mark.unit
def test_job_without_deadline_is_not_critical_unless_starred() -> None:
    assert is_critical_lane(make_job(), NOW) is False


@pytest.mark.unit
@pytest.mark.parametrize(
    ("hours", "expected"),
    [
        (-1.0, True),
        (0.0, True),
        (1.0, False),
    ],
)
def test_expiry_uses_deadline_inclusive_boundary(hours: float, expected: bool) -> None:
    job = make_job(apply_deadline=NOW + timedelta(hours=hours))

    assert is_expired(job, NOW) is expected


@pytest.mark.unit
def test_job_without_deadline_never_expires() -> None:
    assert is_expired(make_job(), NOW) is False

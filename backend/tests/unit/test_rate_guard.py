"""Offline tests for deterministic ATS cooldown jitter and backoff."""

from __future__ import annotations

import random
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.dialects import postgresql

from apply_os.domain.models import AtsProvider
from apply_os.scheduler.rate_guard import (
    AtsRateLimitGuard,
    AtsRateLimitState,
    InMemoryAtsRateLimitStore,
    build_ats_rate_limit_upsert_statement,
    compute_cooldown_seconds,
)

_NOW = datetime(2025, 1, 5, 12, tzinfo=UTC)
_STANDARD_PROVIDERS = (
    AtsProvider.GREENHOUSE,
    AtsProvider.LEVER,
    AtsProvider.ASHBY,
    AtsProvider.OTHER,
)
_ENTERPRISE_PROVIDERS = (
    AtsProvider.WORKDAY,
    AtsProvider.ICIMS,
    AtsProvider.SUCCESSFACTORS,
    AtsProvider.SMARTRECRUITERS,
    AtsProvider.ORACLE_HCM,
    AtsProvider.LINKEDIN,
)


@pytest.mark.unit
@pytest.mark.parametrize("provider", _STANDARD_PROVIDERS)
def test_standard_ats_jitter_stays_in_45_to_120_seconds(provider: AtsProvider) -> None:
    seconds = compute_cooldown_seconds(provider, 0, random.Random(7))

    assert 45.0 <= seconds <= 120.0


@pytest.mark.unit
@pytest.mark.parametrize("provider", _ENTERPRISE_PROVIDERS)
def test_enterprise_ats_jitter_stays_in_120_to_300_seconds(provider: AtsProvider) -> None:
    seconds = compute_cooldown_seconds(provider, 0, random.Random(7))

    assert 120.0 <= seconds <= 300.0


@pytest.mark.unit
def test_jitter_is_deterministic_for_the_same_seed() -> None:
    first = compute_cooldown_seconds(AtsProvider.GREENHOUSE, 0, random.Random(42))
    second = compute_cooldown_seconds(AtsProvider.GREENHOUSE, 0, random.Random(42))

    assert first == second


def test_settings_bounds_override_standard_jitter() -> None:
    seconds = compute_cooldown_seconds(
        AtsProvider.GREENHOUSE,
        0,
        random.Random(7),
        min_cooldown_seconds=200,
        max_cooldown_seconds=200,
    )

    assert seconds == pytest.approx(200.0)


def test_settings_bounds_never_shrink_the_enterprise_floor() -> None:
    seconds = compute_cooldown_seconds(
        AtsProvider.WORKDAY,
        0,
        random.Random(7),
        min_cooldown_seconds=10,
        max_cooldown_seconds=20,
    )

    assert 120.0 <= seconds <= 300.0


def test_guard_rejects_inverted_cooldown_bounds() -> None:
    with pytest.raises(ValueError):
        AtsRateLimitGuard(
            InMemoryAtsRateLimitStore(),
            min_cooldown_seconds=30,
            max_cooldown_seconds=10,
        )


@pytest.mark.unit
@pytest.mark.parametrize(("failures", "base"), [(1, 360.0), (2, 720.0), (3, 1440.0)])
def test_consecutive_429s_apply_exponential_backoff(failures: int, base: float) -> None:
    seconds = compute_cooldown_seconds(
        AtsProvider.GREENHOUSE,
        failures,
        random.Random(11),
    )

    assert base + 45.0 <= seconds <= base + 120.0


@pytest.mark.unit
def test_exponential_backoff_is_capped_at_one_hour() -> None:
    seconds = compute_cooldown_seconds(AtsProvider.WORKDAY, 10, random.Random(3))

    assert seconds == 3600.0


@pytest.mark.unit
def test_retry_after_seconds_wins_when_larger_than_backoff() -> None:
    seconds = compute_cooldown_seconds(
        AtsProvider.GREENHOUSE,
        1,
        random.Random(5),
        retry_after_seconds=5000.0,
    )

    assert seconds == 5000.0


@pytest.mark.unit
def test_retry_after_seconds_never_shrinks_the_computed_backoff() -> None:
    seconds = compute_cooldown_seconds(
        AtsProvider.GREENHOUSE,
        1,
        random.Random(5),
        retry_after_seconds=10.0,
    )

    assert seconds >= 405.0


@pytest.mark.unit
async def test_record_attempt_upserts_state_and_cooldown_expires() -> None:
    store = InMemoryAtsRateLimitStore()
    guard = AtsRateLimitGuard(store, rng=random.Random(19))

    state = await guard.record_attempt(AtsProvider.GREENHOUSE, _NOW)

    assert state.ats_provider is AtsProvider.GREENHOUSE
    assert state.last_attempt_at == _NOW
    assert state.consecutive_429s == 0
    assert state.cooldown_until is not None
    assert 45.0 <= (state.cooldown_until - _NOW).total_seconds() <= 120.0

    active = await guard.get_active_cooldowns(_NOW)
    assert set(active) == {AtsProvider.GREENHOUSE}
    assert active[AtsProvider.GREENHOUSE] == state.cooldown_until

    later = state.cooldown_until + timedelta(seconds=1)
    assert await guard.get_active_cooldowns(later) == {}


@pytest.mark.unit
async def test_rate_limited_attempts_increment_counter_and_back_off() -> None:
    store = InMemoryAtsRateLimitStore()
    guard = AtsRateLimitGuard(store, rng=random.Random(23))

    first = await guard.record_attempt(
        AtsProvider.LEVER,
        _NOW,
        was_rate_limited=True,
    )
    second = await guard.record_attempt(
        AtsProvider.LEVER,
        _NOW + timedelta(seconds=1),
        was_rate_limited=True,
    )

    assert first.consecutive_429s == 1
    assert second.consecutive_429s == 2
    assert first.cooldown_until is not None
    assert second.cooldown_until is not None
    assert (second.cooldown_until - (_NOW + timedelta(seconds=1))).total_seconds() > (
        first.cooldown_until - _NOW
    ).total_seconds()


@pytest.mark.unit
async def test_successful_attempt_resets_consecutive_429_counter() -> None:
    store = InMemoryAtsRateLimitStore(
        [
            AtsRateLimitState(
                ats_provider=AtsProvider.ASHBY,
                last_attempt_at=_NOW - timedelta(minutes=5),
                cooldown_until=_NOW - timedelta(minutes=1),
                consecutive_429s=3,
            )
        ]
    )
    guard = AtsRateLimitGuard(store, rng=random.Random(29))

    state = await guard.record_attempt(AtsProvider.ASHBY, _NOW)

    assert state.consecutive_429s == 0


@pytest.mark.unit
def test_postgres_upsert_compiles_atomic_on_conflict_statement() -> None:
    state = AtsRateLimitState(
        ats_provider=AtsProvider.SUCCESSFACTORS,
        last_attempt_at=_NOW,
        cooldown_until=_NOW + timedelta(minutes=5),
        consecutive_429s=2,
    )

    sql = str(
        build_ats_rate_limit_upsert_statement(state).compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    )

    assert "INSERT INTO ats_rate_limits" in sql
    assert "ON CONFLICT (ats_provider) DO UPDATE" in sql
    for column in ("last_attempt_at", "cooldown_until", "consecutive_429s"):
        assert column in sql

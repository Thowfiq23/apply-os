"""Offline unit tests for the 80/20 quota ledger and rate-limit parser.

No socket, database, or provider is touched: the ledger runs against the
deterministic in-memory store and every timestamp is injected explicitly.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest
from pydantic import SecretStr
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from apply_os.config import Settings
from apply_os.db.models import QuotaLedger as QuotaLedgerRow
from apply_os.domain.models import LlmProvider, ModelTier
from apply_os.llm.quota_ledger import (
    InMemoryQuotaStore,
    PostgresQuotaStore,
    QuotaBucketState,
    QuotaLedger,
    build_quota_upsert_statement,
    parse_rate_limit_headers,
)
from apply_os.llm.router import TaskTier

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
NEXT_MIDNIGHT = datetime(2026, 1, 2, 0, 0, tzinfo=UTC)


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "groq_api_key": SecretStr("gsk_unit_test"),
        "nvidia_api_key": SecretStr("nvapi-unit-test"),
        "gemini_api_key": SecretStr("AIza-unit-test"),
        "openrouter_api_key": SecretStr("sk-or-v1-unit-test"),
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def _bucket(
    provider: LlmProvider = LlmProvider.GROQ,
    model_tier: ModelTier = ModelTier.SMALL,
    *,
    budget: int = 1000,
    used: int = 0,
    requests_used: int = 0,
    cooldown_until: datetime | None = None,
    resets_at: datetime | None = None,
) -> QuotaBucketState:
    return QuotaBucketState(
        provider=provider,
        model_tier=model_tier,
        daily_budget_tokens=budget,
        tokens_used_today=used,
        requests_used_today=requests_used,
        cooldown_until=cooldown_until,
        resets_at=resets_at or NOW + timedelta(hours=12),
        updated_at=NOW,
    )


def _ledger(
    *buckets: QuotaBucketState,
    **settings_overrides: Any,
) -> tuple[InMemoryQuotaStore, QuotaLedger]:
    store = InMemoryQuotaStore(buckets)
    ledger = QuotaLedger(store, _settings(**settings_overrides), clock=lambda: NOW)
    return store, ledger


@pytest.mark.unit
@pytest.mark.parametrize(
    ("raw", "seconds"),
    [
        ("500ms", 0.5),
        ("45s", 45.0),
        ("1m30s", 90.0),
        ("2h15m4.5s", 8104.5),
        ("1d2h", 93_600.0),
        ("12.5", 12.5),
        ("90", 90.0),
    ],
)
def test_parse_reset_header_supports_go_durations_and_seconds(raw: str, seconds: float) -> None:
    update = parse_rate_limit_headers({"x-ratelimit-reset-tokens": raw}, NOW)

    assert update.tokens_reset_at == NOW + timedelta(seconds=seconds)


@pytest.mark.unit
def test_parse_supports_unix_epoch_seconds_and_milliseconds() -> None:
    epoch_seconds = int(NOW.timestamp()) + 120
    epoch_milliseconds = epoch_seconds * 1000

    from_seconds = parse_rate_limit_headers(
        {"x-ratelimit-reset-requests": str(epoch_seconds)},
        NOW,
    )
    from_milliseconds = parse_rate_limit_headers(
        {"x-ratelimit-reset-requests": str(epoch_milliseconds)},
        NOW,
    )

    expected = datetime.fromtimestamp(epoch_seconds, tz=UTC)
    assert from_seconds.requests_reset_at == expected
    assert from_milliseconds.requests_reset_at == expected


@pytest.mark.unit
def test_parse_reads_remaining_headers_and_retry_after_case_insensitively() -> None:
    update = parse_rate_limit_headers(
        {
            "X-RateLimit-Remaining-Tokens": "1234",
            "x-ratelimit-remaining-requests": "7",
            "Retry-After": "30",
        },
        NOW,
    )

    assert update.remaining_tokens == 1234
    assert update.remaining_requests == 7
    assert update.retry_after_at == NOW + timedelta(seconds=30)


@pytest.mark.unit
def test_parse_ignores_missing_and_malformed_headers() -> None:
    update = parse_rate_limit_headers(
        {
            "x-ratelimit-remaining-tokens": "not-a-number",
            "x-ratelimit-reset-tokens": "later",
            "x-ratelimit-reset-requests": "",
            "retry-after": "soon",
            "x-ratelimit-remaining-requests": "-3",
        },
        NOW,
    )

    assert update.remaining_tokens is None
    assert update.remaining_requests is None
    assert update.tokens_reset_at is None
    assert update.requests_reset_at is None
    assert update.retry_after_at is None


@pytest.mark.unit
def test_parse_with_no_relevant_headers_returns_empty_update() -> None:
    update = parse_rate_limit_headers({}, NOW)

    assert update.model_dump() == {
        "remaining_tokens": None,
        "remaining_requests": None,
        "tokens_reset_at": None,
        "requests_reset_at": None,
        "retry_after_at": None,
    }


@pytest.mark.unit
async def test_can_spend_allows_usage_at_exact_normal_ceiling() -> None:
    _store, ledger = _ledger(_bucket(used=700))

    allowed = await ledger.can_spend(
        LlmProvider.GROQ,
        ModelTier.SMALL,
        estimated_tokens=100,
        is_critical=False,
        now=NOW,
    )

    assert allowed is True


@pytest.mark.unit
async def test_can_spend_blocks_usage_above_normal_ceiling() -> None:
    _store, ledger = _ledger(_bucket(used=701))

    allowed = await ledger.can_spend(
        LlmProvider.GROQ,
        ModelTier.SMALL,
        estimated_tokens=100,
        is_critical=False,
        now=NOW,
    )

    assert allowed is False


@pytest.mark.unit
async def test_critical_lane_can_use_the_twenty_percent_reserve() -> None:
    _store, ledger = _ledger(_bucket(used=900))

    allowed = await ledger.can_spend(
        LlmProvider.GROQ,
        ModelTier.SMALL,
        estimated_tokens=100,
        is_critical=True,
        now=NOW,
    )
    over_budget = await ledger.can_spend(
        LlmProvider.GROQ,
        ModelTier.SMALL,
        estimated_tokens=101,
        is_critical=True,
        now=NOW,
    )

    assert allowed is True
    assert over_budget is False


@pytest.mark.unit
async def test_zero_budget_bucket_never_allows_spend() -> None:
    _store, ledger = _ledger(_bucket(budget=0))

    assert (
        await ledger.can_spend(
            LlmProvider.GROQ,
            ModelTier.SMALL,
            estimated_tokens=0,
            is_critical=True,
            now=NOW,
        )
        is False
    )


@pytest.mark.unit
async def test_active_cooldown_blocks_normal_and_critical_spend() -> None:
    _store, ledger = _ledger(_bucket(cooldown_until=NOW + timedelta(seconds=30)))

    assert (
        await ledger.can_spend(
            LlmProvider.GROQ,
            ModelTier.SMALL,
            estimated_tokens=0,
            is_critical=False,
            now=NOW,
        )
        is False
    )
    assert (
        await ledger.can_spend(
            LlmProvider.GROQ,
            ModelTier.SMALL,
            estimated_tokens=0,
            is_critical=True,
            now=NOW,
        )
        is False
    )


@pytest.mark.unit
async def test_expired_cooldown_is_cleared_on_next_read() -> None:
    store, ledger = _ledger(_bucket(cooldown_until=NOW - timedelta(seconds=1)))

    bucket = await ledger.get_bucket(LlmProvider.GROQ, ModelTier.SMALL, now=NOW)
    persisted = await store.get(LlmProvider.GROQ, ModelTier.SMALL)

    assert bucket.cooldown_until is None
    assert persisted is not None
    assert persisted.cooldown_until is None


@pytest.mark.unit
async def test_daily_rollover_resets_counters_and_advances_to_next_utc_midnight() -> None:
    store, ledger = _ledger(
        _bucket(
            used=900,
            requests_used=12,
            cooldown_until=NOW - timedelta(minutes=5),
            resets_at=NOW - timedelta(hours=1),
        )
    )

    bucket = await ledger.get_bucket(LlmProvider.GROQ, ModelTier.SMALL, now=NOW)
    persisted = await store.get(LlmProvider.GROQ, ModelTier.SMALL)

    assert bucket.tokens_used_today == 0
    assert bucket.requests_used_today == 0
    assert bucket.cooldown_until is None
    assert bucket.resets_at == NEXT_MIDNIGHT
    assert bucket.updated_at == NOW
    assert persisted == bucket


@pytest.mark.unit
async def test_record_usage_increments_counters_and_honors_reset_headers() -> None:
    store, ledger = _ledger(_bucket())

    bucket = await ledger.record_usage(
        LlmProvider.GROQ,
        ModelTier.SMALL,
        tokens_used=500,
        headers={
            "x-ratelimit-remaining-tokens": "0",
            "x-ratelimit-reset-tokens": "45s",
        },
        now=NOW,
    )

    assert bucket.tokens_used_today == 500
    assert bucket.requests_used_today == 1
    assert bucket.cooldown_until == NOW + timedelta(seconds=45)
    assert await store.get(LlmProvider.GROQ, ModelTier.SMALL) == bucket


@pytest.mark.unit
async def test_record_usage_without_rate_limit_headers_leaves_cooldown_empty() -> None:
    _store, ledger = _ledger(_bucket())

    bucket = await ledger.record_usage(
        LlmProvider.GROQ,
        ModelTier.SMALL,
        tokens_used=25,
        now=NOW,
    )

    assert bucket.tokens_used_today == 25
    assert bucket.requests_used_today == 1
    assert bucket.cooldown_until is None


@pytest.mark.unit
async def test_mark_cooldown_defaults_to_sixty_seconds_and_never_shortens() -> None:
    _store, ledger = _ledger(_bucket(cooldown_until=NOW + timedelta(seconds=90)))

    defaulted = await ledger.mark_cooldown(LlmProvider.GROQ, ModelTier.SMALL, now=NOW)
    explicit = await ledger.mark_cooldown(
        LlmProvider.GROQ,
        ModelTier.SMALL,
        cooldown_until=NOW + timedelta(seconds=10),
        now=NOW,
    )

    assert defaulted.cooldown_until == NOW + timedelta(seconds=90)
    assert explicit.cooldown_until == NOW + timedelta(seconds=90)


@pytest.mark.unit
async def test_mark_cooldown_sets_default_when_bucket_has_none() -> None:
    _store, ledger = _ledger(_bucket())

    bucket = await ledger.mark_cooldown(LlmProvider.GROQ, ModelTier.SMALL, now=NOW)

    assert bucket.cooldown_until == NOW + timedelta(seconds=60)


@pytest.mark.unit
async def test_earliest_reset_at_returns_soonest_unavailable_boundary() -> None:
    _store, ledger = _ledger(
        _bucket(
            LlmProvider.GROQ,
            ModelTier.SMALL,
            cooldown_until=NOW + timedelta(seconds=30),
        ),
        _bucket(
            LlmProvider.NVIDIA,
            ModelTier.SMALL,
            used=1000,
            resets_at=NOW + timedelta(hours=2),
        ),
        _bucket(
            LlmProvider.GEMINI,
            ModelTier.VISION,
            resets_at=NOW + timedelta(hours=3),
        ),
    )

    assert await ledger.earliest_reset_at(now=NOW) == NOW + timedelta(seconds=30)


@pytest.mark.unit
async def test_earliest_reset_at_is_none_when_every_bucket_has_capacity() -> None:
    _store, ledger = _ledger(
        _bucket(used=10),
        _bucket(LlmProvider.NVIDIA, ModelTier.LARGE, used=10),
    )

    assert await ledger.earliest_reset_at(now=NOW) is None


@pytest.mark.unit
async def test_earliest_reset_at_ignores_expired_cooldowns_and_rolls_over_counters() -> None:
    _store, ledger = _ledger(
        _bucket(
            used=1000,
            cooldown_until=NOW - timedelta(minutes=1),
            resets_at=NOW - timedelta(minutes=1),
        )
    )

    assert await ledger.earliest_reset_at(now=NOW) is None


@pytest.mark.unit
async def test_reserve_mode_activates_at_the_eighty_percent_ceiling() -> None:
    _store, ledger = _ledger(_bucket(budget=1000, used=799))

    assert await ledger.is_reserve_mode_active(TaskTier.TIER_1_FAST, now=NOW) is False

    _store_two, ledger_two = _ledger(_bucket(budget=1000, used=800))

    assert await ledger_two.is_reserve_mode_active(TaskTier.TIER_1_FAST, now=NOW) is True


@pytest.mark.unit
async def test_reserve_mode_is_scoped_to_the_task_tier_model_class() -> None:
    _store, ledger = _ledger(
        _bucket(LlmProvider.GROQ, ModelTier.SMALL, used=0),
        _bucket(LlmProvider.GROQ, ModelTier.LARGE, used=1000),
    )

    assert await ledger.is_reserve_mode_active(TaskTier.TIER_1_FAST, now=NOW) is False
    assert await ledger.is_reserve_mode_active(TaskTier.TIER_2_REASONING, now=NOW) is True


@pytest.mark.unit
async def test_reserve_mode_is_false_when_no_buckets_exist() -> None:
    _store, ledger = _ledger()

    assert await ledger.is_reserve_mode_active(TaskTier.TIER_1_FAST, now=NOW) is False


@pytest.mark.unit
def test_postgres_upsert_statement_targets_composite_primary_key() -> None:
    statement = build_quota_upsert_statement(_bucket(used=42))
    compiled = str(statement.compile(dialect=postgresql.dialect()))

    assert "INSERT INTO quota_ledger" in compiled
    assert "ON CONFLICT (provider, model_tier) DO UPDATE" in compiled
    assert "tokens_used_today" in compiled


@pytest.mark.unit
async def test_postgres_store_reads_composite_key_and_maps_row() -> None:
    row = QuotaLedgerRow(
        provider="groq",
        model_tier="small",
        daily_budget_tokens=1000,
        tokens_used_today=10,
        requests_used_today=2,
        cooldown_until=None,
        resets_at=NOW + timedelta(hours=12),
        updated_at=NOW,
    )
    session = AsyncMock(spec=AsyncSession)
    session.get.return_value = row
    store = PostgresQuotaStore(session)

    bucket = await store.get(LlmProvider.GROQ, ModelTier.SMALL)

    session.get.assert_awaited_once_with(QuotaLedgerRow, ("groq", "small"))
    assert bucket is not None
    assert bucket.provider is LlmProvider.GROQ
    assert bucket.model_tier is ModelTier.SMALL
    assert bucket.tokens_used_today == 10


@pytest.mark.unit
async def test_postgres_store_returns_none_for_missing_row() -> None:
    session = AsyncMock(spec=AsyncSession)
    session.get.return_value = None
    store = PostgresQuotaStore(session)

    assert await store.get(LlmProvider.GROQ, ModelTier.SMALL) is None


@pytest.mark.unit
async def test_in_memory_store_returns_defensive_copies() -> None:
    store = InMemoryQuotaStore([_bucket()])
    original = _bucket(used=5)

    await store.upsert(original)
    original.tokens_used_today = 999
    stored = await store.get(LlmProvider.GROQ, ModelTier.SMALL)

    assert stored is not None
    assert stored.tokens_used_today == 5

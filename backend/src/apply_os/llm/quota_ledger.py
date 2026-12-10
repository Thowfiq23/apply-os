"""Multi-provider free-tier quota ledger with 80/20 partitioning.

The ledger is deterministic: callers inject ``now`` and the only I/O goes through
a :class:`QuotaStore`. Pure parsing helpers accept provider headers and return
typed reset instants so the router can honor ``Retry-After`` and Groq-style
duration headers without guessing.

Normal jobs may consume up to ``settings.quota_normal_ceiling_ratio`` (80% by
default) of each bucket. Critical jobs (deadline within 24 hours or starred) may
consume the remaining 20% reserve.
"""

from __future__ import annotations

import asyncio
import math
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Annotated, Protocol

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from apply_os.db.models import QuotaLedger as QuotaLedgerRow
from apply_os.domain.models import LlmProvider, ModelTier

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping

    from sqlalchemy.dialects.postgresql import Insert
    from sqlalchemy.ext.asyncio import AsyncSession

    from apply_os.config import Settings
    from apply_os.llm.router import TaskTier

__all__ = [
    "InMemoryQuotaStore",
    "PostgresQuotaStore",
    "QuotaBucketState",
    "QuotaLedger",
    "QuotaStore",
    "RateLimitUpdate",
    "build_quota_upsert_statement",
    "default_daily_budget",
    "parse_rate_limit_headers",
]

_DEFAULT_COOLDOWN_SECONDS = 60
_EPOCH_SECONDS_THRESHOLD = 1_000_000_000.0
_EPOCH_MILLISECONDS_THRESHOLD = 1_000_000_000_000.0
_FLOAT_TOLERANCE = 1e-12
_DURATION_PART = re.compile(r"(?P<value>\d+(?:\.\d+)?)(?P<unit>ms|s|m|h|d)")
_DURATION_MULTIPLIERS = {
    "ms": 0.001,
    "s": 1.0,
    "m": 60.0,
    "h": 3_600.0,
    "d": 86_400.0,
}
_TASK_TIER_MODEL_TIERS = {
    "tier_1_fast": ModelTier.SMALL,
    "tier_2_reasoning": ModelTier.LARGE,
    "tier_3_long_vision": ModelTier.VISION,
}


class RateLimitUpdate(BaseModel):
    """Typed view of the rate-limit headers returned by free providers."""

    model_config = ConfigDict(extra="forbid", strict=True)

    remaining_tokens: int | None = None
    remaining_requests: int | None = None
    tokens_reset_at: datetime | None = None
    requests_reset_at: datetime | None = None
    retry_after_at: datetime | None = None


def _coerce_provider(value: object) -> object:
    if isinstance(value, LlmProvider):
        return value
    if isinstance(value, str):
        return LlmProvider(value)
    return value


def _coerce_model_tier(value: object) -> object:
    if isinstance(value, ModelTier):
        return value
    if isinstance(value, str):
        return ModelTier(value)
    return value


_ProviderValue = Annotated[LlmProvider, BeforeValidator(_coerce_provider)]
_ModelTierValue = Annotated[ModelTier, BeforeValidator(_coerce_model_tier)]


class QuotaBucketState(BaseModel):
    """Strict mirror of one ``quota_ledger`` row."""

    model_config = ConfigDict(extra="forbid", strict=True)

    provider: _ProviderValue
    model_tier: _ModelTierValue
    daily_budget_tokens: int = Field(ge=0)
    tokens_used_today: int = Field(default=0, ge=0)
    requests_used_today: int = Field(default=0, ge=0)
    cooldown_until: datetime | None = None
    resets_at: datetime
    updated_at: datetime

    def usage_ratio(self) -> float:
        """Return consumed fraction of the daily budget, saturated at 1.0."""
        if self.daily_budget_tokens <= 0:
            return 1.0
        return min(1.0, self.tokens_used_today / self.daily_budget_tokens)

    def is_in_cooldown(self, now: datetime) -> bool:
        return self.cooldown_until is not None and self.cooldown_until > now


def _normalize_headers(headers: Mapping[str, str]) -> dict[str, str]:
    return {str(key).strip().lower(): str(value).strip() for key, value in headers.items()}


def _parse_non_negative_int(raw: str | None) -> int | None:
    if raw is None:
        return None
    try:
        value = int(raw)
    except ValueError:
        try:
            numeric = float(raw)
        except ValueError:
            return None
        if not math.isfinite(numeric) or not numeric.is_integer():
            return None
        value = int(numeric)
    return value if value >= 0 else None


def _parse_instant(raw: str | None, now: datetime) -> datetime | None:
    """Parse a duration, plain seconds, or Unix epoch into an absolute instant.

    Groq emits Go-style compound durations (``"2h15m4.5s"``). Other providers
    emit integer/float seconds, and some gateways emit Unix seconds or
    milliseconds. Malformed values are ignored rather than raising so one bad
    header cannot take down the router.
    """
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None

    compact = value.replace(" ", "")
    matches = list(_DURATION_PART.finditer(compact))
    if matches:
        if "".join(match.group(0) for match in matches) != compact:
            return None
        seconds = sum(
            float(match.group("value")) * _DURATION_MULTIPLIERS[match.group("unit")]
            for match in matches
        )
        return now + timedelta(seconds=seconds)

    try:
        numeric = float(value)
    except ValueError:
        return None
    if not math.isfinite(numeric) or numeric < 0:
        return None
    if numeric >= _EPOCH_MILLISECONDS_THRESHOLD:
        return datetime.fromtimestamp(numeric / 1_000.0, tz=UTC)
    if numeric >= _EPOCH_SECONDS_THRESHOLD:
        return datetime.fromtimestamp(numeric, tz=UTC)
    return now + timedelta(seconds=numeric)


def parse_rate_limit_headers(headers: Mapping[str, str], now: datetime) -> RateLimitUpdate:
    """Parse provider rate-limit headers case-insensitively and defensively."""
    normalized = _normalize_headers(headers)
    return RateLimitUpdate(
        remaining_tokens=_parse_non_negative_int(normalized.get("x-ratelimit-remaining-tokens")),
        remaining_requests=_parse_non_negative_int(
            normalized.get("x-ratelimit-remaining-requests")
        ),
        tokens_reset_at=_parse_instant(normalized.get("x-ratelimit-reset-tokens"), now),
        requests_reset_at=_parse_instant(normalized.get("x-ratelimit-reset-requests"), now),
        retry_after_at=_parse_instant(normalized.get("retry-after"), now),
    )


def default_daily_budget(settings: Settings, provider: LlmProvider) -> int:
    """Return the configured free-tier daily token budget for a provider."""
    match provider:
        case LlmProvider.GROQ:
            return settings.groq_daily_token_budget
        case LlmProvider.NVIDIA:
            return settings.nvidia_daily_token_budget
        case LlmProvider.GEMINI:
            return settings.gemini_daily_token_budget
        case LlmProvider.OPENROUTER:
            return settings.openrouter_daily_token_budget


class QuotaStore(Protocol):
    """Persistence boundary for quota buckets (memory in tests, Postgres in prod)."""

    async def get(
        self,
        provider: LlmProvider,
        model_tier: ModelTier,
    ) -> QuotaBucketState | None: ...

    async def upsert(self, bucket: QuotaBucketState) -> None: ...

    async def list_all(self) -> list[QuotaBucketState]: ...


class InMemoryQuotaStore:
    """Offline deterministic store used by unit tests and local dry runs."""

    def __init__(self, initial: Iterable[QuotaBucketState] = ()) -> None:
        self._lock = asyncio.Lock()
        self._buckets: dict[tuple[LlmProvider, ModelTier], QuotaBucketState] = {
            (bucket.provider, bucket.model_tier): bucket.model_copy(deep=True) for bucket in initial
        }

    async def get(
        self,
        provider: LlmProvider,
        model_tier: ModelTier,
    ) -> QuotaBucketState | None:
        async with self._lock:
            bucket = self._buckets.get((provider, model_tier))
            return None if bucket is None else bucket.model_copy(deep=True)

    async def upsert(self, bucket: QuotaBucketState) -> None:
        async with self._lock:
            self._buckets[(bucket.provider, bucket.model_tier)] = bucket.model_copy(deep=True)

    async def list_all(self) -> list[QuotaBucketState]:
        async with self._lock:
            return [bucket.model_copy(deep=True) for bucket in self._buckets.values()]


def _row_to_state(row: QuotaLedgerRow) -> QuotaBucketState:
    return QuotaBucketState(
        provider=LlmProvider(row.provider),
        model_tier=ModelTier(row.model_tier),
        daily_budget_tokens=row.daily_budget_tokens,
        tokens_used_today=row.tokens_used_today,
        requests_used_today=row.requests_used_today,
        cooldown_until=row.cooldown_until,
        resets_at=row.resets_at,
        updated_at=row.updated_at,
    )


def build_quota_upsert_statement(bucket: QuotaBucketState) -> Insert:
    """Build the atomic composite-key upsert used by :class:`PostgresQuotaStore`."""
    statement = insert(QuotaLedgerRow).values(
        provider=bucket.provider.value,
        model_tier=bucket.model_tier.value,
        daily_budget_tokens=bucket.daily_budget_tokens,
        tokens_used_today=bucket.tokens_used_today,
        requests_used_today=bucket.requests_used_today,
        cooldown_until=bucket.cooldown_until,
        resets_at=bucket.resets_at,
        updated_at=bucket.updated_at,
    )
    return statement.on_conflict_do_update(
        index_elements=[QuotaLedgerRow.provider, QuotaLedgerRow.model_tier],
        set_={
            "daily_budget_tokens": statement.excluded.daily_budget_tokens,
            "tokens_used_today": statement.excluded.tokens_used_today,
            "requests_used_today": statement.excluded.requests_used_today,
            "cooldown_until": statement.excluded.cooldown_until,
            "resets_at": statement.excluded.resets_at,
            "updated_at": statement.excluded.updated_at,
        },
    )


class PostgresQuotaStore:
    """SQLAlchemy-backed store writing the shared ``quota_ledger`` table."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(
        self,
        provider: LlmProvider,
        model_tier: ModelTier,
    ) -> QuotaBucketState | None:
        row = await self._session.get(
            QuotaLedgerRow,
            (provider.value, model_tier.value),
        )
        return None if row is None else _row_to_state(row)

    async def upsert(self, bucket: QuotaBucketState) -> None:
        await self._session.execute(build_quota_upsert_statement(bucket))

    async def list_all(self) -> list[QuotaBucketState]:
        result = await self._session.execute(select(QuotaLedgerRow))
        return [_row_to_state(row) for row in result.scalars().all()]


def _next_utc_midnight(now: datetime) -> datetime:
    following = now.astimezone(UTC) + timedelta(days=1)
    return following.replace(hour=0, minute=0, second=0, microsecond=0)


def _normalize_bucket(bucket: QuotaBucketState, now: datetime) -> QuotaBucketState:
    updates: dict[str, object] = {}
    if now >= bucket.resets_at:
        updates["tokens_used_today"] = 0
        updates["requests_used_today"] = 0
        updates["resets_at"] = _next_utc_midnight(now)
    if bucket.cooldown_until is not None and bucket.cooldown_until <= now:
        updates["cooldown_until"] = None
    if not updates:
        return bucket
    updates["updated_at"] = now
    return bucket.model_copy(update=updates)


class QuotaLedger:
    """Async 80/20 quota policy over any :class:`QuotaStore`."""

    def __init__(
        self,
        store: QuotaStore,
        settings: Settings,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._store = store
        self._settings = settings
        self._clock = clock or (lambda: datetime.now(UTC))

    @property
    def ceiling_ratio(self) -> float:
        return self._settings.quota_normal_ceiling_ratio

    def _resolve_now(self, now: datetime | None) -> datetime:
        return now if now is not None else self._clock()

    async def get_bucket(
        self,
        provider: LlmProvider,
        model_tier: ModelTier,
        *,
        now: datetime | None = None,
    ) -> QuotaBucketState:
        """Fetch a bucket, lazily creating it and applying rollover/cooldown expiry."""
        moment = self._resolve_now(now)
        bucket = await self._store.get(provider, model_tier)
        if bucket is None:
            created = QuotaBucketState(
                provider=provider,
                model_tier=model_tier,
                daily_budget_tokens=default_daily_budget(self._settings, provider),
                resets_at=_next_utc_midnight(moment),
                updated_at=moment,
            )
            await self._store.upsert(created)
            return created

        normalized = _normalize_bucket(bucket, moment)
        if normalized != bucket:
            await self._store.upsert(normalized)
        return normalized

    async def can_spend(
        self,
        provider: LlmProvider,
        model_tier: ModelTier,
        estimated_tokens: int,
        *,
        is_critical: bool = False,
        now: datetime | None = None,
    ) -> bool:
        """Return whether a request fits the normal ceiling or critical reserve."""
        moment = self._resolve_now(now)
        bucket = await self.get_bucket(provider, model_tier, now=moment)
        if bucket.is_in_cooldown(moment) or bucket.daily_budget_tokens <= 0:
            return False

        projected = bucket.tokens_used_today + max(0, estimated_tokens)
        ratio = projected / bucket.daily_budget_tokens
        ceiling = 1.0 if is_critical else self.ceiling_ratio
        return ratio <= ceiling + _FLOAT_TOLERANCE

    async def record_usage(
        self,
        provider: LlmProvider,
        model_tier: ModelTier,
        tokens_used: int,
        headers: Mapping[str, str] | None = None,
        *,
        now: datetime | None = None,
    ) -> QuotaBucketState:
        """Increment counters and honor reset headers from the response."""
        if tokens_used < 0:
            raise ValueError("tokens_used must be non-negative")
        moment = self._resolve_now(now)
        bucket = await self.get_bucket(provider, model_tier, now=moment)
        update = parse_rate_limit_headers(headers or {}, moment)

        cooldown_until = bucket.cooldown_until
        if update.remaining_tokens == 0 and update.tokens_reset_at is not None:
            cooldown_until = _later_instant(cooldown_until, update.tokens_reset_at)

        updated = bucket.model_copy(
            update={
                "tokens_used_today": bucket.tokens_used_today + tokens_used,
                "requests_used_today": bucket.requests_used_today + 1,
                "cooldown_until": cooldown_until,
                "updated_at": moment,
            }
        )
        await self._store.upsert(updated)
        return updated

    async def mark_cooldown(
        self,
        provider: LlmProvider,
        model_tier: ModelTier,
        cooldown_until: datetime | None = None,
        *,
        now: datetime | None = None,
    ) -> QuotaBucketState:
        """Put a provider bucket on cooldown, defaulting to 60 seconds on 429/503."""
        moment = self._resolve_now(now)
        bucket = await self.get_bucket(provider, model_tier, now=moment)
        target = cooldown_until or (moment + timedelta(seconds=_DEFAULT_COOLDOWN_SECONDS))
        merged = _later_instant(bucket.cooldown_until, target)
        updated = bucket.model_copy(update={"cooldown_until": merged, "updated_at": moment})
        await self._store.upsert(updated)
        return updated

    async def earliest_reset_at(self, now: datetime | None = None) -> datetime | None:
        """Return when the next blocked bucket becomes usable, or ``None``."""
        moment = self._resolve_now(now)
        buckets = [_normalize_bucket(bucket, moment) for bucket in await self._store.list_all()]
        candidates: list[datetime] = []
        for bucket in buckets:
            if bucket.cooldown_until is not None and bucket.cooldown_until > moment:
                candidates.append(bucket.cooldown_until)
            if (
                _is_normal_ceiling_blocked(
                    bucket,
                    self.ceiling_ratio,
                    estimated_tokens=1,
                )
                and bucket.resets_at > moment
            ):
                candidates.append(bucket.resets_at)
        return min(candidates) if candidates else None

    async def is_reserve_mode_active(
        self,
        task_tier: TaskTier,
        now: datetime | None = None,
    ) -> bool:
        """Return whether the critical-lane reserve is the only remaining quota."""
        moment = self._resolve_now(now)
        model_tier = _TASK_TIER_MODEL_TIERS.get(task_tier.value)
        if model_tier is None:
            return False

        buckets = [
            _normalize_bucket(bucket, moment)
            for bucket in await self._store.list_all()
            if bucket.model_tier is model_tier
        ]
        if not buckets:
            return False
        total_budget = sum(bucket.daily_budget_tokens for bucket in buckets)
        if total_budget <= 0:
            return True
        total_used = sum(bucket.tokens_used_today for bucket in buckets)
        return (total_used / total_budget) >= self.ceiling_ratio - _FLOAT_TOLERANCE


def _later_instant(current: datetime | None, candidate: datetime) -> datetime:
    if current is None or candidate > current:
        return candidate
    return current


def _is_normal_ceiling_blocked(
    bucket: QuotaBucketState,
    ceiling_ratio: float,
    *,
    estimated_tokens: int,
) -> bool:
    if bucket.daily_budget_tokens <= 0:
        return True
    projected = bucket.tokens_used_today + max(0, estimated_tokens)
    return (projected / bucket.daily_budget_tokens) > ceiling_ratio + _FLOAT_TOLERANCE

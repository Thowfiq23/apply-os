"""Per-ATS cooldown guard with deterministic jitter and 429 backoff.

Normal attempts receive a randomized cooldown (45-120 s for standard ATSs,
120-300 s for strict enterprise portals). Rate-limited attempts receive
exponential backoff capped at one hour, while an explicit ``Retry-After``
value is always honored when it is larger.
"""

from __future__ import annotations

import asyncio
import random
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Protocol

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from apply_os.db.models import AtsRateLimit
from apply_os.domain.models import (
    AtsProvider,
    AtsProviderValue,
    DatetimeValue,
    StrictModel,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.dialects.postgresql import Insert
    from sqlalchemy.ext.asyncio import AsyncSession

__all__ = [
    "AtsRateLimitGuard",
    "AtsRateLimitState",
    "AtsRateLimitStore",
    "InMemoryAtsRateLimitStore",
    "PostgresAtsRateLimitStore",
    "build_ats_rate_limit_upsert_statement",
    "compute_cooldown_seconds",
]

_STANDARD_JITTER = (45.0, 120.0)
_ENTERPRISE_JITTER = (120.0, 300.0)
_ENTERPRISE_PROVIDERS = frozenset(
    {
        AtsProvider.WORKDAY,
        AtsProvider.ICIMS,
        AtsProvider.SUCCESSFACTORS,
        AtsProvider.SMARTRECRUITERS,
        AtsProvider.ORACLE_HCM,
        AtsProvider.LINKEDIN,
    }
)
_BACKOFF_BASE_SECONDS = 180.0
_MAX_BACKOFF_SECONDS = 3600.0


class AtsRateLimitState(StrictModel):
    """Strict mirror of one ``ats_rate_limits`` row."""

    ats_provider: AtsProviderValue
    last_attempt_at: DatetimeValue | None = None
    cooldown_until: DatetimeValue | None = None
    consecutive_429s: int = Field(default=0, ge=0)


class AtsRateLimitStore(Protocol):
    """Persistence boundary for per-ATS cooldown state."""

    async def get_state(self, ats_provider: AtsProvider) -> AtsRateLimitState | None: ...

    async def upsert_state(self, state: AtsRateLimitState) -> AtsRateLimitState: ...

    async def active_cooldowns(self, now: datetime) -> dict[AtsProvider, datetime]: ...


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _jitter_bounds(
    ats_provider: AtsProvider,
    *,
    min_cooldown_seconds: float | None = None,
    max_cooldown_seconds: float | None = None,
) -> tuple[float, float]:
    enterprise = ats_provider in _ENTERPRISE_PROVIDERS
    base_low, base_high = _ENTERPRISE_JITTER if enterprise else _STANDARD_JITTER
    if min_cooldown_seconds is None and max_cooldown_seconds is None:
        return base_low, base_high
    low = float(min_cooldown_seconds) if min_cooldown_seconds is not None else base_low
    high = float(max_cooldown_seconds) if max_cooldown_seconds is not None else base_high
    if enterprise:
        low = max(base_low, low)
        high = max(base_high, high)
    if high < low:
        high = low
    return low, high


def compute_cooldown_seconds(
    ats_provider: AtsProvider,
    consecutive_429s: int,
    rng: random.Random | None = None,
    *,
    retry_after_seconds: float | None = None,
    min_cooldown_seconds: float | None = None,
    max_cooldown_seconds: float | None = None,
) -> float:
    """Return a deterministic cooldown for the given provider and failure count."""
    if consecutive_429s < 0:
        raise ValueError("consecutive_429s must be non-negative")

    generator = rng if rng is not None else random.Random()
    low, high = _jitter_bounds(
        ats_provider,
        min_cooldown_seconds=min_cooldown_seconds,
        max_cooldown_seconds=max_cooldown_seconds,
    )
    jitter = generator.uniform(low, high)

    if consecutive_429s == 0:
        if retry_after_seconds is None:
            return jitter
        return max(jitter, retry_after_seconds)

    exponential = (2.0**consecutive_429s) * _BACKOFF_BASE_SECONDS + jitter
    backoff = min(_MAX_BACKOFF_SECONDS, exponential)
    if retry_after_seconds is None:
        return backoff
    return max(backoff, retry_after_seconds)


class InMemoryAtsRateLimitStore:
    """Offline cooldown store for unit tests and local dry runs."""

    def __init__(self, initial: Sequence[AtsRateLimitState] = ()) -> None:
        self._lock = asyncio.Lock()
        self._states: dict[AtsProvider, AtsRateLimitState] = {
            state.ats_provider: state.model_copy(deep=True) for state in initial
        }

    async def get_state(self, ats_provider: AtsProvider) -> AtsRateLimitState | None:
        async with self._lock:
            state = self._states.get(ats_provider)
            return None if state is None else state.model_copy(deep=True)

    async def upsert_state(self, state: AtsRateLimitState) -> AtsRateLimitState:
        async with self._lock:
            self._states[state.ats_provider] = state.model_copy(deep=True)
            return state.model_copy(deep=True)

    async def active_cooldowns(self, now: datetime) -> dict[AtsProvider, datetime]:
        async with self._lock:
            return {
                provider: state.cooldown_until
                for provider, state in self._states.items()
                if state.cooldown_until is not None and _as_utc(state.cooldown_until) > _as_utc(now)
            }


def _row_to_state(row: AtsRateLimit) -> AtsRateLimitState:
    return AtsRateLimitState(
        ats_provider=AtsProvider(row.ats_provider),
        last_attempt_at=row.last_attempt_at,
        cooldown_until=row.cooldown_until,
        consecutive_429s=row.consecutive_429s,
    )


def build_ats_rate_limit_upsert_statement(state: AtsRateLimitState) -> Insert:
    """Build the atomic single-row upsert used by the Postgres store."""
    statement = pg_insert(AtsRateLimit).values(
        ats_provider=state.ats_provider.value,
        last_attempt_at=state.last_attempt_at,
        cooldown_until=state.cooldown_until,
        consecutive_429s=state.consecutive_429s,
    )
    return statement.on_conflict_do_update(
        index_elements=[AtsRateLimit.ats_provider],
        set_={
            "last_attempt_at": statement.excluded.last_attempt_at,
            "cooldown_until": statement.excluded.cooldown_until,
            "consecutive_429s": statement.excluded.consecutive_429s,
        },
    )


class PostgresAtsRateLimitStore:
    """Async SQLAlchemy store over ``ats_rate_limits``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_state(self, ats_provider: AtsProvider) -> AtsRateLimitState | None:
        row = await self._session.get(AtsRateLimit, ats_provider.value)
        return None if row is None else _row_to_state(row)

    async def upsert_state(self, state: AtsRateLimitState) -> AtsRateLimitState:
        await self._session.execute(build_ats_rate_limit_upsert_statement(state))
        await self._session.commit()
        return state

    async def active_cooldowns(self, now: datetime) -> dict[AtsProvider, datetime]:
        statement = select(AtsRateLimit).where(
            AtsRateLimit.cooldown_until.is_not(None),
            AtsRateLimit.cooldown_until > now,
        )
        result = await self._session.execute(statement)
        cooldowns: dict[AtsProvider, datetime] = {}
        for row in result.scalars().all():
            if row.cooldown_until is None:
                continue
            cooldowns[AtsProvider(row.ats_provider)] = row.cooldown_until
        return cooldowns


class AtsRateLimitGuard:
    """Apply per-provider cooldowns around every application attempt."""

    def __init__(
        self,
        store: AtsRateLimitStore,
        *,
        rng: random.Random | None = None,
        min_cooldown_seconds: float | None = None,
        max_cooldown_seconds: float | None = None,
    ) -> None:
        if min_cooldown_seconds is not None and min_cooldown_seconds < 0:
            raise ValueError("min_cooldown_seconds must be non-negative")
        if max_cooldown_seconds is not None and max_cooldown_seconds < 0:
            raise ValueError("max_cooldown_seconds must be non-negative")
        if (
            min_cooldown_seconds is not None
            and max_cooldown_seconds is not None
            and min_cooldown_seconds > max_cooldown_seconds
        ):
            raise ValueError("min_cooldown_seconds must not exceed max_cooldown_seconds")
        self._store = store
        self._rng = rng if rng is not None else random.Random()
        self._min_cooldown_seconds = min_cooldown_seconds
        self._max_cooldown_seconds = max_cooldown_seconds

    async def get_active_cooldowns(self, now: datetime) -> dict[AtsProvider, datetime]:
        return await self._store.active_cooldowns(now)

    async def record_attempt(
        self,
        ats_provider: AtsProvider,
        now: datetime,
        *,
        was_rate_limited: bool = False,
        retry_after_seconds: float | None = None,
    ) -> AtsRateLimitState:
        previous = await self._store.get_state(ats_provider)
        if was_rate_limited:
            consecutive_429s = (0 if previous is None else previous.consecutive_429s) + 1
        else:
            consecutive_429s = 0

        cooldown_seconds = compute_cooldown_seconds(
            ats_provider,
            consecutive_429s,
            self._rng,
            retry_after_seconds=retry_after_seconds,
            min_cooldown_seconds=self._min_cooldown_seconds,
            max_cooldown_seconds=self._max_cooldown_seconds,
        )
        state = AtsRateLimitState(
            ats_provider=ats_provider,
            last_attempt_at=now,
            cooldown_until=now + timedelta(seconds=cooldown_seconds),
            consecutive_429s=consecutive_429s,
        )
        return await self._store.upsert_state(state)

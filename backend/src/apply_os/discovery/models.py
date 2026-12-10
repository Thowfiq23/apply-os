"""Strict DTOs and typed failures for the discovery layer."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003  # Pydantic resolves this annotation at runtime

from pydantic import Field

from apply_os.domain.models import (
    ApplyErrorCode,
    ApplyErrorCodeValue,
    AtsProviderValue,
    StrictModel,
)

__all__ = [
    "DiscoveredJob",
    "DiscoveryRunSummary",
    "DiscoverySourceError",
    "FetcherError",
]


class DiscoveredJob(StrictModel):
    """Normalized job payload emitted by every discovery source."""

    source: str = Field(min_length=1)
    company: str = Field(min_length=1)
    title: str = Field(min_length=1)
    location: str | None = None
    is_remote: bool = False
    apply_url: str = Field(min_length=1)
    jd_text: str = ""
    posted_at: datetime | None = None
    apply_deadline: datetime | None = None
    ats_provider_override: AtsProviderValue | None = None


class DiscoverySourceError(StrictModel):
    """Per-source failure captured without aborting the discovery batch."""

    source: str = Field(min_length=1)
    target: str
    error_code: ApplyErrorCodeValue
    detail: str = Field(min_length=1)


class DiscoveryRunSummary(StrictModel):
    """Deterministic counters and isolated errors for one discovery run."""

    fetched_count: int = Field(ge=0)
    deduped_count: int = Field(ge=0)
    hard_rejected_count: int = Field(ge=0)
    queued_count: int = Field(ge=0)
    discovered_below_threshold_count: int = Field(ge=0)
    errors: list[DiscoverySourceError] = Field(default_factory=list)


class FetcherError(RuntimeError):
    """Typed network/payload failure raised by a discovery source."""

    def __init__(
        self,
        *,
        error_code: ApplyErrorCode,
        target: str,
        detail: str,
    ) -> None:
        self.error_code = error_code
        self.target = target
        self.detail = detail
        super().__init__(f"{error_code.value}: {detail} (target={target})")

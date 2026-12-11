"""Strict request and response contracts for the ApplyOS control plane.

Request models use ``extra="forbid"`` and strict scalar validation so malformed
operator input fails deterministically with a typed error envelope. Response
models deliberately reuse the canonical domain models instead of duplicating
persistence shapes.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, field_validator, model_validator

from apply_os.db.application_repo import (  # noqa: TC001  # Pydantic resolves this annotation at runtime
    ApplicationRunRecord,
)
from apply_os.domain.models import (
    DatetimeValue,
    DomainTagValue,
    ExperienceCategoryValue,
    JobRecordModel,
    JobStatusValue,
    LlmProvider,
    ModelTier,
    PreferencesJson,
    ProfileJson,
    ResumeTrackValue,
    RunMode,
    StrictModel,
    TrackScopeValue,
    UserVaultModel,
    UUIDValue,
)

__all__ = [
    "AgentControlRequest",
    "AgentControlResponse",
    "AgentStatusResponse",
    "ChunkCreateRequest",
    "ChunkUpdateRequest",
    "ConversionAnalyticsResponse",
    "ConversionStageCounts",
    "DeleteResponse",
    "DiscoveryRunRequest",
    "HitlEditedAnswer",
    "HitlResumeRequest",
    "JobDetailResponse",
    "JobPatchRequest",
    "ManualJobCreateRequest",
    "QAMemoryUpdateRequest",
    "QuotaSummaryItem",
    "ResumePreviewRequest",
    "VaultResponse",
    "VaultUpdateRequest",
]

_MetricValue = str | int | float | bool | None


def _coerce_run_mode(value: object) -> object:
    if isinstance(value, RunMode):
        return value
    if isinstance(value, str):
        return RunMode(value)
    return value


RunModeValue = Annotated[RunMode, BeforeValidator(_coerce_run_mode)]


class VaultUpdateRequest(StrictModel):
    """Partial vault update; omitted fields keep their persisted values."""

    full_name: str | None = None
    email: str | None = None
    phone: str | None = None
    location_city: str | None = None
    location_country: str | None = None
    profile_json: ProfileJson | None = None
    preferences_json: PreferencesJson | None = None
    base_typst_template: str | None = None


class VaultResponse(StrictModel):
    """Full validated vault plus the active experience-chunk count."""

    id: UUIDValue
    full_name: str
    email: str
    phone: str
    location_city: str
    location_country: str
    profile_json: ProfileJson
    preferences_json: PreferencesJson
    base_typst_template: str
    updated_at: DatetimeValue | None = None
    active_chunk_count: int = Field(ge=0)

    @classmethod
    def from_vault(cls, vault: UserVaultModel, *, active_chunk_count: int) -> VaultResponse:
        return cls(
            id=vault.id,
            full_name=vault.full_name,
            email=vault.email,
            phone=vault.phone,
            location_city=vault.location_city,
            location_country=vault.location_country,
            profile_json=vault.profile_json,
            preferences_json=vault.preferences_json,
            base_typst_template=vault.base_typst_template,
            updated_at=vault.updated_at,
            active_chunk_count=active_chunk_count,
        )


class ChunkCreateRequest(StrictModel):
    """Create one verified experience chunk and its local embedding."""

    category: ExperienceCategoryValue
    title: str = Field(min_length=1)
    content: str = Field(min_length=1)
    organization: str | None = None
    date_range: str | None = None
    tech_stack: list[str] = Field(default_factory=list)
    track_tags: list[ResumeTrackValue] = Field(default_factory=list)
    metrics_json: list[dict[str, _MetricValue]] = Field(default_factory=list)


class ChunkUpdateRequest(StrictModel):
    """Patch verified chunk fields and force an embedding recomputation."""

    category: ExperienceCategoryValue | None = None
    title: str | None = Field(default=None, min_length=1)
    content: str | None = Field(default=None, min_length=1)
    organization: str | None = None
    date_range: str | None = None
    tech_stack: list[str] | None = None
    track_tags: list[ResumeTrackValue] | None = None
    metrics_json: list[dict[str, _MetricValue]] | None = None


class DeleteResponse(StrictModel):
    """Outcome of a soft or hard delete request."""

    deleted: bool


class QAMemoryUpdateRequest(StrictModel):
    """Approve, edit, or re-scope one learned Q&A cache entry."""

    canonical_question: str | None = Field(default=None, min_length=1)
    answer_text: str | None = Field(default=None, min_length=1)
    question_category: str | None = Field(default=None, min_length=1)
    track_scope: TrackScopeValue | None = None
    approved_by_user: bool | None = None


class ResumePreviewRequest(StrictModel):
    """Compile one of the four track presets without launching a run."""

    resume_track: ResumeTrackValue
    jd_text: str | None = None


class DiscoveryRunRequest(StrictModel):
    """Explicit discovery trigger with optional source and query overrides."""

    sources: list[str] | None = None
    queries: list[str] | None = None


class ManualJobCreateRequest(StrictModel):
    """Operator-supplied job that bypasses the discovery fetchers."""

    apply_url: str = Field(min_length=1)
    company: str = Field(min_length=1)
    title: str = Field(min_length=1)
    jd_text: str = ""
    domain_tag: DomainTagValue | None = None
    apply_deadline: DatetimeValue | None = None
    is_starred: bool = False


class JobPatchRequest(StrictModel):
    """CRM-safe job mutations; pipeline statuses are intentionally excluded."""

    is_starred: bool | None = None
    apply_deadline: DatetimeValue | None = None
    domain_tag: DomainTagValue | None = None
    status: JobStatusValue | None = None


class JobDetailResponse(StrictModel):
    """Full CRM detail plus short-lived artifact links."""

    job: JobRecordModel
    application_logs: list[ApplicationRunRecord] = Field(default_factory=list)
    resume_pdf_url: str | None = None
    screenshot_url: str | None = None


class ConversionStageCounts(StrictModel):
    """Cumulative funnel counts for one grouping key."""

    applied: int = Field(default=0, ge=0)
    oa_received: int = Field(default=0, ge=0)
    interview: int = Field(default=0, ge=0)
    offer: int = Field(default=0, ge=0)

    def add_stage(self, stage: Literal["applied", "oa_received", "interview", "offer"]) -> None:
        if stage == "applied":
            self.applied += 1
        elif stage == "oa_received":
            self.oa_received += 1
        elif stage == "interview":
            self.interview += 1
        else:
            self.offer += 1


class ConversionAnalyticsResponse(StrictModel):
    """Funnel conversion grouped by resume track, domain, and ATS provider."""

    total: ConversionStageCounts
    by_resume_track: dict[str, ConversionStageCounts]
    by_domain_tag: dict[str, ConversionStageCounts]
    by_ats_provider: dict[str, ConversionStageCounts]


class QuotaSummaryItem(StrictModel):
    """One provider/tier bucket rendered for the agent status panel."""

    provider: LlmProvider
    model_tier: ModelTier
    daily_budget_tokens: int = Field(ge=0)
    tokens_used_today: int = Field(ge=0)
    used_ratio: float = Field(ge=0, le=1)
    reserve_mode_active: bool
    resets_at: DatetimeValue


class AgentStatusResponse(StrictModel):
    """Deterministic snapshot of scheduler, mode, quota, and submit counters."""

    scheduler_running: bool
    run_mode: RunMode
    active_job_id: UUIDValue | None = None
    quota_summary: list[QuotaSummaryItem] = Field(default_factory=list)
    daily_submits_used: int = Field(ge=0)
    daily_submits_cap: int = Field(ge=1)


class AgentControlRequest(StrictModel):
    """Start/pause the scheduler or switch the active run mode."""

    action: Literal["start", "pause", "set_mode"]
    run_mode: RunModeValue | None = None

    @model_validator(mode="after")
    def _set_mode_requires_run_mode(self) -> AgentControlRequest:
        if self.action == "set_mode" and self.run_mode is None:
            raise ValueError("run_mode is required when action is set_mode")
        return self


class AgentControlResponse(StrictModel):
    """Post-control scheduler and run-mode state."""

    scheduler_running: bool
    run_mode: RunMode


class HitlEditedAnswer(StrictModel):
    """One operator-edited free-text answer, optionally cached in Q&A memory."""

    field_id: str = Field(min_length=1)
    field_label: str | None = None
    answer: str = Field(min_length=1)
    save_to_qa_memory: bool = False
    track_scope: TrackScopeValue | None = None


class HitlResumeRequest(StrictModel):
    """Strict HITL reply matching the documented agent resume payload."""

    decision: Literal["approve", "edit", "abort"]
    otp_code: str | None = None
    captcha_solved: bool | None = None
    selected_major_option: str | None = None
    edited_answers: list[HitlEditedAnswer] = Field(default_factory=list)

    @field_validator("otp_code")
    @classmethod
    def _otp_shape(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.isdigit() or not 4 <= len(value) <= 10:
            raise ValueError("otp_code must be 4 to 10 digits")
        return value

    @field_validator("selected_major_option")
    @classmethod
    def _major_option_not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("selected_major_option must not be blank")
        return value

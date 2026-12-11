"""Pure domain enums and strict Pydantic v2 contracts.

This module is deliberately free of network, database, browser, filesystem, and
clock side effects so it can be imported and tested offline in milliseconds.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Self
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = [
    "ApplyErrorCode",
    "AtsProvider",
    "BrowserTier",
    "CodingProfile",
    "CriticReport",
    "CriticViolation",
    "DomainTag",
    "ExperienceCategory",
    "ExperienceChunkModel",
    "FormFieldSnapshot",
    "JobRecordModel",
    "JobStatus",
    "LlmProvider",
    "MajorDropdownPriority",
    "ModelTier",
    "PlannedFieldFill",
    "PreferencesJson",
    "ProfileJson",
    "ProfileLinks",
    "QAMemoryModel",
    "QATranscriptEntry",
    "ResumeTrack",
    "RunMode",
    "StrictModel",
    "TrackScope",
    "UserVaultModel",
]


class ApplyErrorCode(StrEnum):
    """Canonical typed failure taxonomy from docs/API_CONTRACTS.md."""

    HARD_FILTER_DISQUALIFIED = "HARD_FILTER_DISQUALIFIED"
    JOB_EXPIRED = "JOB_EXPIRED"
    QUOTA_ALL_PROVIDERS_EXHAUSTED = "QUOTA_ALL_PROVIDERS_EXHAUSTED"
    BROWSER_LIGHTPANDA_UNAVAILABLE = "BROWSER_LIGHTPANDA_UNAVAILABLE"
    ATS_IFRAME_ESCALATION_NEEDED = "ATS_IFRAME_ESCALATION_NEEDED"
    ATS_SELECTOR_DRIFT = "ATS_SELECTOR_DRIFT"
    MAJOR_DROPDOWN_HITL_REQUIRED = "MAJOR_DROPDOWN_HITL_REQUIRED"
    CAPTCHA_HITL_REQUIRED = "CAPTCHA_HITL_REQUIRED"
    OTP_HITL_REQUIRED = "OTP_HITL_REQUIRED"
    CRITIC_VALIDATION_FAILED = "CRITIC_VALIDATION_FAILED"
    LOW_CONFIDENCE_HITL_REQUIRED = "LOW_CONFIDENCE_HITL_REQUIRED"
    TYPST_COMPILE_ERROR = "TYPST_COMPILE_ERROR"
    NETWORK_TIMEOUT = "NETWORK_TIMEOUT"
    ATS_RATE_LIMITED = "ATS_RATE_LIMITED"


class DomainTag(StrEnum):
    SWE_BACKEND = "swe_backend"
    FULLSTACK = "fullstack"
    AI_ML_AGENTIC = "ai_ml_agentic"
    DATA_ENGINEERING = "data_engineering"
    SWE_GENERAL = "swe_general"


class ResumeTrack(StrEnum):
    SWE_BACKEND = "swe_backend"
    FULLSTACK = "fullstack"
    AI_ML_AGENTIC = "ai_ml_agentic"
    DATA_ENGINEERING = "data_engineering"


class AtsProvider(StrEnum):
    GREENHOUSE = "greenhouse"
    LEVER = "lever"
    ASHBY = "ashby"
    WORKDAY = "workday"
    ICIMS = "icims"
    SUCCESSFACTORS = "successfactors"
    SMARTRECRUITERS = "smartrecruiters"
    ORACLE_HCM = "oracle_hcm"
    LINKEDIN = "linkedin"
    OTHER = "other"


class RunMode(StrEnum):
    DRY_RUN = "DRY_RUN"
    CO_PILOT = "CO_PILOT"
    AUTO_SUBMIT = "AUTO_SUBMIT"


class BrowserTier(StrEnum):
    TIER_0_HTTP = "TIER_0_HTTP"
    TIER_1_LIGHTPANDA = "TIER_1_LIGHTPANDA"
    TIER_2_PATCHRIGHT = "TIER_2_PATCHRIGHT"


class JobStatus(StrEnum):
    DISCOVERED = "discovered"
    REJECTED_FILTER = "rejected_filter"
    QUEUED = "queued"
    RUNNING = "running"
    PAUSED_QUOTA = "paused_quota"
    NEEDS_HITL = "needs_hitl"
    HITL_PAUSED = "needs_hitl"  # alias for the persisted ``needs_hitl`` value
    NEEDS_MANUAL_FINISH = "needs_manual_finish"
    APPLIED = "applied"
    SUBMITTED = "applied"  # alias for the persisted ``applied`` value
    DRY_RUN_PASSED = "dry_run_passed"
    FAILED = "failed"
    EXPIRED = "expired"
    OA_RECEIVED = "oa_received"
    INTERVIEW = "interview"
    REJECTED_COMPANY = "rejected_company"
    OFFER = "offer"


class ExperienceCategory(StrEnum):
    PROJECT = "project"
    INTERNSHIP = "internship"
    WORK = "work"
    ACHIEVEMENT = "achievement"
    SKILL_STORY = "skill_story"
    CERTIFICATION = "certification"


class TrackScope(StrEnum):
    ALL = "all"
    SWE_BACKEND = "swe_backend"
    FULLSTACK = "fullstack"
    AI_ML_AGENTIC = "ai_ml_agentic"
    DATA_ENGINEERING = "data_engineering"


class LlmProvider(StrEnum):
    GROQ = "groq"
    NVIDIA = "nvidia"
    GEMINI = "gemini"
    OPENROUTER = "openrouter"


class ModelTier(StrEnum):
    SMALL = "small"
    LARGE = "large"
    VISION = "vision"


def _coerce_enum[EnumT: StrEnum](enum_type: type[EnumT]) -> Callable[[object], object]:
    """Allow canonical JSON string values while keeping strict scalar validation."""

    def _coerce(value: object) -> object:
        if isinstance(value, enum_type):
            return value
        if isinstance(value, str):
            return enum_type(value)
        return value

    return _coerce


def _coerce_uuid(value: object) -> object:
    if isinstance(value, str):
        return UUID(value)
    return value


def _coerce_datetime(value: object) -> object:
    if isinstance(value, str):
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    return value


ApplyErrorCodeValue = Annotated[ApplyErrorCode, BeforeValidator(_coerce_enum(ApplyErrorCode))]
DomainTagValue = Annotated[DomainTag, BeforeValidator(_coerce_enum(DomainTag))]
ResumeTrackValue = Annotated[ResumeTrack, BeforeValidator(_coerce_enum(ResumeTrack))]
AtsProviderValue = Annotated[AtsProvider, BeforeValidator(_coerce_enum(AtsProvider))]
JobStatusValue = Annotated[JobStatus, BeforeValidator(_coerce_enum(JobStatus))]
ExperienceCategoryValue = Annotated[
    ExperienceCategory, BeforeValidator(_coerce_enum(ExperienceCategory))
]
TrackScopeValue = Annotated[TrackScope, BeforeValidator(_coerce_enum(TrackScope))]
UUIDValue = Annotated[UUID, BeforeValidator(_coerce_uuid)]
DatetimeValue = Annotated[datetime, BeforeValidator(_coerce_datetime)]


class StrictModel(BaseModel):
    """Base contract: unknown keys are rejected and values are never coerced."""

    model_config = ConfigDict(extra="forbid", strict=True)


class ProfileLinks(StrictModel):
    github: str | None = None
    linkedin: str | None = None
    portfolio: str | None = None


class CodingProfile(StrictModel):
    platform: str
    handle: str
    rating: int | None = None
    badge: str | None = None
    solved_count: int | None = None


class MajorDropdownPriority(StrictModel):
    ai_data: list[str]
    cse_swe: list[str]

    @model_validator(mode="after")
    def _require_non_empty_lists(self) -> Self:
        if not self.ai_data:
            raise ValueError("major_dropdown_priority.ai_data must not be empty")
        if not self.cse_swe:
            raise ValueError("major_dropdown_priority.cse_swe must not be empty")
        return self


class ProfileJson(StrictModel):
    """Exact user_vault.profile_json contract from docs/SCHEMA.md."""

    degree_legal_title: str
    degree_level: str
    institution: str
    cgpa: float
    cgpa_scale: float
    expected_graduation_year: int
    is_current_student: bool
    available_for_full_time_now: bool
    notice_period_days: int
    requires_sponsorship: bool
    work_authorized_countries: list[str]
    links: ProfileLinks
    coding_profiles: list[CodingProfile]
    major_dropdown_priority: MajorDropdownPriority
    track_coursework: dict[ResumeTrackValue, list[str]]
    track_skill_order: dict[ResumeTrackValue, list[str]]
    skills_by_category: dict[str, list[str]]

    @field_validator("track_coursework", "track_skill_order")
    @classmethod
    def _require_all_tracks(
        cls, value: dict[ResumeTrack, list[str]]
    ) -> dict[ResumeTrack, list[str]]:
        missing = [track.value for track in ResumeTrack if track not in value]
        if missing:
            raise ValueError(f"track configuration missing ResumeTrack values: {missing}")
        return value


class PreferencesJson(StrictModel):
    """Exact user_vault.preferences_json contract from docs/SCHEMA.md."""

    target_domains: list[DomainTagValue]
    min_ctc_lpa: float = Field(ge=0)
    max_yoe_required: int = Field(ge=0)
    accepted_degree_patterns: list[str]
    rejected_degree_patterns: list[str]
    blocked_companies: list[str]
    preferred_locations: list[str]
    remote_ok: bool
    min_fit_score: float = Field(ge=0, le=100)


class UserVaultModel(StrictModel):
    id: UUIDValue = Field(default_factory=uuid4)
    full_name: str
    email: str
    phone: str
    location_city: str
    location_country: str
    profile_json: ProfileJson
    preferences_json: PreferencesJson
    base_typst_template: str
    updated_at: DatetimeValue | None = None


class ExperienceChunkModel(StrictModel):
    id: UUIDValue = Field(default_factory=uuid4)
    category: ExperienceCategoryValue
    title: str
    organization: str | None = None
    date_range: str | None = None
    tech_stack: list[str] = Field(default_factory=list)
    track_tags: list[ResumeTrackValue] = Field(default_factory=list)
    content: str
    metrics_json: list[dict[str, str | int | float | bool | None]] = Field(default_factory=list)
    embedding: list[float] = Field(default_factory=list)
    is_active: bool = True
    created_at: DatetimeValue | None = None
    updated_at: DatetimeValue | None = None


class QAMemoryModel(StrictModel):
    id: UUIDValue = Field(default_factory=uuid4)
    canonical_question: str
    answer_text: str
    question_category: str
    track_scope: TrackScopeValue = TrackScope.ALL
    cited_chunk_ids: list[UUIDValue] = Field(default_factory=list)
    usage_count: int = Field(default=1, ge=1)
    embedding: list[float] = Field(default_factory=list)
    approved_by_user: bool = True
    created_at: DatetimeValue | None = None
    updated_at: DatetimeValue | None = None


class JobRecordModel(StrictModel):
    id: UUIDValue = Field(default_factory=uuid4)
    external_hash: str
    source: str
    ats_provider: AtsProviderValue
    company: str
    title: str
    domain_tag: DomainTagValue
    location: str | None = None
    is_remote: bool = False
    apply_url: str
    jd_text: str
    jd_embedding: list[float] | None = None
    posted_at: DatetimeValue | None = None
    apply_deadline: DatetimeValue | None = None
    is_starred: bool = False
    hard_filter_passed: bool = False
    hard_filter_reason: str | None = None
    fit_score: float = Field(default=0.0, ge=0, le=100)
    estimated_tokens: int = Field(default=1500, ge=0)
    priority_score: float = Field(default=0.0, ge=0)
    status: JobStatusValue = JobStatus.DISCOVERED
    langgraph_thread_id: str | None = None
    last_error_code: ApplyErrorCodeValue | None = None
    last_error_detail: str | None = None
    attempt_count: int = Field(default=0, ge=0)
    created_at: DatetimeValue | None = None
    updated_at: DatetimeValue | None = None


class FormFieldSnapshot(StrictModel):
    field_id: str
    label: str
    field_type: str
    required: bool = False
    options: list[str] = Field(default_factory=list)
    current_value: str | None = None
    max_length: int | None = Field(default=None, ge=0)
    selector: str | None = None
    placeholder: str | None = None
    disabled: bool = False
    confidence: float | None = Field(default=None, ge=0, le=1)


class PlannedFieldFill(StrictModel):
    field_id: str
    value: str | bool | list[str]
    tier_used: int = Field(ge=0, le=2)
    confidence: float = Field(ge=0, le=1)
    requires_hitl: bool = False
    source: str | None = None


class QATranscriptEntry(StrictModel):
    field_label: str
    field_id: str | None = None
    tier_used: int = Field(ge=0, le=2)
    retrieved_chunk_ids: list[UUIDValue]
    answer: str
    confidence: float = Field(ge=0, le=1)
    cache_hit: bool = False


class CriticViolation(StrictModel):
    rule: str
    message: str
    code: ApplyErrorCodeValue = ApplyErrorCode.CRITIC_VALIDATION_FAILED
    field_label: str | None = None


class CriticReport(StrictModel):
    passed: bool
    violations: list[CriticViolation] = Field(default_factory=list)
    checked_at: DatetimeValue | None = None
    resume_track: ResumeTrackValue | None = None

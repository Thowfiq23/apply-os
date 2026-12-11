"""Strictly serializable state and boundary models for the application graph.

Every value placed in :class:`ApplicationState` is a JSON/msgpack primitive,
list, or string-keyed dict. Pydantic models are converted with
``model_dump(mode="json")`` before they cross a node boundary.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any, Self, TypedDict, cast
from uuid import UUID

from pydantic import Field, field_validator

from apply_os.browser.models import ControlType, DomSnapshot, PrunedField
from apply_os.domain.models import (
    ApplyErrorCodeValue,
    AtsProvider,
    CriticReport,
    DatetimeValue,
    DomainTag,
    FormFieldSnapshot,
    PlannedFieldFill,
    QATranscriptEntry,
    ResumeTrack,
    RunMode,
    StrictModel,
)

__all__ = [
    "ApplicationState",
    "ApplicationStateModel",
    "AuditEntry",
    "CreativeQuestion",
    "ObservedControl",
    "SerializedSnapshot",
    "new_application_state",
    "validate_application_state",
]

_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


class ObservedControl(StrictModel):
    """Msgpack-safe mirror of one pruned browser control."""

    field_id: str
    tag: str
    control_type: str
    label: str
    aria_label: str | None = None
    placeholder: str | None = None
    name: str | None = None
    required: bool = False
    maxlength: int | None = Field(default=None, ge=0)
    current_value: str | None = None
    options: list[str] = Field(default_factory=list)
    is_resume_upload: bool = False
    is_submit_button: bool = False
    checked: bool = False

    @field_validator("control_type")
    @classmethod
    def _known_control_type(cls, value: str) -> str:
        ControlType(value)
        return value

    @classmethod
    def from_pruned(cls, field: PrunedField) -> Self:
        return cls(
            field_id=field.field_id,
            tag=field.tag,
            control_type=field.control_type.value,
            label=field.label,
            aria_label=field.aria_label,
            placeholder=field.placeholder,
            name=field.name,
            required=field.required,
            maxlength=field.maxlength,
            current_value=field.current_value,
            options=list(field.options),
            is_resume_upload=field.is_resume_upload,
            is_submit_button=field.is_submit_button,
            checked=field.checked,
        )

    def to_form_field(self) -> FormFieldSnapshot:
        return FormFieldSnapshot(
            field_id=self.field_id,
            label=self.label,
            field_type=self.control_type,
            required=self.required,
            options=list(self.options),
            current_value=self.current_value,
            max_length=self.maxlength,
            selector=self.field_id,
            placeholder=self.placeholder,
            disabled=False,
        )

    def to_pruned(self) -> PrunedField:
        return PrunedField(
            field_id=self.field_id,
            tag=self.tag,
            control_type=ControlType(self.control_type),
            label=self.label,
            aria_label=self.aria_label,
            placeholder=self.placeholder,
            name=self.name,
            required=self.required,
            maxlength=self.maxlength,
            current_value=self.current_value,
            options=list(self.options),
            is_resume_upload=self.is_resume_upload,
            is_submit_button=self.is_submit_button,
            checked=self.checked,
        )


class SerializedSnapshot(StrictModel):
    """Msgpack-safe mirror of :class:`DomSnapshot`."""

    url: str
    page_title: str
    tier_used: str
    fields: list[ObservedControl]
    dom_state_hash: str
    has_captcha: bool = False
    has_otp_prompt: bool = False
    step_indicator: str | None = None

    @classmethod
    def from_snapshot(cls, snapshot: DomSnapshot) -> Self:
        return cls(
            url=snapshot.url,
            page_title=snapshot.page_title,
            tier_used=snapshot.tier_used.value,
            fields=[ObservedControl.from_pruned(field) for field in snapshot.fields],
            dom_state_hash=snapshot.dom_state_hash,
            has_captcha=snapshot.has_captcha,
            has_otp_prompt=snapshot.has_otp_prompt,
            step_indicator=snapshot.step_indicator,
        )


class CreativeQuestion(StrictModel):
    """One unresolved open-ended question passed to the Tier-2 writer."""

    field_id: str
    label: str
    control_type: str
    options: list[str] = Field(default_factory=list)
    max_length: int | None = Field(default=None, ge=0)
    placeholder: str | None = None


class AuditEntry(StrictModel):
    """Sanitized transition record with no secret or raw PII values."""

    node: str
    at: str
    detail: dict[str, str | int | float | bool | None] = Field(default_factory=dict)


class ApplicationStateModel(StrictModel):
    """Strict validator for the raw msgpack-safe graph state."""

    run_id: str = Field(min_length=1)
    job_id: str = Field(min_length=1)
    thread_id: str = Field(min_length=1)
    run_mode: str = RunMode.DRY_RUN.value
    ats_provider: str = AtsProvider.OTHER.value
    apply_url: str = Field(min_length=1)
    jd_text: str = ""
    domain_tag: str = DomainTag.SWE_GENERAL.value
    apply_deadline: DatetimeValue | None = None
    resume_track: str = ResumeTrack.SWE_BACKEND.value
    resume_path: str = ""
    resume_variant_hash: str = ""
    resume_text: str = ""
    selected_chunk_ids: list[str] = Field(default_factory=list)
    positioning_hint: str | None = None
    emergency_deterministic: bool = False
    step_count: int = Field(default=0, ge=0)
    last_dom_hash: str = ""
    dom_hash_repeats: int = Field(default=0, ge=0)
    observed_fields: list[ObservedControl] = Field(default_factory=list)
    planned_fills: list[PlannedFieldFill] = Field(default_factory=list)
    qa_transcript: list[QATranscriptEntry] = Field(default_factory=list)
    creative_questions: list[CreativeQuestion] = Field(default_factory=list)
    critic_report: CriticReport | None = None
    total_tokens_used: int = Field(default=0, ge=0)
    llm_calls: int = Field(default=0, ge=0)
    qa_cache_hits: int = Field(default=0, ge=0)
    hitl_reason: str | None = None
    hitl_blockers: list[str] = Field(default_factory=list)
    cleared_challenges: list[str] = Field(default_factory=list)
    human_owned_field_ids: list[str] = Field(default_factory=list)
    major_overrides: dict[str, str] = Field(default_factory=dict)
    error_code: ApplyErrorCodeValue | None = None
    submitted: bool = False
    dry_run_completed: bool = False
    quota_paused: bool = False
    needs_loop: bool = False
    applied_field_ids: list[str] = Field(default_factory=list)
    final_snapshot: SerializedSnapshot | None = None
    screenshot_webp_b64: str | None = None
    audit: list[AuditEntry] = Field(default_factory=list)
    completed: bool = False

    @field_validator("run_mode")
    @classmethod
    def _known_run_mode(cls, value: str) -> str:
        RunMode(value)
        return value

    @field_validator("ats_provider")
    @classmethod
    def _known_ats_provider(cls, value: str) -> str:
        AtsProvider(value)
        return value

    @field_validator("domain_tag")
    @classmethod
    def _known_domain_tag(cls, value: str) -> str:
        DomainTag(value)
        return value

    @field_validator("resume_track")
    @classmethod
    def _known_resume_track(cls, value: str) -> str:
        ResumeTrack(value)
        return value

    @field_validator("resume_variant_hash")
    @classmethod
    def _valid_hash(cls, value: str) -> str:
        if value and _HASH_RE.fullmatch(value) is None:
            raise ValueError("resume_variant_hash must be a lowercase sha256 hex digest")
        return value

    @field_validator("selected_chunk_ids")
    @classmethod
    def _valid_chunk_ids(cls, value: list[str]) -> list[str]:
        for chunk_id in value:
            UUID(chunk_id)
        return value


class ApplicationState(TypedDict, total=False):
    """Raw LangGraph state. Only JSON/msgpack primitives cross node boundaries."""

    run_id: str
    job_id: str
    thread_id: str
    run_mode: str
    ats_provider: str
    apply_url: str
    jd_text: str
    domain_tag: str
    apply_deadline: str | None
    resume_track: str
    resume_path: str
    resume_variant_hash: str
    resume_text: str
    selected_chunk_ids: list[str]
    positioning_hint: str | None
    emergency_deterministic: bool
    step_count: int
    last_dom_hash: str
    dom_hash_repeats: int
    observed_fields: list[dict[str, Any]]
    planned_fills: list[dict[str, Any]]
    qa_transcript: list[dict[str, Any]]
    creative_questions: list[dict[str, Any]]
    critic_report: dict[str, Any] | None
    total_tokens_used: int
    llm_calls: int
    qa_cache_hits: int
    hitl_reason: str | None
    hitl_blockers: list[str]
    cleared_challenges: list[str]
    human_owned_field_ids: list[str]
    major_overrides: dict[str, str]
    error_code: str | None
    submitted: bool
    dry_run_completed: bool
    quota_paused: bool
    needs_loop: bool
    applied_field_ids: list[str]
    final_snapshot: dict[str, Any] | None
    screenshot_webp_b64: str | None
    audit: list[dict[str, Any]]
    completed: bool


_DOMAIN_RESUME_TRACK: dict[DomainTag, ResumeTrack] = {
    DomainTag.SWE_BACKEND: ResumeTrack.SWE_BACKEND,
    DomainTag.FULLSTACK: ResumeTrack.FULLSTACK,
    DomainTag.AI_ML_AGENTIC: ResumeTrack.AI_ML_AGENTIC,
    DomainTag.DATA_ENGINEERING: ResumeTrack.DATA_ENGINEERING,
    DomainTag.SWE_GENERAL: ResumeTrack.SWE_BACKEND,
}


def new_application_state(
    *,
    run_id: str,
    job_id: str,
    thread_id: str,
    run_mode: RunMode,
    ats_provider: AtsProvider,
    apply_url: str,
    domain_tag: DomainTag,
    apply_deadline: datetime | None = None,
    resume_track: ResumeTrack | None = None,
    jd_text: str = "",
) -> ApplicationState:
    """Build a validated, fully serializable initial state."""
    deadline: datetime | None = None
    if apply_deadline is not None:
        deadline = (
            apply_deadline.replace(tzinfo=UTC)
            if apply_deadline.tzinfo is None
            else apply_deadline.astimezone(UTC)
        )

    track = resume_track if resume_track is not None else _DOMAIN_RESUME_TRACK[domain_tag]
    validated = ApplicationStateModel(
        run_id=run_id,
        job_id=job_id,
        thread_id=thread_id,
        run_mode=run_mode.value,
        ats_provider=ats_provider.value,
        apply_url=apply_url,
        jd_text=jd_text,
        domain_tag=domain_tag.value,
        apply_deadline=deadline,
        resume_track=track.value,
    )
    return cast("ApplicationState", validated.model_dump(mode="json"))


def validate_application_state(state: dict[str, Any]) -> ApplicationState:
    """Normalize a raw checkpoint payload and reject anything non-serializable."""
    validated = ApplicationStateModel.model_validate(state)
    return cast("ApplicationState", validated.model_dump(mode="json"))

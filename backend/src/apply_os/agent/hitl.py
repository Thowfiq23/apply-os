"""Strict human-in-the-loop contracts shared by the graph and orchestration layer.

Interrupt payloads are validated as msgpack/JSON primitives before any consumer
touches them. Resume values are rebuilt from allowlisted fields so secrets and
raw PII never leak through logs or checkpoint payloads.
"""

from __future__ import annotations

import math
from enum import StrEnum
from typing import TYPE_CHECKING, Annotated, Any, Self

from pydantic import BeforeValidator, ConfigDict, Field, field_validator, model_validator

from apply_os.domain.models import ApplyErrorCode, JobStatus, StrictModel

if TYPE_CHECKING:
    from collections.abc import Mapping

__all__ = [
    "HitlReason",
    "HitlRequest",
    "HitlResolution",
    "ensure_primitive_payload",
    "pause_error_code",
    "pause_status",
]


class HitlReason(StrEnum):
    """Canonical human-in-the-loop reasons emitted by ``interrupt``."""

    CO_PILOT_SUBMIT_APPROVAL = "CO_PILOT_SUBMIT_APPROVAL"
    CAPTCHA = ApplyErrorCode.CAPTCHA_HITL_REQUIRED.value
    OTP = ApplyErrorCode.OTP_HITL_REQUIRED.value
    MAJOR_DROPDOWN_HITL_REQUIRED = ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED.value
    LOW_CONFIDENCE_REVIEW = "LOW_CONFIDENCE_REVIEW"
    QUOTA_EXHAUSTED_MANUAL_FINISH = "QUOTA_EXHAUSTED_MANUAL_FINISH"


def _coerce_reason(value: object) -> object:
    if isinstance(value, HitlReason):
        return value
    if isinstance(value, str):
        return HitlReason(value)
    return value


HitlReasonValue = Annotated[HitlReason, BeforeValidator(_coerce_reason)]


def _assert_primitive(value: object, *, path: str) -> None:
    if value is None or isinstance(value, (bool, int, str)):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise TypeError(f"{path} contains a non-finite float")
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _assert_primitive(item, path=f"{path}[{index}]")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"{path} contains a non-string dict key")
            _assert_primitive(item, path=f"{path}.{key}")
        return
    raise TypeError(f"{path} contains a non-primitive value: {type(value).__name__}")


def ensure_primitive_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Return a shallow copy after proving every value is JSON/msgpack safe."""
    data = dict(payload)
    _assert_primitive(data, path="payload")
    return data


class HitlRequest(StrictModel):
    """Sanitized interrupt payload consumed by the orchestration service."""

    model_config = ConfigDict(extra="allow", strict=True)

    reason: HitlReasonValue
    run_id: str = Field(min_length=1)
    job_id: str = Field(min_length=1)
    field_id: str | None = None
    field_label: str | None = None
    field_labels: list[str] = Field(default_factory=list)
    options: list[str] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)
    step_count: int | None = Field(default=None, ge=0)
    critic_passed: bool | None = None
    resume_variant_hash: str | None = None
    challenge: str | None = None
    url: str | None = None
    step_indicator: str | None = None
    message: str | None = None
    detail: str | None = None
    violations: list[dict[str, Any]] = Field(default_factory=list)

    @classmethod
    def from_interrupt(cls, payload: Mapping[str, Any]) -> Self:
        return cls.model_validate(ensure_primitive_payload(payload))


class HitlResolution(StrictModel):
    """Typed operator reply converted into a ``Command(resume=...)`` value."""

    reason: HitlReasonValue
    approved: bool = False
    completed: bool = False
    field_id: str | None = None
    option: str | None = None
    otp_code: str | None = None
    answers: dict[str, str] = Field(default_factory=dict)

    @field_validator("otp_code")
    @classmethod
    def _otp_shape(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if not value.isdigit() or not 4 <= len(value) <= 10:
            raise ValueError("otp_code must be 4 to 10 digits")
        return value

    @field_validator("answers")
    @classmethod
    def _answer_text_must_not_be_blank(cls, value: dict[str, str]) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for question, answer in value.items():
            if not question.strip():
                raise ValueError("answer question keys must not be blank")
            if not answer.strip():
                raise ValueError("answer values must not be blank")
            cleaned[question.strip()] = answer.strip()
        return cleaned

    @model_validator(mode="after")
    def _major_requires_option(self) -> Self:
        if self.reason is HitlReason.MAJOR_DROPDOWN_HITL_REQUIRED and not (
            self.option is not None and self.option.strip()
        ):
            raise ValueError("major dropdown resolutions require a non-empty option")
        return self

    def to_resume_value(self) -> dict[str, Any]:
        """Return only the allowlisted primitive fields for this reason."""
        if self.reason is HitlReason.CO_PILOT_SUBMIT_APPROVAL:
            return {"approved": self.approved}
        if self.reason in {HitlReason.CAPTCHA, HitlReason.OTP}:
            value: dict[str, Any] = {"completed": self.completed}
            if self.reason is HitlReason.OTP and self.otp_code is not None:
                value["otp_code"] = self.otp_code
            return value
        if self.reason is HitlReason.MAJOR_DROPDOWN_HITL_REQUIRED:
            return {
                "field_id": self.field_id or "",
                "option": self.option or "",
            }
        if self.reason is HitlReason.LOW_CONFIDENCE_REVIEW:
            return {
                "approved": self.approved,
                "answers": dict(self.answers),
            }
        return {"answers": dict(self.answers)}


def pause_status(reason: HitlReason) -> JobStatus:
    """Map an interrupt reason to the durable queue status."""
    if reason is HitlReason.QUOTA_EXHAUSTED_MANUAL_FINISH:
        return JobStatus.NEEDS_MANUAL_FINISH
    return JobStatus.NEEDS_HITL


def pause_error_code(reason: HitlReason) -> ApplyErrorCode | None:
    """Map an interrupt reason to the canonical job error code."""
    mapping: dict[HitlReason, ApplyErrorCode | None] = {
        HitlReason.CO_PILOT_SUBMIT_APPROVAL: None,
        HitlReason.CAPTCHA: ApplyErrorCode.CAPTCHA_HITL_REQUIRED,
        HitlReason.OTP: ApplyErrorCode.OTP_HITL_REQUIRED,
        HitlReason.MAJOR_DROPDOWN_HITL_REQUIRED: ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED,
        HitlReason.LOW_CONFIDENCE_REVIEW: ApplyErrorCode.LOW_CONFIDENCE_HITL_REQUIRED,
        HitlReason.QUOTA_EXHAUSTED_MANUAL_FINISH: ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED,
    }
    return mapping[reason]

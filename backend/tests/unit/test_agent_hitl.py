"""Offline tests for strict, PII-safe HITL contracts."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from apply_os.agent import HitlReason, HitlRequest, HitlResolution
from apply_os.agent.hitl import ensure_primitive_payload, pause_error_code, pause_status
from apply_os.domain.models import ApplyErrorCode, JobStatus


@pytest.mark.parametrize(
    ("reason", "expected_status", "expected_error"),
    [
        (
            HitlReason.CO_PILOT_SUBMIT_APPROVAL,
            JobStatus.NEEDS_HITL,
            None,
        ),
        (
            HitlReason.CAPTCHA,
            JobStatus.NEEDS_HITL,
            ApplyErrorCode.CAPTCHA_HITL_REQUIRED,
        ),
        (
            HitlReason.OTP,
            JobStatus.NEEDS_HITL,
            ApplyErrorCode.OTP_HITL_REQUIRED,
        ),
        (
            HitlReason.MAJOR_DROPDOWN_HITL_REQUIRED,
            JobStatus.NEEDS_HITL,
            ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED,
        ),
        (
            HitlReason.LOW_CONFIDENCE_REVIEW,
            JobStatus.NEEDS_HITL,
            ApplyErrorCode.LOW_CONFIDENCE_HITL_REQUIRED,
        ),
        (
            HitlReason.QUOTA_EXHAUSTED_MANUAL_FINISH,
            JobStatus.NEEDS_MANUAL_FINISH,
            ApplyErrorCode.QUOTA_ALL_PROVIDERS_EXHAUSTED,
        ),
    ],
)
def test_pause_mapping_is_deterministic(
    reason: HitlReason,
    expected_status: JobStatus,
    expected_error: ApplyErrorCode | None,
) -> None:
    assert pause_status(reason) is expected_status
    assert pause_error_code(reason) is expected_error


def test_copilot_request_parses_without_pii_and_is_json_safe() -> None:
    payload = {
        "reason": "CO_PILOT_SUBMIT_APPROVAL",
        "run_id": "run-1",
        "job_id": "job-1",
        "field_id": "#submit_application",
        "field_label": "Submit Application",
        "critic_passed": True,
        "resume_variant_hash": "a" * 64,
        "step_count": 4,
    }

    request = HitlRequest.from_interrupt(payload)

    assert request.reason is HitlReason.CO_PILOT_SUBMIT_APPROVAL
    assert request.field_id == "#submit_application"
    assert request.step_count == 4
    assert json.loads(json.dumps(request.model_dump(mode="json"))) == request.model_dump(
        mode="json"
    )
    rendered = json.dumps(request.model_dump(mode="json"))
    assert "thowfiq@example.com" not in rendered
    assert "+919876543210" not in rendered


def test_primitive_payload_guard_rejects_bytes_and_non_string_keys() -> None:
    with pytest.raises(TypeError):
        ensure_primitive_payload({"reason": "OTP", "raw_email": b"secret"})

    with pytest.raises(TypeError):
        ensure_primitive_payload({"reason": "OTP", 7: "bad-key"})

    with pytest.raises(TypeError):
        HitlRequest.from_interrupt({"reason": "OTP", "run_id": "r", "job_id": "j", "x": {1: 2}})


def test_request_rejects_unknown_reason_and_missing_ids() -> None:
    with pytest.raises(ValidationError):
        HitlRequest.from_interrupt({"reason": "NOT_A_REASON", "run_id": "run-1", "job_id": "job-1"})

    with pytest.raises(ValidationError):
        HitlRequest.from_interrupt({"reason": "OTP", "run_id": "", "job_id": "job-1"})


@pytest.mark.parametrize(
    ("resolution", "expected"),
    [
        (
            HitlResolution(reason=HitlReason.CO_PILOT_SUBMIT_APPROVAL, approved=True),
            {"approved": True},
        ),
        (HitlResolution(reason=HitlReason.CAPTCHA, completed=True), {"completed": True}),
        (HitlResolution(reason=HitlReason.OTP, completed=False), {"completed": False}),
        (
            HitlResolution(reason=HitlReason.OTP, completed=True, otp_code="123456"),
            {"completed": True, "otp_code": "123456"},
        ),
        (
            HitlResolution(
                reason=HitlReason.MAJOR_DROPDOWN_HITL_REQUIRED,
                field_id="#major",
                option="Artificial Intelligence and Data Science",
            ),
            {
                "field_id": "#major",
                "option": "Artificial Intelligence and Data Science",
            },
        ),
        (
            HitlResolution(
                reason=HitlReason.LOW_CONFIDENCE_REVIEW,
                answers={"Why do you want to join?": "I build grounded systems."},
            ),
            {
                "approved": False,
                "answers": {"Why do you want to join?": "I build grounded systems."},
            },
        ),
        (
            HitlResolution(
                reason=HitlReason.QUOTA_EXHAUSTED_MANUAL_FINISH,
                answers={"Why do you want to join?": "Manual grounded answer."},
            ),
            {"answers": {"Why do you want to join?": "Manual grounded answer."}},
        ),
    ],
)
def test_resolution_builds_primitive_resume_value(
    resolution: HitlResolution,
    expected: dict[str, object],
) -> None:
    value = resolution.to_resume_value()
    assert value == expected
    ensure_primitive_payload(value)
    assert json.loads(json.dumps(value)) == value


def test_major_resolution_requires_option_and_answers_must_have_text() -> None:
    with pytest.raises(ValidationError):
        HitlResolution(reason=HitlReason.MAJOR_DROPDOWN_HITL_REQUIRED, field_id="#major")

    with pytest.raises(ValidationError):
        HitlResolution(
            reason=HitlReason.QUOTA_EXHAUSTED_MANUAL_FINISH,
            answers={"Why do you want to join?": "   "},
        )


def test_otp_resolution_rejects_malformed_codes() -> None:
    with pytest.raises(ValidationError):
        HitlResolution(reason=HitlReason.OTP, completed=True, otp_code="12ab")

    with pytest.raises(ValidationError):
        HitlResolution(reason=HitlReason.OTP, completed=True, otp_code="123")

    with pytest.raises(ValidationError):
        HitlResolution(reason=HitlReason.OTP, completed=True, otp_code="12345678901")


def test_resolution_accepts_canonical_reason_strings() -> None:
    resolution = HitlResolution.model_validate(
        {
            "reason": "CO_PILOT_SUBMIT_APPROVAL",
            "approved": False,
            "answers": {},
        }
    )

    assert resolution.reason is HitlReason.CO_PILOT_SUBMIT_APPROVAL
    assert resolution.to_resume_value() == {"approved": False}

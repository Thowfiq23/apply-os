"""Offline unit tests for the deterministic pre-submit safety critic."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from apply_os.domain.models import (
    ApplyErrorCode,
    CriticReport,
    DomainTag,
    FormFieldSnapshot,
    PlannedFieldFill,
    QATranscriptEntry,
    ResumeTrack,
)
from apply_os.domain.safety_critic import DeterministicSafetyCritic
from tests.unit.domain_factories import make_field, make_profile, make_vault

_LEGAL_TITLE = "B.Tech in Artificial Intelligence and Data Science"
_GROUNDED_ID = UUID("11111111-1111-1111-1111-111111111111")
_UNGROUNDED_ID = UUID("22222222-2222-2222-2222-222222222222")


def _fill(field_id: str, value: object, confidence: float = 1.0) -> PlannedFieldFill:
    return PlannedFieldFill(
        field_id=field_id,
        value=value,  # type: ignore[arg-type]
        tier_used=0,
        confidence=confidence,
    )


def _validate(
    fields: list[FormFieldSnapshot],
    fills: list[PlannedFieldFill],
    **kwargs: object,
) -> CriticReport:
    options: dict[str, object] = {
        "resume_text": f"Degree: {_LEGAL_TITLE}",
        "domain_tag": DomainTag.SWE_BACKEND,
    }
    options.update(kwargs)
    return DeterministicSafetyCritic.validate(
        make_vault(),
        fields,
        fills,
        **options,  # type: ignore[arg-type]
    )


def _violation_codes(report: CriticReport) -> set[ApplyErrorCode]:
    return {violation.code for violation in report.violations}


@pytest.mark.unit
def test_missing_or_empty_required_fields_are_flagged() -> None:
    fields = [
        make_field("Email", field_id="email", required=True),
        make_field("Cover Letter", field_id="cover", required=True, field_type="textarea"),
        make_field("Optional Note", field_id="note"),
    ]
    fills = [_fill("cover", "")]

    report = _validate(fields, fills)

    assert report.passed is False
    assert [v.field_label for v in report.violations] == ["Email", "Cover Letter"]
    assert all(v.code is ApplyErrorCode.CRITIC_VALIDATION_FAILED for v in report.violations)


@pytest.mark.unit
def test_prefilled_required_field_counts_as_non_empty() -> None:
    fields = [
        make_field(
            "Email",
            field_id="email",
            required=True,
            current_value="ada@example.com",
        )
    ]

    report = _validate(fields, [])

    assert report.passed is True


@pytest.mark.unit
def test_character_and_word_limits_are_enforced() -> None:
    fields = [
        make_field("Email", field_id="email", required=True, max_length=5),
        make_field(
            "Why do you want this role? (max 4 words)",
            field_id="why",
            required=True,
            field_type="textarea",
        ),
    ]
    fills = [_fill("email", "ada@example.com"), _fill("why", "I love this role deeply")]

    report = _validate(fields, fills)

    assert report.passed is False
    assert {v.field_label for v in report.violations} == {
        "Email",
        "Why do you want this role? (max 4 words)",
    }


@pytest.mark.unit
def test_identity_and_logistics_answers_must_match_vault_verbatim() -> None:
    fields = [
        make_field("Email", field_id="email"),
        make_field("Phone Number", field_id="phone", field_type="tel"),
        make_field("CGPA", field_id="cgpa"),
        make_field("Expected Graduation Year", field_id="grad"),
        make_field("Will you require sponsorship?", field_id="sponsorship", field_type="select"),
        make_field("LinkedIn Profile URL", field_id="linkedin"),
    ]
    fills = [
        _fill("email", "wrong@example.com"),
        _fill("phone", "+91 11111 11111"),
        _fill("cgpa", "7.5"),
        _fill("grad", "2026"),
        _fill("sponsorship", "Yes"),
        _fill("linkedin", "https://linkedin.com/in/someone-else"),
    ]

    report = _validate(fields, fills)

    assert report.passed is False
    assert {v.field_label for v in report.violations} == {
        "Email",
        "Phone Number",
        "CGPA",
        "Expected Graduation Year",
        "Will you require sponsorship?",
        "LinkedIn Profile URL",
    }
    assert all(v.code is ApplyErrorCode.CRITIC_VALIDATION_FAILED for v in report.violations)


@pytest.mark.unit
def test_correct_identity_and_logistics_answers_pass() -> None:
    fields = [
        make_field("Email", field_id="email"),
        make_field("Phone Number", field_id="phone"),
        make_field("CGPA", field_id="cgpa"),
        make_field("Expected Graduation", field_id="grad"),
        make_field("Will you require sponsorship?", field_id="sponsorship"),
        make_field("GitHub", field_id="github"),
    ]
    fills = [
        _fill("email", "ada@example.com"),
        _fill("phone", "+91 99999 00000"),
        _fill("cgpa", "8.5"),
        _fill("grad", "2027"),
        _fill("sponsorship", "No"),
        _fill("github", "https://github.com/example"),
    ]

    report = _validate(fields, fills)

    assert report.passed is True
    assert report.resume_track is None


@pytest.mark.unit
def test_student_and_full_time_true_true_are_not_treated_as_contradictory() -> None:
    fields = [
        make_field("Are you currently pursuing a degree?", field_id="student"),
        make_field(
            "Are you available for immediate full-time employment?",
            field_id="full_time",
        ),
    ]

    report = _validate(fields, [_fill("student", "Yes"), _fill("full_time", "Yes")])

    assert report.passed is True
    assert report.violations == []


@pytest.mark.unit
def test_student_and_full_time_answers_must_match_profile_flags() -> None:
    fields = [
        make_field("Are you currently pursuing a degree?", field_id="student"),
        make_field(
            "Are you available for immediate full-time employment?",
            field_id="full_time",
        ),
    ]

    report = _validate(fields, [_fill("student", "No"), _fill("full_time", "No")])

    assert report.passed is False
    assert {v.field_label for v in report.violations} == {
        "Are you currently pursuing a degree?",
        "Are you available for immediate full-time employment?",
    }


@pytest.mark.unit
def test_other_major_is_blocked_when_a_valid_priority_option_exists() -> None:
    fields = [
        make_field(
            "Major",
            field_id="major",
            field_type="select",
            options=["Computer Science and Engineering", "Other"],
        )
    ]

    report = _validate(fields, [_fill("major", "Other")])

    assert report.passed is False
    assert [v.field_label for v in report.violations] == ["Major"]
    assert report.violations[0].code is ApplyErrorCode.CRITIC_VALIDATION_FAILED


@pytest.mark.unit
def test_other_major_is_allowed_when_no_priority_option_exists() -> None:
    fields = [
        make_field(
            "Major",
            field_id="major",
            field_type="select",
            options=["Mechanical Engineering", "Other"],
        )
    ]

    report = _validate(fields, [_fill("major", "Other")])

    assert report.passed is True


@pytest.mark.unit
def test_valid_major_selection_passes() -> None:
    fields = [
        make_field(
            "Major",
            field_id="major",
            field_type="select",
            options=["Computer Science and Engineering", "Other"],
        )
    ]

    report = _validate(fields, [_fill("major", "Computer Science and Engineering")])

    assert report.passed is True


@pytest.mark.unit
def test_legal_degree_title_must_appear_verbatim_in_text_or_metadata() -> None:
    altered = _validate([], [], resume_text="B.Tech in Artificial Intelligence")
    metadata_only = _validate([], [], resume_text="", resume_metadata={"degree": _LEGAL_TITLE})
    exact = _validate([], [], resume_text=f"Education: {_LEGAL_TITLE}")

    assert altered.passed is False
    assert altered.violations[0].rule == "legal_degree_title"
    assert metadata_only.passed is True
    assert exact.passed is True


@pytest.mark.unit
def test_qa_citations_must_be_grounded_in_retrieved_chunks() -> None:
    transcript = [
        QATranscriptEntry(
            field_label="Why this company?",
            tier_used=1,
            retrieved_chunk_ids=[_GROUNDED_ID],
            answer="Grounded answer.",
            confidence=0.9,
        )
    ]

    grounded = _validate(
        [],
        [],
        qa_transcript=transcript,
        retrieved_chunk_ids=[_GROUNDED_ID],
    )
    ungrounded = _validate(
        [],
        [],
        qa_transcript=transcript,
        retrieved_chunk_ids=[_UNGROUNDED_ID],
    )

    assert grounded.passed is True
    assert ungrounded.passed is False
    assert ungrounded.violations[0].rule == "qa_chunk_grounding"
    assert ungrounded.violations[0].field_label == "Why this company?"


@pytest.mark.unit
def test_low_confidence_qa_flags_hitl_but_exact_threshold_does_not() -> None:
    low = QATranscriptEntry(
        field_label="Describe a challenge",
        tier_used=1,
        retrieved_chunk_ids=[_GROUNDED_ID],
        answer="Answer.",
        confidence=0.84,
    )
    threshold = low.model_copy(update={"confidence": 0.85})

    low_report = _validate(
        [],
        [],
        qa_transcript=[low],
        retrieved_chunk_ids=[_GROUNDED_ID],
    )
    threshold_report = _validate(
        [],
        [],
        qa_transcript=[threshold],
        retrieved_chunk_ids=[_GROUNDED_ID],
    )

    assert low_report.passed is False
    assert low_report.violations[0].code is ApplyErrorCode.LOW_CONFIDENCE_HITL_REQUIRED
    assert threshold_report.passed is True


@pytest.mark.unit
def test_critic_report_echoes_metadata_and_accumulates_violations() -> None:
    checked_at = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    fields = [make_field("Email", field_id="email", required=True)]
    fills = [_fill("email", "wrong@example.com")]

    report = _validate(
        fields,
        fills,
        resume_text="Wrong degree",
        resume_track=ResumeTrack.SWE_BACKEND,
        checked_at=checked_at,
    )

    assert report.passed is False
    assert report.checked_at == checked_at
    assert report.resume_track is ResumeTrack.SWE_BACKEND
    assert len(report.violations) >= 2


@pytest.mark.unit
def test_disabled_required_fields_are_not_blocking() -> None:
    fields = [
        make_field("Email", field_id="email", required=True, disabled=True),
    ]

    report = _validate(fields, [])

    assert report.passed is True


@pytest.mark.unit
def test_student_profile_can_be_current_student_and_immediately_available() -> None:
    vault = make_vault(
        profile=make_profile(is_current_student=True, available_for_full_time_now=True)
    )
    fields = [
        make_field("Current student status", field_id="student", required=True),
        make_field(
            "Available for immediate full-time employment?",
            field_id="full_time",
            required=True,
        ),
    ]

    report = DeterministicSafetyCritic.validate(
        vault,
        fields,
        [_fill("student", True), _fill("full_time", True)],
        resume_text=_LEGAL_TITLE,
    )

    assert report.passed is True


@pytest.mark.unit
def test_list_valued_fills_are_length_checked_and_empty_lists_are_rejected() -> None:
    fields = [
        make_field("Skills", field_id="skills", required=True),
        make_field("Certifications", field_id="certs", required=True),
        make_field(
            "Country",
            field_id="country",
            field_type="select",
            options=["India", "United States"],
        ),
    ]
    fills = [
        _fill("skills", ["Python", "SQL"]),
        _fill("certs", []),
        _fill("country", "India"),
    ]

    report = _validate(fields, fills)

    assert report.passed is False
    assert [v.field_label for v in report.violations] == ["Certifications"]


@pytest.mark.unit
def test_non_numeric_cgpa_and_graduation_values_are_rejected() -> None:
    fields = [
        make_field("CGPA", field_id="cgpa"),
        make_field("Expected Graduation Year", field_id="grad"),
    ]
    fills = [_fill("cgpa", "eight point five"), _fill("grad", "next year")]

    report = _validate(fields, fills)

    assert report.passed is False
    assert {v.field_label for v in report.violations} == {
        "CGPA",
        "Expected Graduation Year",
    }

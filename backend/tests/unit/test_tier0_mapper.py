"""Offline unit tests for deterministic Tier-0 form mapping and major fallbacks."""

from __future__ import annotations

import pytest

from apply_os.domain.models import (
    ApplyErrorCode,
    DomainTag,
    MajorDropdownPriority,
    ProfileLinks,
)
from apply_os.domain.tier0_mapper import (
    MajorDropdownResolution,
    map_tier0_fields,
    parse_boolean,
    resolve_major_dropdown,
)
from tests.unit.domain_factories import make_field, make_profile, make_vault


def _fills(result: object) -> dict[str, object]:
    planned = result.planned_fills  # type: ignore[attr-defined]
    return {fill.field_id: fill.value for fill in planned}


def _unresolved_ids(result: object) -> set[str]:
    return {field.field_id for field in result.unresolved_fields}  # type: ignore[attr-defined]


@pytest.mark.unit
def test_identity_links_education_and_logistics_synonyms_map_deterministically() -> None:
    vault = make_vault()
    fields = [
        make_field("First Name"),
        make_field("Given Name"),
        make_field("Last Name"),
        make_field("Email Address"),
        make_field("E-mail Address", field_id="e_mail_address"),
        make_field("Phone Number"),
        make_field("Current City"),
        make_field("Country"),
        make_field("University / College", field_id="university"),
        make_field("Degree"),
        make_field("CGPA"),
        make_field("Expected Graduation"),
        make_field("LinkedIn Profile URL"),
        make_field("GitHub Profile"),
        make_field("Personal Website"),
        make_field("Notice Period", options=["Immediate", "30 days"]),
    ]

    result = map_tier0_fields(fields, vault, DomainTag.SWE_BACKEND)
    fills = _fills(result)

    assert fills["first_name"] == "Ada"
    assert fills["given_name"] == "Ada"
    assert fills["last_name"] == "Lovelace"
    assert fills["email_address"] == "ada@example.com"
    assert fills["e_mail_address"] == "ada@example.com"
    assert fills["phone_number"] == "+91 99999 00000"
    assert fills["current_city"] == "Bengaluru"
    assert fills["country"] == "India"
    assert fills["university"] == "Example Institute of Technology"
    assert fills["degree"] == "B.Tech in Artificial Intelligence and Data Science"
    assert fills["cgpa"] == "8.5"
    assert fills["expected_graduation"] == "2027"
    assert fills["linkedin_profile_url"] == "https://linkedin.com/in/example"
    assert fills["github_profile"] == "https://github.com/example"
    assert fills["personal_website"] == "https://example.dev"
    assert fills["notice_period"] == "Immediate"
    assert all(fill.tier_used == 0 for fill in result.planned_fills)
    assert all(fill.confidence == 1.0 for fill in result.planned_fills)


@pytest.mark.unit
def test_student_and_full_time_answers_can_both_be_yes() -> None:
    vault = make_vault(
        profile=make_profile(is_current_student=True, available_for_full_time_now=True)
    )
    fields = [
        make_field(
            "Are you currently pursuing a degree?",
            field_id="student",
            field_type="select",
            options=["Yes", "No"],
        ),
        make_field(
            "Are you available for immediate full-time employment?",
            field_id="full_time",
            field_type="select",
            options=["Yes", "No"],
        ),
    ]

    fills = _fills(map_tier0_fields(fields, vault, DomainTag.SWE_BACKEND))

    assert fills == {"student": "Yes", "full_time": "Yes"}


@pytest.mark.unit
def test_student_and_full_time_answers_are_deterministic_false_values() -> None:
    vault = make_vault(
        profile=make_profile(is_current_student=False, available_for_full_time_now=False)
    )
    fields = [
        make_field(
            "Current student status",
            field_id="student",
            field_type="checkbox",
        ),
        make_field(
            "Available for immediate full-time employment?",
            field_id="full_time",
            field_type="select",
            options=["Yes", "No"],
        ),
    ]

    fills = _fills(map_tier0_fields(fields, vault, DomainTag.SWE_BACKEND))

    assert fills == {"student": False, "full_time": "No"}


@pytest.mark.unit
def test_work_authorization_and_sponsorship_are_country_aware() -> None:
    vault = make_vault()
    fields = [
        make_field(
            "Are you authorized to work in India?",
            field_id="india_auth",
            field_type="select",
            options=["Yes", "No"],
        ),
        make_field(
            "Are you authorized to work in the United States?",
            field_id="us_auth",
            field_type="select",
            options=["Yes", "No"],
        ),
        make_field(
            "Will you require sponsorship?",
            field_id="sponsorship",
            field_type="select",
            options=["Yes", "No"],
        ),
    ]

    fills = _fills(map_tier0_fields(fields, vault, DomainTag.SWE_BACKEND))

    assert fills == {"india_auth": "Yes", "us_auth": "No", "sponsorship": "No"}


@pytest.mark.unit
def test_authorization_question_mentioning_sponsorship_uses_country_rule() -> None:
    vault = make_vault(profile=make_profile(requires_sponsorship=True))
    field = make_field(
        "Are you legally authorized to work in the United States without sponsorship?",
        field_id="us_auth_without_sponsorship",
        field_type="select",
        options=["Yes", "No"],
    )

    fills = _fills(map_tier0_fields([field], vault, DomainTag.SWE_BACKEND))

    assert fills == {"us_auth_without_sponsorship": "No"}


@pytest.mark.unit
def test_constrained_major_falls_back_to_cse_for_swe_tracks() -> None:
    field = make_field(
        "Major / Field of Study",
        field_id="major_field_of_study",
        field_type="select",
        options=["Mechanical Engineering", "Computer Science and Engineering", "Other"],
    )

    result = map_tier0_fields([field], make_vault(), DomainTag.SWE_BACKEND)

    assert _fills(result) == {"major_field_of_study": "Computer Science and Engineering"}
    assert result.hitl_triggers == []


@pytest.mark.unit
def test_constrained_major_falls_back_to_data_science_for_ai_and_data_tracks() -> None:
    field = make_field(
        "Specialization",
        field_type="combobox",
        options=["Computer Science", "Data Science", "Other"],
    )

    ai_result = map_tier0_fields([field], make_vault(), DomainTag.AI_ML_AGENTIC)
    data_result = map_tier0_fields([field], make_vault(), DomainTag.DATA_ENGINEERING)

    assert _fills(ai_result) == {"specialization": "Data Science"}
    assert _fills(data_result) == {"specialization": "Data Science"}


@pytest.mark.unit
def test_exact_degree_and_ampersand_variants_match_first() -> None:
    exact = make_field(
        "Field of Study",
        field_type="select",
        options=["Artificial Intelligence and Data Science", "Computer Science", "Other"],
    )
    ampersand = make_field(
        "Field of Study",
        field_id="ampersand",
        field_type="select",
        options=["Artificial Intelligence & Data Science", "Computer Science"],
    )

    result = map_tier0_fields([exact, ampersand], make_vault(), DomainTag.SWE_BACKEND)

    assert _fills(result) == {
        "field_of_study": "Artificial Intelligence and Data Science",
        "ampersand": "Artificial Intelligence & Data Science",
    }


@pytest.mark.unit
def test_other_is_never_selected_when_a_priority_option_exists() -> None:
    field = make_field(
        "Major",
        field_type="select",
        options=["Other", "Information Technology"],
    )

    result = map_tier0_fields([field], make_vault(), DomainTag.FULLSTACK)

    assert _fills(result) == {"major": "Information Technology"}
    assert result.hitl_triggers == []


@pytest.mark.unit
def test_no_priority_match_emits_major_hitl_without_guessing() -> None:
    field = make_field(
        "Major",
        field_type="select",
        options=["Mechanical Engineering", "Civil Engineering", "Other"],
    )

    result = map_tier0_fields([field], make_vault(), DomainTag.SWE_BACKEND)

    assert result.planned_fills == []
    assert _unresolved_ids(result) == {"major"}
    assert len(result.hitl_triggers) == 1
    trigger = result.hitl_triggers[0]
    assert trigger.field_id == "major"
    assert trigger.field_label == "Major"
    assert trigger.error_code is ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED


@pytest.mark.unit
def test_word_boundary_matching_prevents_it_and_ai_false_hits() -> None:
    profile = make_profile(
        major_dropdown_priority=MajorDropdownPriority(
            ai_data=["IT", "AI"],
            cse_swe=["IT", "AI"],
        )
    )
    field = make_field(
        "Major",
        field_type="select",
        options=["Hospitality Management", "Retail Operations", "Other"],
    )

    resolution = resolve_major_dropdown(field.options, profile, DomainTag.AI_ML_AGENTIC)
    result = map_tier0_fields([field], make_vault(profile=profile), DomainTag.AI_ML_AGENTIC)

    assert resolution.selected_option is None
    assert resolution.error_code is ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED
    assert result.planned_fills == []
    assert result.hitl_triggers[0].error_code is ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED


@pytest.mark.unit
def test_resolve_major_dropdown_returns_strict_resolution_models() -> None:
    profile = make_profile()

    success = resolve_major_dropdown(["Computer Science", "Other"], profile, DomainTag.SWE_GENERAL)
    failure = resolve_major_dropdown([], profile, DomainTag.SWE_GENERAL)

    assert isinstance(success, MajorDropdownResolution)
    assert success.selected_option == "Computer Science"
    assert success.error_code is None
    assert failure.selected_option is None
    assert failure.error_code is ApplyErrorCode.MAJOR_DROPDOWN_HITL_REQUIRED


@pytest.mark.unit
def test_missing_optional_links_and_unknown_fields_are_unresolved() -> None:
    profile = make_profile(links=ProfileLinks(github=None, linkedin=None, portfolio=None))
    fields = [
        make_field("LinkedIn", field_id="linkedin"),
        make_field("Favorite Color", field_id="color"),
        make_field("Disabled Field", field_id="disabled", disabled=True),
    ]

    result = map_tier0_fields(fields, make_vault(profile=profile), DomainTag.SWE_BACKEND)

    assert result.planned_fills == []
    assert _unresolved_ids(result) == {"linkedin", "color", "disabled"}
    assert result.hitl_triggers == []


@pytest.mark.unit
def test_exact_legal_degree_title_wins_before_priority_fallbacks() -> None:
    field = make_field(
        "Major",
        field_type="select",
        options=[
            "B.Tech in Artificial Intelligence and Data Science",
            "Computer Science",
        ],
    )

    result = map_tier0_fields([field], make_vault(), DomainTag.SWE_BACKEND)

    assert _fills(result) == {"major": "B.Tech in Artificial Intelligence and Data Science"}


@pytest.mark.unit
def test_priority_token_containment_matches_fuller_option_labels() -> None:
    field = make_field(
        "Specialization",
        field_type="select",
        options=["Department of Computer Science and Engineering", "Other"],
    )

    result = map_tier0_fields([field], make_vault(), DomainTag.SWE_BACKEND)

    assert _fills(result) == {"specialization": "Department of Computer Science and Engineering"}


@pytest.mark.unit
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (True, True),
        ("Yes", True),
        ("checked", True),
        ("No", False),
        ("0", False),
        ("maybe", None),
        (1, None),
    ],
)
def test_parse_boolean_is_deterministic(raw: object, expected: bool | None) -> None:
    assert parse_boolean(raw) is expected


@pytest.mark.unit
@pytest.mark.parametrize(("requires_sponsorship", "expected"), [(False, "Yes"), (True, "No")])
def test_generic_work_authorization_uses_sponsorship_and_falls_back_to_yes_no(
    requires_sponsorship: bool, expected: str
) -> None:
    vault = make_vault(profile=make_profile(requires_sponsorship=requires_sponsorship))
    field = make_field(
        "Are you authorized to work?",
        field_id="auth",
        field_type="select",
        options=["Authorized", "Not authorized"],
    )

    fills = _fills(map_tier0_fields([field], vault, DomainTag.SWE_BACKEND))

    assert fills == {"auth": expected}


@pytest.mark.unit
def test_notice_period_matches_numeric_options_and_marks_unmatched_as_unresolved() -> None:
    vault = make_vault(profile=make_profile(notice_period_days=30))
    fields = [
        make_field(
            "Notice Period",
            field_id="notice_match",
            options=["30 days", "60 days"],
        ),
        make_field(
            "Notice Period",
            field_id="notice_missing",
            options=["90 days"],
        ),
        make_field("Notice Period", field_id="notice_text"),
    ]

    result = map_tier0_fields(fields, vault, DomainTag.SWE_BACKEND)

    assert _fills(result) == {"notice_match": "30 days", "notice_text": "30"}
    assert _unresolved_ids(result) == {"notice_missing"}


@pytest.mark.unit
def test_zero_notice_without_options_uses_immediate() -> None:
    field = make_field("Notice Period", field_id="notice")

    fills = _fills(map_tier0_fields([field], make_vault(), DomainTag.SWE_BACKEND))

    assert fills == {"notice": "Immediate"}


@pytest.mark.unit
def test_empty_full_name_and_single_token_names_are_handled_deterministically() -> None:
    empty_fields = [
        make_field("Full Name", field_id="full"),
        make_field("First Name", field_id="first"),
    ]
    empty_result = map_tier0_fields(empty_fields, make_vault(full_name=""), DomainTag.SWE_BACKEND)

    single_fields = [
        make_field("First Name", field_id="first"),
        make_field("Last Name", field_id="last"),
    ]
    single_result = map_tier0_fields(
        single_fields, make_vault(full_name="Ada"), DomainTag.SWE_BACKEND
    )

    assert empty_result.planned_fills == []
    assert _unresolved_ids(empty_result) == {"full", "first"}
    assert _fills(single_result) == {"first": "Ada"}
    assert _unresolved_ids(single_result) == {"last"}


@pytest.mark.unit
def test_unconstrained_major_text_field_receives_legal_degree_title() -> None:
    field = make_field("Major", field_type="text")

    fills = _fills(map_tier0_fields([field], make_vault(), DomainTag.SWE_BACKEND))

    assert fills == {"major": "B.Tech in Artificial Intelligence and Data Science"}

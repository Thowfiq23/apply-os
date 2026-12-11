"""Offline unit tests for the CSE-allied hard-constraint filter."""

from __future__ import annotations

import pytest

from apply_os.domain.hard_filter import HardFilterResult, evaluate_hard_filters
from apply_os.domain.models import ApplyErrorCode
from tests.unit.domain_factories import make_job, make_preferences, make_profile, make_vault


def _evaluate(jd_text: str, **kwargs: object) -> HardFilterResult:
    return evaluate_hard_filters(make_job(jd_text, **kwargs), make_vault())


@pytest.mark.unit
@pytest.mark.parametrize(
    "jd_text",
    [
        "B.Tech in CS/IT or related engineering field.",
        "Computer Science or quantitative discipline required.",
        "CS/ECE/Allied branches are eligible.",
        "B.Tech in Artificial Intelligence and Data Science.",
        "Degree in Information Technology, Data Science, or a related field.",
    ],
)
def test_cse_allied_degree_requirements_pass(jd_text: str) -> None:
    result = _evaluate(jd_text)

    assert result.passed is True
    assert result.reason is None
    assert result.error_code is None


@pytest.mark.unit
@pytest.mark.parametrize(
    "jd_text",
    [
        "Mechanical/Civil Engineering only.",
        "Mechanical Engineering only. No other branches considered.",
        "Only Civil Engineering degree holders may apply.",
    ],
)
def test_explicit_non_computing_only_degree_is_rejected(jd_text: str) -> None:
    result = _evaluate(jd_text)

    assert result.passed is False
    assert result.error_code is ApplyErrorCode.HARD_FILTER_DISQUALIFIED
    assert result.reason is not None
    assert "degree" in result.reason.lower()


@pytest.mark.unit
def test_non_computing_requirement_with_computing_equivalent_passes() -> None:
    result = _evaluate(
        "Mechanical/Civil Engineering only, though CS/IT or allied computing "
        "degrees are also accepted."
    )

    assert result.passed is True


@pytest.mark.unit
@pytest.mark.parametrize(
    "jd_text",
    [
        "PhD required in a quantitative discipline.",
        "Master's degree mandatory for this role.",
        "Doctorate is required.",
    ],
)
def test_mandatory_advanced_degree_locks_are_rejected(jd_text: str) -> None:
    result = _evaluate(jd_text)

    assert result.passed is False
    assert result.error_code is ApplyErrorCode.HARD_FILTER_DISQUALIFIED
    assert result.reason is not None
    assert "degree" in result.reason.lower()


@pytest.mark.unit
@pytest.mark.parametrize(
    "jd_text",
    [
        "Bachelor's or Master's degree in Computer Science.",
        "B.Tech required; PhD preferred.",
        "Master's degree preferred, not mandatory.",
    ],
)
def test_bachelors_path_and_preferred_advanced_degrees_pass(jd_text: str) -> None:
    assert _evaluate(jd_text).passed is True


@pytest.mark.unit
@pytest.mark.parametrize(
    "jd_text",
    [
        "Master's degree required, bachelor's degree preferred.",
        "PhD preferred; Master's degree required in Computer Science.",
        "Bachelor's degree accepted for some roles; Master's degree required for this role.",
    ],
)
def test_mandatory_advanced_degree_is_not_waived_by_another_clause(jd_text: str) -> None:
    result = _evaluate(jd_text)

    assert result.passed is False
    assert result.error_code is ApplyErrorCode.HARD_FILTER_DISQUALIFIED


@pytest.mark.unit
@pytest.mark.parametrize(
    "jd_text",
    [
        "3+ years of production experience required.",
        "Minimum 3 years of backend experience.",
        "Requires at least 3 years of experience.",
    ],
)
def test_minimum_yoe_above_ceiling_is_rejected(jd_text: str) -> None:
    result = _evaluate(jd_text)

    assert result.passed is False
    assert result.error_code is ApplyErrorCode.HARD_FILTER_DISQUALIFIED
    assert result.reason is not None
    assert "experience" in result.reason.lower()


@pytest.mark.unit
@pytest.mark.parametrize(
    "jd_text",
    [
        "0-2 years of experience.",
        "0-1 yrs experience preferred.",
        "Up to 2 years of experience is acceptable.",
        "2-4 yrs of experience in a related field.",
        "At least 2 years of experience.",
        "Minimum 2 years of experience.",
        "Internship experience preferred for final-year students, class of 2027.",
        "Join a team of 500+ employees; internships count as exposure.",
    ],
)
def test_yoe_zero_ranges_internships_and_unrelated_numbers_pass(jd_text: str) -> None:
    assert _evaluate(jd_text).passed is True


@pytest.mark.unit
def test_yoe_ceiling_can_be_raised_by_preferences() -> None:
    result = evaluate_hard_filters(
        make_job("3+ years of experience required."),
        make_vault(preferences=make_preferences(max_yoe_required=3)),
    )

    assert result.passed is True


@pytest.mark.unit
def test_blocked_company_matches_case_insensitively_with_suffixes() -> None:
    result = evaluate_hard_filters(
        make_job(company="BAD CORP Technologies Pvt. Ltd."),
        make_vault(),
    )

    assert result.passed is False
    assert result.error_code is ApplyErrorCode.HARD_FILTER_DISQUALIFIED
    assert result.reason is not None
    assert "blocked company" in result.reason.lower()


@pytest.mark.unit
@pytest.mark.parametrize(
    "jd_text",
    [
        "US citizenship required.",
        "Must be a U.S. citizen.",
        "Active security clearance required.",
    ],
)
def test_citizenship_or_security_clearance_outside_authorized_countries_is_rejected(
    jd_text: str,
) -> None:
    result = _evaluate(jd_text)

    assert result.passed is False
    assert result.error_code is ApplyErrorCode.HARD_FILTER_DISQUALIFIED
    assert result.reason is not None
    assert "citizenship" in result.reason.lower() or "clearance" in result.reason.lower()


@pytest.mark.unit
@pytest.mark.parametrize(
    "jd_text",
    [
        "US citizenship required.",
        "Active security clearance required.",
    ],
)
def test_citizenship_and_clearance_pass_when_country_is_authorized(jd_text: str) -> None:
    vault = make_vault(profile=make_profile(work_authorized_countries=["India", "United States"]))

    assert evaluate_hard_filters(make_job(jd_text), vault).passed is True


@pytest.mark.unit
def test_local_citizenship_requirement_passes_when_country_is_authorized() -> None:
    assert _evaluate("Indian citizenship required.").passed is True


@pytest.mark.unit
def test_work_authorization_sentence_is_not_treated_as_citizenship_lock() -> None:
    result = _evaluate("Must be authorized to work in the United States.")

    assert result.passed is True


@pytest.mark.unit
@pytest.mark.parametrize(
    "jd_text",
    [
        "Compensation: CTC up to 10 LPA.",
        "We offer up to ₹9.5 LPA fixed pay.",
        "Maximum salary of 8 LPA.",
        "Salary range: 8-10 LPA.",
    ],
)
def test_explicit_compensation_ceiling_below_floor_is_rejected(jd_text: str) -> None:
    result = _evaluate(jd_text)

    assert result.passed is False
    assert result.error_code is ApplyErrorCode.HARD_FILTER_DISQUALIFIED
    assert result.reason is not None
    assert "lpa" in result.reason.lower()


@pytest.mark.unit
@pytest.mark.parametrize(
    "jd_text",
    [
        "Salary range: 10-15 LPA.",
        "CTC up to 12 LPA.",
        "Budget: 18 LPA.",
        "We have 500+ employees and graduated 2027 engineers.",
        "Compensation is competitive.",
    ],
)
def test_compensation_at_or_above_floor_and_unrelated_numbers_pass(jd_text: str) -> None:
    assert _evaluate(jd_text).passed is True


@pytest.mark.unit
def test_hard_filter_result_is_strict() -> None:
    with pytest.raises(ValueError):
        HardFilterResult(passed=True, unknown=True)  # type: ignore[call-arg]


@pytest.mark.unit
def test_user_rejected_degree_pattern_with_mandatory_lock_is_rejected() -> None:
    vault = make_vault(preferences=make_preferences(rejected_degree_patterns=["MSc"]))

    result = evaluate_hard_filters(make_job("MSc required in a related field."), vault)

    assert result.passed is False
    assert result.error_code is ApplyErrorCode.HARD_FILTER_DISQUALIFIED


@pytest.mark.unit
def test_invalid_rejected_degree_regex_falls_back_to_literal_match() -> None:
    vault = make_vault(preferences=make_preferences(rejected_degree_patterns=["["]))

    result = evaluate_hard_filters(make_job("Build reliable services."), vault)

    assert result.passed is True


@pytest.mark.unit
@pytest.mark.parametrize(
    "jd_text",
    [
        "Internship duration: 0-2 years.",
        "Up to 3+ years of experience is acceptable.",
        "Internship minimum 3 years of exposure.",
    ],
)
def test_non_minimum_and_internship_yoe_contexts_are_ignored(jd_text: str) -> None:
    assert _evaluate(jd_text).passed is True


@pytest.mark.unit
def test_citizenship_country_after_phrase_is_detected() -> None:
    result = _evaluate("Citizenship required for Canada.")

    assert result.passed is False
    assert result.reason is not None
    assert "citizen" in result.reason.lower()


@pytest.mark.unit
def test_generic_citizenship_lock_without_country_is_rejected() -> None:
    result = _evaluate("Citizenship required.")

    assert result.passed is False


@pytest.mark.unit
def test_unknown_authorized_country_name_still_compares_deterministically() -> None:
    vault = make_vault(profile=make_profile(work_authorized_countries=["Atlantis"]))

    result = evaluate_hard_filters(make_job("US citizenship required."), vault)

    assert result.passed is False

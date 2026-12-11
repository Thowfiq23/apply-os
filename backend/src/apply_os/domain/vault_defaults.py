"""Safe, zero-fabrication defaults for the first ``user_vault`` row."""

from __future__ import annotations

from apply_os.domain.models import (
    MajorDropdownPriority,
    PreferencesJson,
    ProfileJson,
    ProfileLinks,
    ResumeTrack,
    UserVaultModel,
)

__all__ = ["build_initial_vault"]

_DEFAULT_AI_DATA_PRIORITY = ["B.Tech in Artificial Intelligence and Data Science"]
_DEFAULT_CSE_SWE_PRIORITY = ["B.Tech in Computer Science and Engineering"]


def _empty_track_map() -> dict[ResumeTrack, list[str]]:
    return {track: [] for track in ResumeTrack}


def build_initial_vault() -> UserVaultModel:
    """Return an empty vault the operator can complete in the browser.

    Every factual field starts blank or neutral. The only populated values are
    the non-empty ATS major-fallback lists required by the profile contract and
    the boilerplate template marker; they are not claims about the candidate.
    """
    return UserVaultModel(
        full_name="",
        email="",
        phone="",
        location_city="",
        location_country="",
        profile_json=ProfileJson(
            degree_legal_title="",
            degree_level="",
            institution="",
            cgpa=0.0,
            cgpa_scale=10.0,
            expected_graduation_year=0,
            is_current_student=False,
            available_for_full_time_now=False,
            notice_period_days=0,
            requires_sponsorship=False,
            work_authorized_countries=[],
            links=ProfileLinks(),
            coding_profiles=[],
            major_dropdown_priority=MajorDropdownPriority(
                ai_data=list(_DEFAULT_AI_DATA_PRIORITY),
                cse_swe=list(_DEFAULT_CSE_SWE_PRIORITY),
            ),
            track_coursework=_empty_track_map(),
            track_skill_order=_empty_track_map(),
            skills_by_category={},
        ),
        preferences_json=PreferencesJson(
            target_domains=[],
            min_ctc_lpa=0.0,
            max_yoe_required=0,
            accepted_degree_patterns=[],
            rejected_degree_patterns=[],
            blocked_companies=[],
            preferred_locations=[],
            remote_ok=False,
            min_fit_score=0.0,
        ),
        base_typst_template="= Resume",
    )

"""Deterministic factories shared by pure-domain unit tests."""

from __future__ import annotations

from datetime import UTC, datetime

from apply_os.domain.models import (
    AtsProvider,
    DomainTag,
    FormFieldSnapshot,
    JobRecordModel,
    MajorDropdownPriority,
    PreferencesJson,
    ProfileJson,
    ProfileLinks,
    ResumeTrack,
    UserVaultModel,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)

_AI_DATA_PRIORITY = [
    "Artificial Intelligence and Data Science",
    "Data Science",
    "Artificial Intelligence",
    "Computer Science and Engineering",
    "Computer Science",
]
_CSE_SWE_PRIORITY = [
    "Artificial Intelligence and Data Science",
    "Computer Science and Engineering",
    "Computer Science",
    "Data Science",
    "Information Technology",
]


def _track_map(value: str) -> dict[ResumeTrack, list[str]]:
    return {track: [value] for track in ResumeTrack}


def make_profile(**overrides: object) -> ProfileJson:
    values: dict[str, object] = {
        "degree_legal_title": "B.Tech in Artificial Intelligence and Data Science",
        "degree_level": "Bachelor of Technology",
        "institution": "Example Institute of Technology",
        "cgpa": 8.5,
        "cgpa_scale": 10.0,
        "expected_graduation_year": 2027,
        "is_current_student": True,
        "available_for_full_time_now": True,
        "notice_period_days": 0,
        "requires_sponsorship": False,
        "work_authorized_countries": ["India"],
        "links": ProfileLinks(
            github="https://github.com/example",
            linkedin="https://linkedin.com/in/example",
            portfolio="https://example.dev",
        ),
        "coding_profiles": [],
        "major_dropdown_priority": MajorDropdownPriority(
            ai_data=list(_AI_DATA_PRIORITY),
            cse_swe=list(_CSE_SWE_PRIORITY),
        ),
        "track_coursework": _track_map("Data Structures"),
        "track_skill_order": _track_map("Python"),
        "skills_by_category": {"languages": ["Python", "SQL"]},
    }
    values.update(overrides)
    return ProfileJson(**values)  # type: ignore[arg-type]


def make_preferences(**overrides: object) -> PreferencesJson:
    values: dict[str, object] = {
        "target_domains": [DomainTag.SWE_BACKEND],
        "min_ctc_lpa": 12.0,
        "max_yoe_required": 2,
        "accepted_degree_patterns": [
            "B.Tech",
            "Computer Science",
            "Information Technology",
            "Artificial Intelligence",
            "Data Science",
        ],
        "rejected_degree_patterns": ["PhD", "Master's degree"],
        "blocked_companies": ["BadCorp"],
        "preferred_locations": ["Bengaluru"],
        "remote_ok": True,
        "min_fit_score": 60.0,
    }
    values.update(overrides)
    return PreferencesJson(**values)  # type: ignore[arg-type]


def make_vault(
    *,
    full_name: str = "Ada Lovelace",
    profile: ProfileJson | None = None,
    preferences: PreferencesJson | None = None,
) -> UserVaultModel:
    return UserVaultModel(
        full_name=full_name,
        email="ada@example.com",
        phone="+91 99999 00000",
        location_city="Bengaluru",
        location_country="India",
        profile_json=profile or make_profile(),
        preferences_json=preferences or make_preferences(),
        base_typst_template="= Resume",
    )


def make_job(
    jd_text: str = "Build reliable backend services.", **overrides: object
) -> JobRecordModel:
    values: dict[str, object] = {
        "external_hash": "a" * 64,
        "source": "greenhouse",
        "ats_provider": AtsProvider.GREENHOUSE,
        "company": "Acme",
        "title": "Software Engineer",
        "domain_tag": DomainTag.SWE_BACKEND,
        "apply_url": "https://example.com/jobs/1",
        "jd_text": jd_text,
        "fit_score": 80.0,
        "estimated_tokens": 1750,
    }
    values.update(overrides)
    return JobRecordModel(**values)  # type: ignore[arg-type]


def make_field(
    label: str,
    *,
    field_id: str | None = None,
    field_type: str = "text",
    required: bool = False,
    options: list[str] | None = None,
    current_value: str | None = None,
    max_length: int | None = None,
    placeholder: str | None = None,
    disabled: bool = False,
) -> FormFieldSnapshot:
    return FormFieldSnapshot(
        field_id=field_id or label.lower().replace(" ", "_"),
        label=label,
        field_type=field_type,
        required=required,
        options=options or [],
        current_value=current_value,
        max_length=max_length,
        placeholder=placeholder,
        disabled=disabled,
    )

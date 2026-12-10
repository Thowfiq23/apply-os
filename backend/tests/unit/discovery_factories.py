"""Deterministic factories shared by offline discovery tests."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from apply_os.discovery.models import DiscoveredJob
from apply_os.domain.models import (
    DomainTag,
    MajorDropdownPriority,
    PreferencesJson,
    ProfileJson,
    ProfileLinks,
    ResumeTrack,
    UserVaultModel,
)

_TRACKS = (
    ResumeTrack.SWE_BACKEND,
    ResumeTrack.FULLSTACK,
    ResumeTrack.AI_ML_AGENTIC,
    ResumeTrack.DATA_ENGINEERING,
)


def make_profile(**overrides: Any) -> ProfileJson:
    values: dict[str, Any] = {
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
        "links": ProfileLinks(github=None, linkedin=None, portfolio=None),
        "coding_profiles": [],
        "major_dropdown_priority": MajorDropdownPriority(
            ai_data=["Artificial Intelligence and Data Science"],
            cse_swe=["Computer Science"],
        ),
        "track_coursework": {track: ["Data Structures"] for track in _TRACKS},
        "track_skill_order": {track: ["Languages"] for track in _TRACKS},
        "skills_by_category": {"Languages": ["Python", "SQL"]},
    }
    values.update(overrides)
    return ProfileJson(**values)


def make_preferences(**overrides: Any) -> PreferencesJson:
    values: dict[str, Any] = {
        "target_domains": [DomainTag.SWE_BACKEND],
        "min_ctc_lpa": 0.0,
        "max_yoe_required": 2,
        "accepted_degree_patterns": ["B.Tech", "Computer Science"],
        "rejected_degree_patterns": ["PhD"],
        "blocked_companies": [],
        "preferred_locations": ["Bengaluru"],
        "remote_ok": True,
        "min_fit_score": 50.0,
    }
    values.update(overrides)
    return PreferencesJson(**values)


def make_vault(**overrides: Any) -> UserVaultModel:
    values: dict[str, Any] = {
        "full_name": "Ada Lovelace",
        "email": "ada@example.com",
        "phone": "+91-9000000000",
        "location_city": "Bengaluru",
        "location_country": "India",
        "profile_json": make_profile(),
        "preferences_json": make_preferences(),
        "base_typst_template": "ats_clean",
    }
    values.update(overrides)
    return UserVaultModel(**values)


def make_discovered_job(**overrides: Any) -> DiscoveredJob:
    values: dict[str, Any] = {
        "source": "greenhouse",
        "company": "Acme",
        "title": "Backend Engineer",
        "location": "Bengaluru",
        "is_remote": False,
        "apply_url": "https://boards.greenhouse.io/acme/jobs/1",
        "jd_text": "Build FastAPI backend services with PostgreSQL and Python.",
        "posted_at": datetime(2025, 1, 1, tzinfo=UTC),
        "apply_deadline": None,
        "ats_provider_override": None,
    }
    values.update(overrides)
    return DiscoveredJob(**values)

"""Offline unit tests for the pure track-aware resume selector.

Every chunk, skill, course, and coding profile comes from deterministic
factories. No database, network, filesystem, or Typst compile is involved.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest

from apply_os.domain.models import (
    CodingProfile,
    DomainTag,
    ExperienceCategory,
    ExperienceChunkModel,
    ResumeTrack,
)
from apply_os.resume.selector import (
    TailoredResumePlan,
    resolve_resume_track,
    select_resume_plan,
)
from tests.unit.domain_factories import make_profile, make_vault

_TRACK_COURSEWORK: dict[ResumeTrack, list[str]] = {
    ResumeTrack.SWE_BACKEND: [
        "Data Structures & Algorithms",
        "Database Management Systems",
        "Operating Systems",
        "Computer Networks",
    ],
    ResumeTrack.FULLSTACK: [
        "Data Structures & Algorithms",
        "Database Management Systems",
        "Software Engineering",
        "Computer Networks",
    ],
    ResumeTrack.AI_ML_AGENTIC: [
        "Machine Learning",
        "Deep Learning",
        "Probability & Statistics",
        "Data Structures & Algorithms",
    ],
    ResumeTrack.DATA_ENGINEERING: [
        "Database Management Systems",
        "Data Modeling & Warehousing",
        "Probability & Statistics",
        "Cloud Data Analytics",
    ],
}

_TRACK_SKILL_ORDER: dict[ResumeTrack, list[str]] = {
    ResumeTrack.SWE_BACKEND: [
        "Languages",
        "Backend & APIs",
        "Databases & Vector",
        "Cloud & DevOps",
        "AI & Agentic Systems",
    ],
    ResumeTrack.FULLSTACK: [
        "Frontend",
        "Backend & APIs",
        "Languages",
        "Databases & Vector",
        "Cloud & DevOps",
    ],
    ResumeTrack.AI_ML_AGENTIC: [
        "AI & Agentic Systems",
        "Languages",
        "Databases & Vector",
        "Backend & APIs",
        "Cloud & DevOps",
    ],
    ResumeTrack.DATA_ENGINEERING: [
        "Databases & Vector",
        "Languages",
        "AI & Agentic Systems",
        "Cloud & DevOps",
        "Backend & APIs",
    ],
}

_SKILLS_BY_CATEGORY: dict[str, list[str]] = {
    "Languages": ["Python", "Java", "SQL", "TypeScript", "JavaScript"],
    "Backend & APIs": ["FastAPI", "Flask", "Node.js", "Express.js", "REST APIs"],
    "Frontend": ["React", "Next.js", "Tailwind CSS"],
    "Databases & Vector": ["PostgreSQL", "pgvector", "Supabase", "MongoDB"],
    "AI & Agentic Systems": ["LangGraph", "RAG", "MCP", "LLMs", "PyTorch"],
    "Cloud & DevOps": ["Docker", "Git", "GitHub", "Railway", "Vercel"],
}

_CODING_PROFILES = [
    CodingProfile(
        platform="LeetCode",
        handle="ada",
        rating=2100,
        badge="Knight",
        solved_count=260,
    ),
    CodingProfile(
        platform="Codeforces",
        handle="ada_cf",
        rating=1450,
        badge="Specialist",
        solved_count=None,
    ),
]

DEGREE_TITLE = "B.Tech in Artificial Intelligence and Data Science"


def _profile(**overrides: Any) -> Any:
    values: dict[str, Any] = {
        "degree_legal_title": DEGREE_TITLE,
        "track_coursework": {track: list(courses) for track, courses in _TRACK_COURSEWORK.items()},
        "track_skill_order": {track: list(order) for track, order in _TRACK_SKILL_ORDER.items()},
        "skills_by_category": {name: list(skills) for name, skills in _SKILLS_BY_CATEGORY.items()},
        "coding_profiles": list(_CODING_PROFILES),
    }
    values.update(overrides)
    return make_profile(**values)


def _vault(**overrides: Any) -> Any:
    return make_vault(profile=_profile(**overrides))


def _chunk(
    category: ExperienceCategory,
    title: str,
    *,
    chunk_id: int,
    track_tags: list[ResumeTrack] | None = None,
    tech_stack: list[str] | None = None,
    content: str = "Built and shipped a verified system.",
    is_active: bool = True,
) -> ExperienceChunkModel:
    return ExperienceChunkModel(
        id=UUID(int=chunk_id),
        category=category,
        title=title,
        organization="Example Org",
        date_range="2025",
        tech_stack=list(tech_stack or []),
        track_tags=list(track_tags or []),
        content=content,
        metrics_json=[{"latency_ms": 120}],
        is_active=is_active,
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    ("domain_tag", "expected"),
    [
        (DomainTag.SWE_BACKEND, ResumeTrack.SWE_BACKEND),
        (DomainTag.FULLSTACK, ResumeTrack.FULLSTACK),
        (DomainTag.AI_ML_AGENTIC, ResumeTrack.AI_ML_AGENTIC),
        (DomainTag.DATA_ENGINEERING, ResumeTrack.DATA_ENGINEERING),
    ],
)
def test_resolve_resume_track_returns_direct_track_mapping(
    domain_tag: DomainTag,
    expected: ResumeTrack,
) -> None:
    assert resolve_resume_track(domain_tag, "irrelevant text") is expected


@pytest.mark.unit
@pytest.mark.parametrize(
    ("jd_text", "expected"),
    [
        (
            "Build backend APIs and distributed systems with PostgreSQL, Docker and Kafka.",
            ResumeTrack.SWE_BACKEND,
        ),
        (
            "Develop full stack products with React, Next.js, TypeScript and frontend UI.",
            ResumeTrack.FULLSTACK,
        ),
        (
            "Build RAG agents with LangGraph, embeddings, PyTorch and machine learning.",
            ResumeTrack.AI_ML_AGENTIC,
        ),
        (
            "Design ETL pipelines with Airflow, Spark, dbt and a Snowflake warehouse.",
            ResumeTrack.DATA_ENGINEERING,
        ),
    ],
)
def test_resolve_resume_track_routes_swe_general_by_keyword_density(
    jd_text: str,
    expected: ResumeTrack,
) -> None:
    assert resolve_resume_track(DomainTag.SWE_GENERAL, jd_text) is expected


@pytest.mark.unit
@pytest.mark.parametrize("jd_text", ["", "   \n\t ", "We value curiosity and ownership."])
def test_resolve_resume_track_defaults_to_swe_backend_on_empty_or_tied_jd(jd_text: str) -> None:
    assert resolve_resume_track(DomainTag.SWE_GENERAL, jd_text) is ResumeTrack.SWE_BACKEND


@pytest.mark.unit
@pytest.mark.parametrize(
    "track",
    [ResumeTrack.SWE_BACKEND, ResumeTrack.FULLSTACK],
)
def test_swe_tracks_select_verified_coursework_skill_order_and_pin_profiles(
    track: ResumeTrack,
) -> None:
    vault = _vault()

    plan = select_resume_plan(
        vault,
        [],
        DomainTag(track.value),
        "Backend APIs with PostgreSQL and Docker.",
    )

    assert plan.resume_track is track
    assert plan.degree_legal_title == DEGREE_TITLE
    assert plan.coursework == _TRACK_COURSEWORK[track]
    assert [category for category, _skills in plan.skill_sections] == _TRACK_SKILL_ORDER[track]
    assert plan.pin_coding_profiles is True
    assert plan.coding_profiles == _CODING_PROFILES
    assert plan.selected_chunk_ids == []


@pytest.mark.unit
@pytest.mark.parametrize(
    ("track", "expected_first", "expected_coursework"),
    [
        (
            ResumeTrack.AI_ML_AGENTIC,
            "AI & Agentic Systems",
            ["Machine Learning", "Deep Learning", "Probability & Statistics"],
        ),
        (
            ResumeTrack.DATA_ENGINEERING,
            "Databases & Vector",
            ["Database Management Systems", "Data Modeling & Warehousing"],
        ),
    ],
)
def test_ai_and_data_tracks_reorder_skills_and_select_verified_coursework(
    track: ResumeTrack,
    expected_first: str,
    expected_coursework: list[str],
) -> None:
    plan = select_resume_plan(
        _vault(),
        [],
        DomainTag(track.value),
        "Machine learning pipelines and PostgreSQL warehouses.",
    )

    assert plan.resume_track is track
    assert plan.skill_sections[0][0] == expected_first
    assert plan.pin_coding_profiles is False
    assert plan.coursework == _TRACK_COURSEWORK[track]
    assert plan.coursework[: len(expected_coursework)] == expected_coursework
    assert all(course in plan.coursework for course in expected_coursework)


@pytest.mark.unit
def test_missing_skill_categories_are_skipped_without_fabrication() -> None:
    order = dict(_TRACK_SKILL_ORDER)
    order[ResumeTrack.SWE_BACKEND] = ["Languages", "Absent Category", "Backend & APIs"]
    profile = _profile(track_skill_order=order)

    plan = select_resume_plan(
        make_vault(profile=profile),
        [],
        DomainTag.SWE_BACKEND,
        "Backend APIs.",
    )

    assert [category for category, _skills in plan.skill_sections] == [
        "Languages",
        "Backend & APIs",
    ]
    assert all(
        skill in _SKILLS_BY_CATEGORY[category]
        for category, skills in plan.skill_sections
        for skill in skills
    )


@pytest.mark.unit
def test_select_resume_plan_excludes_inactive_chunks() -> None:
    active_project = _chunk(ExperienceCategory.PROJECT, "Active Project", chunk_id=1)
    inactive_project = _chunk(
        ExperienceCategory.PROJECT,
        "Inactive Project",
        chunk_id=2,
        is_active=False,
    )
    active_internship = _chunk(
        ExperienceCategory.INTERNSHIP,
        "Active Internship",
        chunk_id=3,
    )
    inactive_work = _chunk(
        ExperienceCategory.WORK,
        "Inactive Work",
        chunk_id=4,
        is_active=False,
    )

    plan = select_resume_plan(
        _vault(),
        [active_project, inactive_project, active_internship, inactive_work],
        DomainTag.SWE_BACKEND,
        "Python backend APIs.",
    )

    assert [item.id for item in plan.project_items] == [active_project.id]
    assert [item.id for item in plan.experience_items] == [active_internship.id]
    assert inactive_project.id not in plan.selected_chunk_ids
    assert inactive_work.id not in plan.selected_chunk_ids
    assert plan.selected_chunk_ids == [active_internship.id, active_project.id]


@pytest.mark.unit
def test_select_resume_plan_categorizes_chunks_and_caps_projects() -> None:
    chunks = [
        _chunk(ExperienceCategory.PROJECT, f"Project {index}", chunk_id=index)
        for index in range(1, 6)
    ]
    chunks.extend(
        [
            _chunk(ExperienceCategory.WORK, "Full Time Role", chunk_id=20),
            _chunk(ExperienceCategory.INTERNSHIP, "Internship", chunk_id=21),
            _chunk(ExperienceCategory.CERTIFICATION, "Cloud Certificate", chunk_id=22),
            _chunk(ExperienceCategory.ACHIEVEMENT, "Hackathon Winner", chunk_id=23),
            _chunk(ExperienceCategory.SKILL_STORY, "Unused Story", chunk_id=24),
        ]
    )

    plan = select_resume_plan(
        _vault(),
        chunks,
        DomainTag.SWE_BACKEND,
        "Backend APIs with Python.",
        max_projects=3,
    )

    assert len(plan.project_items) == 3
    assert {item.category for item in plan.experience_items} == {
        ExperienceCategory.WORK,
        ExperienceCategory.INTERNSHIP,
    }
    assert {item.category for item in plan.certification_items} == {
        ExperienceCategory.CERTIFICATION,
        ExperienceCategory.ACHIEVEMENT,
    }
    assert UUID(int=24) not in plan.selected_chunk_ids


@pytest.mark.unit
def test_optional_chunk_scores_rank_projects_deterministically() -> None:
    lower = _chunk(ExperienceCategory.PROJECT, "Lower Score", chunk_id=1)
    higher = _chunk(ExperienceCategory.PROJECT, "Higher Score", chunk_id=2)

    plan = select_resume_plan(
        _vault(),
        [lower, higher],
        DomainTag.SWE_BACKEND,
        "Unrelated wording.",
        chunk_scores={lower.id: 0.21, higher.id: 0.93},
    )

    assert [item.id for item in plan.project_items] == [higher.id, lower.id]


@pytest.mark.unit
def test_track_tag_boost_ranks_ai_chunk_first() -> None:
    ai_project = _chunk(
        ExperienceCategory.PROJECT,
        "RAG Agent",
        chunk_id=1,
        track_tags=[ResumeTrack.AI_ML_AGENTIC],
    )
    generic_project = _chunk(
        ExperienceCategory.PROJECT,
        "Backend Service",
        chunk_id=2,
        tech_stack=["Python"],
    )

    plan = select_resume_plan(
        _vault(),
        [generic_project, ai_project],
        DomainTag.AI_ML_AGENTIC,
        "Build machine learning agents with LangGraph.",
    )

    assert [item.id for item in plan.project_items] == [ai_project.id, generic_project.id]


@pytest.mark.unit
def test_jd_tech_stack_overlap_ranks_matching_project_first() -> None:
    matching = _chunk(
        ExperienceCategory.PROJECT,
        "Matching Project",
        chunk_id=1,
        tech_stack=["PostgreSQL", "FastAPI"],
    )
    unrelated = _chunk(
        ExperienceCategory.PROJECT,
        "Unrelated Project",
        chunk_id=2,
        tech_stack=["Figma"],
    )

    plan = select_resume_plan(
        _vault(),
        [unrelated, matching],
        DomainTag.SWE_BACKEND,
        "Hire a FastAPI and PostgreSQL backend engineer.",
    )

    assert [item.id for item in plan.project_items] == [matching.id, unrelated.id]


@pytest.mark.unit
def test_equal_scores_break_ties_by_title() -> None:
    beta = _chunk(ExperienceCategory.PROJECT, "Beta Project", chunk_id=1)
    alpha = _chunk(ExperienceCategory.PROJECT, "Alpha Project", chunk_id=2)

    plan = select_resume_plan(
        _vault(),
        [beta, alpha],
        DomainTag.SWE_BACKEND,
        "No matching keywords.",
    )

    assert [item.title for item in plan.project_items] == ["Alpha Project", "Beta Project"]


@pytest.mark.unit
def test_selected_chunk_ids_match_included_chunks_exactly() -> None:
    chunks = [
        _chunk(ExperienceCategory.PROJECT, "Project", chunk_id=1),
        _chunk(ExperienceCategory.INTERNSHIP, "Internship", chunk_id=2),
        _chunk(ExperienceCategory.CERTIFICATION, "Certification", chunk_id=3),
        _chunk(ExperienceCategory.ACHIEVEMENT, "Achievement", chunk_id=4),
        _chunk(ExperienceCategory.PROJECT, "Inactive", chunk_id=5, is_active=False),
        _chunk(ExperienceCategory.SKILL_STORY, "Story", chunk_id=6),
    ]

    plan = select_resume_plan(
        _vault(),
        chunks,
        DomainTag.FULLSTACK,
        "React and FastAPI.",
    )

    included = [
        *(item.id for item in plan.experience_items),
        *(item.id for item in plan.project_items),
        *(item.id for item in plan.certification_items),
    ]
    assert plan.selected_chunk_ids == included
    assert set(plan.selected_chunk_ids) == {UUID(int=1), UUID(int=2), UUID(int=3), UUID(int=4)}


@pytest.mark.unit
def test_plan_type_rejects_unknown_fields() -> None:
    with pytest.raises(ValueError):
        TailoredResumePlan(
            resume_track=ResumeTrack.SWE_BACKEND,
            degree_legal_title=DEGREE_TITLE,
            coursework=[],
            skill_sections=[],
            pin_coding_profiles=True,
            coding_profiles=[],
            experience_items=[],
            project_items=[],
            certification_items=[],
            selected_chunk_ids=[],
            fabricated_skill="Rust",
        )

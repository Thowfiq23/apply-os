"""Offline unit tests for deterministic domain classification and hybrid fit scoring."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from uuid import UUID

import pytest

from apply_os.domain.models import (
    DomainTag,
    ExperienceCategory,
    ExperienceChunkModel,
    PreferencesJson,
)
from apply_os.scoring.matcher import (
    build_profile_summary_text,
    classify_domain_tag,
    compute_hybrid_fit_score,
)
from tests.unit.domain_factories import make_preferences, make_vault

_NEUTRAL_JD = (
    "Design, build, and ship reliable software. Collaborate with product managers "
    "and designers, communicate clearly, and solve ambiguous problems. "
    "Bachelor's degree in any engineering discipline."
)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("title", "jd_text", "expected"),
    [
        (
            "Backend Software Engineer",
            "Build REST APIs and microservices with Python, PostgreSQL, and Redis.",
            DomainTag.SWE_BACKEND,
        ),
        (
            "Full Stack Developer",
            "Ship React interfaces backed by Node.js services.",
            DomainTag.FULLSTACK,
        ),
        (
            "Machine Learning Engineer (LLM / Agentic Systems)",
            "Build RAG agents with PyTorch and LangGraph.",
            DomainTag.AI_ML_AGENTIC,
        ),
        (
            "Data Engineer",
            "Own Spark, Airflow, dbt, and ETL pipelines into our data warehouse.",
            DomainTag.DATA_ENGINEERING,
        ),
        ("Software Engineer", _NEUTRAL_JD, DomainTag.SWE_GENERAL),
        ("Frontend Engineer", "Build accessible React interfaces.", DomainTag.FULLSTACK),
        (
            "AI/ML Engineer",
            "Train deep learning models and deploy them to production.",
            DomainTag.AI_ML_AGENTIC,
        ),
        ("", "", DomainTag.SWE_GENERAL),
        (
            "Software Engineer",
            "Build ETL pipelines with Airflow, dbt, Spark, and a data warehouse.",
            DomainTag.DATA_ENGINEERING,
        ),
        (
            "Software Development Engineer",
            "Our backend teams own REST API services and distributed systems.",
            DomainTag.SWE_BACKEND,
        ),
        (
            "Analytics Engineer",
            "Model warehouse data with dbt and Snowflake.",
            DomainTag.DATA_ENGINEERING,
        ),
    ],
)
def test_classify_domain_tag(title: str, jd_text: str, expected: DomainTag) -> None:
    assert classify_domain_tag(title, jd_text) is expected


@pytest.mark.unit
def test_title_signals_take_priority_over_a_heavily_ai_focused_jd() -> None:
    jd_text = "Machine learning, deep learning, PyTorch, LLMs, agentic workflows, " * 20

    assert classify_domain_tag("Backend Engineer", jd_text) is DomainTag.SWE_BACKEND


@pytest.mark.unit
def test_ambiguous_title_ties_fall_back_to_general() -> None:
    assert (
        classify_domain_tag("Backend and Machine Learning Engineer", _NEUTRAL_JD)
        is DomainTag.SWE_GENERAL
    )


@pytest.mark.unit
def test_ambiguous_jd_ties_fall_back_to_general() -> None:
    jd_text = "Work on backend systems and machine learning models."

    assert classify_domain_tag("Software Engineer", jd_text) is DomainTag.SWE_GENERAL


@pytest.mark.unit
def test_classifier_is_case_insensitive() -> None:
    assert classify_domain_tag("DATA ENGINEER", "SPARK AND AIRFLOW") is DomainTag.DATA_ENGINEERING
    assert classify_domain_tag("backend engineer", "REST APIs") is DomainTag.SWE_BACKEND


@pytest.mark.unit
def test_classifier_ignores_short_tokens_inside_longer_words() -> None:
    # "ai" and "rag" must not match inside "said", "storage", or "average".
    jd_text = "The manager said storage averages are fine."

    assert classify_domain_tag("Software Engineer", jd_text) is DomainTag.SWE_GENERAL


@pytest.mark.unit
def test_hybrid_fit_score_reaches_exactly_100_for_a_perfect_preference_match() -> None:
    preferences = make_preferences(
        target_domains=[DomainTag.SWE_BACKEND],
        preferred_locations=["Bengaluru", "Remote"],
        remote_ok=True,
    )

    score = compute_hybrid_fit_score(
        cosine_similarity=1.0,
        fts_rank=1.0,
        domain_tag=DomainTag.SWE_BACKEND,
        preferences=preferences,
        is_remote=True,
        location="Remote",
    )

    assert score == 100.0


@pytest.mark.unit
def test_hybrid_fit_score_reaches_exactly_0_for_the_worst_case() -> None:
    preferences = make_preferences(
        target_domains=[DomainTag.SWE_BACKEND],
        preferred_locations=["Bengaluru"],
        remote_ok=False,
    )

    score = compute_hybrid_fit_score(
        cosine_similarity=-1.0,
        fts_rank=0.0,
        domain_tag=DomainTag.DATA_ENGINEERING,
        preferences=preferences,
        is_remote=True,
        location="Remote",
    )

    assert score == 0.0


@pytest.mark.unit
def test_hybrid_fit_score_combines_weighted_signals() -> None:
    preferences = make_preferences(
        target_domains=[DomainTag.DATA_ENGINEERING],
        preferred_locations=["Bengaluru"],
        remote_ok=False,
    )

    score = compute_hybrid_fit_score(
        cosine_similarity=0.5,
        fts_rank=0.5,
        domain_tag=DomainTag.DATA_ENGINEERING,
        preferences=preferences,
        is_remote=False,
        location="Bengaluru, India",
    )

    # cosine 0.5 -> 0.75 normalized; all three preference signals are perfect.
    assert score == pytest.approx(100.0 * (0.65 * 0.75 + 0.25 * 0.5 + 0.10))


@pytest.mark.unit
def test_target_domain_preference_adds_a_fixed_boost() -> None:
    preferences: PreferencesJson = make_preferences(
        target_domains=[DomainTag.SWE_BACKEND],
        preferred_locations=["Chennai"],
        remote_ok=False,
    )

    aligned = compute_hybrid_fit_score(
        cosine_similarity=0.5,
        fts_rank=0.0,
        domain_tag=DomainTag.SWE_BACKEND,
        preferences=preferences,
        is_remote=False,
        location="Chennai",
    )
    unaligned = compute_hybrid_fit_score(
        cosine_similarity=0.5,
        fts_rank=0.0,
        domain_tag=DomainTag.DATA_ENGINEERING,
        preferences=preferences,
        is_remote=False,
        location="Chennai",
    )

    assert aligned - unaligned == pytest.approx(6.0)


@pytest.mark.unit
def test_location_preference_matching_is_case_insensitive() -> None:
    preferences = make_preferences(
        target_domains=[DomainTag.SWE_BACKEND],
        preferred_locations=["Bengaluru"],
        remote_ok=True,
    )

    lower = compute_hybrid_fit_score(
        cosine_similarity=0.0,
        fts_rank=0.0,
        domain_tag=DomainTag.SWE_BACKEND,
        preferences=preferences,
        is_remote=False,
        location="bengaluru, india",
    )
    unknown = compute_hybrid_fit_score(
        cosine_similarity=0.0,
        fts_rank=0.0,
        domain_tag=DomainTag.SWE_BACKEND,
        preferences=preferences,
        is_remote=False,
        location="Pune",
    )

    assert lower - unknown == pytest.approx(4.0)


@pytest.mark.unit
def test_remote_job_is_penalized_when_remote_is_not_ok() -> None:
    preferences = make_preferences(
        target_domains=[DomainTag.SWE_BACKEND],
        preferred_locations=["Remote"],
        remote_ok=False,
    )

    score = compute_hybrid_fit_score(
        cosine_similarity=0.0,
        fts_rank=0.0,
        domain_tag=DomainTag.SWE_BACKEND,
        preferences=preferences,
        is_remote=True,
        location="Remote",
    )

    # 0.65 * 0.5 cosine + 0.10 * 0.6 domain preference; location contributes 0.
    assert score == pytest.approx(100.0 * (0.65 * 0.5 + 0.10 * 0.6))


@pytest.mark.unit
def test_unknown_location_is_neutral() -> None:
    preferences = make_preferences(target_domains=[DomainTag.SWE_BACKEND], remote_ok=True)

    known = compute_hybrid_fit_score(
        cosine_similarity=0.0,
        fts_rank=0.0,
        domain_tag=DomainTag.SWE_BACKEND,
        preferences=preferences,
        is_remote=False,
        location="Bengaluru",
    )
    unknown = compute_hybrid_fit_score(
        cosine_similarity=0.0,
        fts_rank=0.0,
        domain_tag=DomainTag.SWE_BACKEND,
        preferences=preferences,
        is_remote=False,
        location=None,
    )

    assert known - unknown == pytest.approx(2.0)


@pytest.mark.unit
def test_non_finite_and_out_of_range_inputs_are_clamped() -> None:
    preferences = make_preferences(
        target_domains=[DomainTag.SWE_BACKEND],
        preferred_locations=["Remote"],
        remote_ok=True,
    )

    clamped_high = compute_hybrid_fit_score(
        cosine_similarity=5.0,
        fts_rank=9.0,
        domain_tag=DomainTag.SWE_BACKEND,
        preferences=preferences,
        is_remote=True,
        location="Remote",
    )
    nan_score = compute_hybrid_fit_score(
        cosine_similarity=math.nan,
        fts_rank=math.nan,
        domain_tag=DomainTag.SWE_BACKEND,
        preferences=preferences,
        is_remote=True,
        location="Remote",
    )

    assert clamped_high == 100.0
    assert 0.0 <= nan_score <= 100.0
    assert nan_score == pytest.approx(100.0 * (0.65 * 0.5 + 0.10))


@pytest.mark.unit
def test_hybrid_fit_score_is_always_within_bounds() -> None:
    preferences = make_preferences(target_domains=list(DomainTag))

    for cosine in (-2.0, -1.0, -0.25, 0.0, 0.5, 1.0, 2.0):
        for fts in (-1.0, 0.0, 0.5, 1.0, 2.0):
            for domain in DomainTag:
                for remote in (False, True):
                    score = compute_hybrid_fit_score(
                        cosine_similarity=cosine,
                        fts_rank=fts,
                        domain_tag=domain,
                        preferences=preferences,
                        is_remote=remote,
                        location=None,
                    )
                    assert 0.0 <= score <= 100.0


def _make_chunk(
    *,
    title: str,
    content: str,
    track: str = "swe_backend",
    is_active: bool = True,
    tech_stack: list[str] | None = None,
    metrics: list[dict[str, str | int | float | bool | None]] | None = None,
    created_at: datetime | None = None,
) -> ExperienceChunkModel:
    return ExperienceChunkModel(
        id=UUID(int=sum(ord(character) for character in title) + len(title)),
        category=ExperienceCategory.PROJECT,
        title=title,
        organization="Acme",
        date_range="2025",
        tech_stack=tech_stack or ["Python"],
        track_tags=[track],
        content=content,
        metrics_json=metrics or [],
        is_active=is_active,
        created_at=created_at or datetime(2026, 1, 1, tzinfo=UTC),
    )


@pytest.mark.unit
def test_profile_summary_includes_verified_profile_and_active_chunks() -> None:
    vault = make_vault()
    chunks = [
        _make_chunk(
            title="ApplyOS",
            content="Built a deterministic job application agent.",
            tech_stack=["Python", "FastAPI"],
            metrics=[{"applications": 25, "latency_ms": 120.5}],
        ),
        _make_chunk(title="Hidden", content="Inactive work.", is_active=False),
    ]

    summary = build_profile_summary_text(vault, chunks)

    assert "B.Tech in Artificial Intelligence and Data Science" in summary
    assert "Example Institute of Technology" in summary
    assert "Python" in summary
    assert "ApplyOS" in summary
    assert "applications=25" in summary
    assert "latency_ms=120.5" in summary
    assert "Hidden" not in summary
    assert "Inactive work." not in summary


@pytest.mark.unit
def test_profile_summary_is_order_independent_and_canonical() -> None:
    vault = make_vault()
    first = _make_chunk(title="Alpha", content="First project.")
    second = _make_chunk(title="Beta", content="Second project.")

    summary_a = build_profile_summary_text(vault, [first, second])
    summary_b = build_profile_summary_text(vault, [second, first])

    assert summary_a == summary_b
    assert summary_a.index("Alpha") < summary_a.index("Beta")


@pytest.mark.unit
def test_profile_summary_works_without_chunks() -> None:
    summary = build_profile_summary_text(make_vault(), [])

    assert "Candidate: Ada Lovelace" in summary
    assert "Degree: B.Tech in Artificial Intelligence and Data Science" in summary

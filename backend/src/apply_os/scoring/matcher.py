"""Pure domain-tag classification and hybrid fit scoring.

Everything in this module is deterministic and side-effect free: no network,
database, browser, filesystem, or clock access. That keeps scoring unit-testable
offline while repositories handle persistence.
"""

from __future__ import annotations

import math
import re
from functools import lru_cache
from typing import TYPE_CHECKING, Final

from apply_os.domain.models import DomainTag

if TYPE_CHECKING:
    from collections.abc import Sequence

    from apply_os.domain.models import (
        ExperienceChunkModel,
        PreferencesJson,
        UserVaultModel,
    )

__all__ = [
    "build_profile_summary_text",
    "classify_domain_tag",
    "compute_hybrid_fit_score",
]

# Distinctive phrases carry more weight than generic technology mentions.
_Keyword = tuple[str, float]
_KEYWORDS: Final[dict[DomainTag, tuple[_Keyword, ...]]] = {
    DomainTag.SWE_BACKEND: (
        ("backend", 2.0),
        ("back end", 2.0),
        ("back-end", 2.0),
        ("api engineer", 2.0),
        ("api developer", 2.0),
        ("golang developer", 2.0),
        ("go developer", 2.0),
        ("rest api", 1.5),
        ("microservice", 1.5),
        ("microservices", 1.5),
        ("distributed systems", 1.5),
        ("server side", 1.5),
        ("server-side", 1.5),
        ("java developer", 1.5),
        ("spring boot", 1.0),
        ("django", 1.0),
        ("fastapi", 1.0),
        ("grpc", 1.0),
        ("message queue", 1.0),
        ("redis", 0.5),
    ),
    DomainTag.FULLSTACK: (
        ("full stack", 2.0),
        ("fullstack", 2.0),
        ("full-stack", 2.0),
        ("frontend", 1.5),
        ("front-end", 1.5),
        ("front end", 1.5),
        ("mern", 1.5),
        ("web developer", 1.5),
        ("web engineer", 1.5),
        ("ui engineer", 1.5),
        ("react", 1.0),
        ("next.js", 1.0),
        ("nextjs", 1.0),
        ("angular", 1.0),
        ("vue", 1.0),
        ("typescript", 0.5),
    ),
    DomainTag.AI_ML_AGENTIC: (
        ("machine learning", 2.0),
        ("ml engineer", 2.0),
        ("ai engineer", 2.0),
        ("artificial intelligence", 2.0),
        ("data scientist", 2.0),
        ("generative ai", 2.0),
        ("genai", 2.0),
        ("applied ai", 2.0),
        ("deep learning", 1.5),
        ("nlp", 1.5),
        ("natural language processing", 1.5),
        ("computer vision", 1.5),
        ("agentic", 1.5),
        ("rag", 1.5),
        ("mlops", 1.5),
        ("recommendation systems", 1.5),
        ("reinforcement learning", 1.5),
        ("llm", 1.0),
        ("llms", 1.0),
        ("langgraph", 1.0),
        ("pytorch", 1.0),
        ("tensorflow", 1.0),
        ("scikit-learn", 1.0),
    ),
    DomainTag.DATA_ENGINEERING: (
        ("data engineer", 2.0),
        ("data engineering", 2.0),
        ("analytics engineer", 2.0),
        ("data pipeline", 1.5),
        ("data pipelines", 1.5),
        ("etl", 1.5),
        ("elt", 1.5),
        ("data warehouse", 1.5),
        ("data warehousing", 1.5),
        ("data lake", 1.5),
        ("big data", 1.5),
        ("data platform", 1.5),
        ("stream processing", 1.5),
        ("sql pipelines", 1.5),
        ("spark", 1.0),
        ("pyspark", 1.0),
        ("airflow", 1.0),
        ("dbt", 1.0),
        ("snowflake", 1.0),
        ("databricks", 1.0),
        ("kafka", 1.0),
    ),
}

_MAX_HITS_PER_PHRASE = 3


@lru_cache(maxsize=256)
def _phrase_pattern(phrase: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![a-z0-9]){re.escape(phrase)}(?![a-z0-9])")


def _score_text(text: str) -> dict[DomainTag, float]:
    normalized = text.casefold()
    scores: dict[DomainTag, float] = {}
    for domain, keywords in _KEYWORDS.items():
        total = 0.0
        for phrase, weight in keywords:
            hits = len(_phrase_pattern(phrase).findall(normalized))
            if hits:
                total += weight * min(hits, _MAX_HITS_PER_PHRASE)
        scores[domain] = total
    return scores


def _unique_best(scores: dict[DomainTag, float]) -> DomainTag | None:
    best = max(scores.values())
    if best <= 0.0:
        return None
    winners = [domain for domain, score in scores.items() if score == best]
    if len(winners) != 1:
        return None
    return winners[0]


def classify_domain_tag(title: str, jd_text: str) -> DomainTag:
    """Classify a job into a resume track domain.

    Title matches always outrank JD-body matches. If the title is ambiguous
    (two domains tie) or empty, the JD body is used. Any remaining tie falls back
    to :attr:`DomainTag.SWE_GENERAL` deterministically.
    """
    title_scores = _score_text(title)
    if max(title_scores.values()) > 0.0:
        return _unique_best(title_scores) or DomainTag.SWE_GENERAL

    jd_scores = _score_text(jd_text)
    return _unique_best(jd_scores) or DomainTag.SWE_GENERAL


_COSINE_WEIGHT: Final = 0.65
_FTS_WEIGHT: Final = 0.25
_PREFERENCE_WEIGHT: Final = 0.10
_DOMAIN_PREFERENCE_SHARE: Final = 0.60
_LOCATION_PREFERENCE_SHARE: Final = 0.40
_UNKNOWN_LOCATION_ALIGNMENT: Final = 0.50


def _clamp_finite(value: float, *, minimum: float, maximum: float) -> float:
    if math.isnan(value):
        return 0.0
    if math.isinf(value):
        return minimum if value < 0.0 else maximum
    return min(maximum, max(minimum, value))


def _location_alignment(
    preferences: PreferencesJson,
    *,
    is_remote: bool,
    location: str | None,
) -> float:
    if is_remote or (location is not None and "remote" in location.casefold()):
        return 1.0 if preferences.remote_ok else 0.0

    if location is None or not location.strip():
        return _UNKNOWN_LOCATION_ALIGNMENT

    normalized_location = location.casefold()
    for preferred in preferences.preferred_locations:
        candidate = preferred.strip().casefold()
        if candidate and candidate != "remote" and candidate in normalized_location:
            return 1.0
    return 0.0


def compute_hybrid_fit_score(
    cosine_similarity: float,
    fts_rank: float,
    domain_tag: DomainTag,
    preferences: PreferencesJson,
    is_remote: bool,
    location: str | None,
) -> float:
    """Combine vector, full-text, and preference signals into ``[0, 100]``.

    Weights: 0.65 normalized cosine, 0.25 normalized FTS rank, 0.10 preference
    alignment. Cosine is mapped from ``[-1, 1]`` to ``[0, 1]``; FTS is clamped to
    ``[0, 1]``. Preference alignment is 60% target-domain match and 40%
    remote/location match.
    """
    cosine = _clamp_finite(cosine_similarity, minimum=-1.0, maximum=1.0)
    normalized_cosine = (cosine + 1.0) / 2.0
    normalized_fts = _clamp_finite(fts_rank, minimum=0.0, maximum=1.0)

    domain_alignment = 1.0 if domain_tag in preferences.target_domains else 0.0
    location_alignment = _location_alignment(
        preferences,
        is_remote=is_remote,
        location=location,
    )
    preference_alignment = (
        _DOMAIN_PREFERENCE_SHARE * domain_alignment
        + _LOCATION_PREFERENCE_SHARE * location_alignment
    )

    raw_score = 100.0 * (
        _COSINE_WEIGHT * normalized_cosine
        + _FTS_WEIGHT * normalized_fts
        + _PREFERENCE_WEIGHT * preference_alignment
    )
    return round(_clamp_finite(raw_score, minimum=0.0, maximum=100.0), 2)


def _format_number(value: float) -> str:
    return f"{value:g}"


def _format_metric(metric: dict[str, str | int | float | bool | None]) -> str:
    return ", ".join(f"{key}={metric[key]}" for key in sorted(metric))


def _chunk_sort_key(chunk: ExperienceChunkModel) -> tuple[str, str, str]:
    return (
        chunk.title.casefold(),
        (chunk.organization or "").casefold(),
        str(chunk.id),
    )


def build_profile_summary_text(
    vault: UserVaultModel,
    chunks: Sequence[ExperienceChunkModel],
) -> str:
    """Build canonical profile-level text for JD matching.

    Only active chunks are included. Chunks are sorted deterministically by
    title, organization, and id so the summary does not depend on query order.
    """
    profile = vault.profile_json
    lines = [
        f"Candidate: {vault.full_name}",
        f"Degree: {profile.degree_legal_title}",
        f"Institution: {profile.institution}",
        f"CGPA: {_format_number(profile.cgpa)}/{_format_number(profile.cgpa_scale)}",
        f"Graduation year: {profile.expected_graduation_year}",
        f"Current student: {'yes' if profile.is_current_student else 'no'}",
        (f"Available for full-time now: {'yes' if profile.available_for_full_time_now else 'no'}"),
        f"Requires sponsorship: {'yes' if profile.requires_sponsorship else 'no'}",
        f"Work authorization: {', '.join(profile.work_authorized_countries)}",
    ]

    skill_lines = [
        f"{category}: {', '.join(skills)}"
        for category, skills in sorted(profile.skills_by_category.items())
        if skills
    ]
    if skill_lines:
        lines.append(f"Skills: {' | '.join(skill_lines)}")

    for chunk in sorted((item for item in chunks if item.is_active), key=_chunk_sort_key):
        parts = [chunk.category.value, chunk.title]
        if chunk.organization:
            parts.append(chunk.organization)
        if chunk.date_range:
            parts.append(chunk.date_range)
        if chunk.tech_stack:
            parts.append(f"Tech: {', '.join(chunk.tech_stack)}")
        if chunk.content.strip():
            parts.append(chunk.content.strip())
        metric_text = "; ".join(
            rendered for metric in chunk.metrics_json if (rendered := _format_metric(metric))
        )
        if metric_text:
            parts.append(f"Metrics: {metric_text}")
        lines.append(f"Experience: {' | '.join(parts)}")

    return "\n".join(lines)

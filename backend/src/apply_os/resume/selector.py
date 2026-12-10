"""Pure track-aware resume selection.

Selection is deterministic and side-effect free: it only reorders or filters
verified facts already stored in ``user_vault`` and ``experience_chunks``. It
never calls an LLM, reads the filesystem, or queries a database.
"""

from __future__ import annotations

import math
import re
from typing import TYPE_CHECKING
from uuid import UUID  # noqa: TC003  # Pydantic resolves this annotation at runtime

from pydantic import Field

from apply_os.domain.models import (
    CodingProfile,
    DomainTag,
    ExperienceCategory,
    ExperienceChunkModel,
    ResumeTrack,
    StrictModel,
    UserVaultModel,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

__all__ = [
    "TailoredResumePlan",
    "resolve_resume_track",
    "select_resume_plan",
]

_DIRECT_TRACKS: dict[DomainTag, ResumeTrack] = {
    DomainTag.SWE_BACKEND: ResumeTrack.SWE_BACKEND,
    DomainTag.FULLSTACK: ResumeTrack.FULLSTACK,
    DomainTag.AI_ML_AGENTIC: ResumeTrack.AI_ML_AGENTIC,
    DomainTag.DATA_ENGINEERING: ResumeTrack.DATA_ENGINEERING,
}

_TRACK_PRIORITY: tuple[ResumeTrack, ...] = (
    ResumeTrack.SWE_BACKEND,
    ResumeTrack.FULLSTACK,
    ResumeTrack.AI_ML_AGENTIC,
    ResumeTrack.DATA_ENGINEERING,
)

_TRACK_KEYWORDS: dict[ResumeTrack, dict[str, float]] = {
    ResumeTrack.SWE_BACKEND: {
        "backend": 2.0,
        "back-end": 2.0,
        "back end": 2.0,
        "api": 1.0,
        "apis": 1.0,
        "microservice": 2.0,
        "microservices": 2.0,
        "distributed systems": 3.0,
        "fastapi": 2.0,
        "flask": 2.0,
        "django": 2.0,
        "spring boot": 2.0,
        "node.js": 1.5,
        "sql": 1.0,
        "postgresql": 1.5,
        "redis": 1.5,
        "docker": 1.0,
        "kubernetes": 1.5,
        "grpc": 1.5,
        "message queue": 2.0,
        "kafka": 1.5,
        "server": 1.0,
    },
    ResumeTrack.FULLSTACK: {
        "full stack": 3.0,
        "fullstack": 3.0,
        "frontend": 2.0,
        "front-end": 2.0,
        "front end": 2.0,
        "react": 2.0,
        "next.js": 2.0,
        "typescript": 1.5,
        "javascript": 1.5,
        "tailwind": 1.5,
        "vue": 1.5,
        "angular": 1.5,
        "html": 1.0,
        "css": 1.0,
        "ui": 1.0,
        "ux": 1.0,
        "end-to-end": 1.5,
        "web application": 2.0,
        "web applications": 2.0,
    },
    ResumeTrack.AI_ML_AGENTIC: {
        "machine learning": 3.0,
        "deep learning": 3.0,
        "llm": 2.0,
        "llms": 2.0,
        "agent": 2.0,
        "agents": 2.0,
        "agentic": 3.0,
        "rag": 2.5,
        "langgraph": 2.5,
        "langchain": 2.0,
        "openai": 1.5,
        "pytorch": 2.0,
        "tensorflow": 2.0,
        "nlp": 2.0,
        "computer vision": 2.5,
        "embedding": 1.5,
        "embeddings": 1.5,
        "vector database": 2.0,
        "prompt engineering": 2.0,
        "generative ai": 2.5,
        "model": 1.0,
    },
    ResumeTrack.DATA_ENGINEERING: {
        "data engineering": 3.0,
        "etl": 2.5,
        "elt": 2.5,
        "pipeline": 2.0,
        "pipelines": 2.0,
        "airflow": 2.5,
        "spark": 2.0,
        "dbt": 2.5,
        "warehouse": 2.0,
        "snowflake": 2.0,
        "bigquery": 2.0,
        "data modeling": 2.5,
        "data warehouse": 2.5,
        "analytics": 1.5,
        "hadoop": 1.5,
        "databricks": 2.0,
        "data quality": 1.5,
        "data pipelines": 2.5,
    },
}

_KEYWORD_PATTERNS: dict[ResumeTrack, tuple[tuple[re.Pattern[str], float], ...]] = {
    track: tuple(
        (
            re.compile(
                rf"(?<![a-z0-9]){re.escape(keyword)}(?![a-z0-9])",
                re.IGNORECASE,
            ),
            weight,
        )
        for keyword, weight in keywords.items()
    )
    for track, keywords in _TRACK_KEYWORDS.items()
}

_TOKEN_PATTERN = re.compile(r"[a-z0-9][a-z0-9+#.]*")
_TITLE_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "at",
        "for",
        "in",
        "of",
        "on",
        "the",
        "to",
        "with",
    }
)


class TailoredResumePlan(StrictModel):
    """Strict, fully grounded resume plan consumed by the Typst template."""

    resume_track: ResumeTrack
    degree_legal_title: str
    coursework: list[str]
    skill_sections: list[tuple[str, list[str]]]
    pin_coding_profiles: bool
    coding_profiles: list[CodingProfile]
    experience_items: list[ExperienceChunkModel]
    project_items: list[ExperienceChunkModel] = Field(max_length=4)
    certification_items: list[ExperienceChunkModel]
    selected_chunk_ids: list[UUID]


def resolve_resume_track(domain_tag: DomainTag, jd_text: str) -> ResumeTrack:
    """Map a job domain to a resume preset, scoring ``swe_general`` JDs."""
    direct = _DIRECT_TRACKS.get(domain_tag)
    if direct is not None:
        return direct

    haystack = jd_text.casefold()
    scores = {
        track: sum(
            len(pattern.findall(haystack)) * weight for pattern, weight in _KEYWORD_PATTERNS[track]
        )
        for track in _TRACK_PRIORITY
    }

    best_track = ResumeTrack.SWE_BACKEND
    best_score = scores[best_track]
    for track in _TRACK_PRIORITY[1:]:
        if scores[track] > best_score:
            best_track = track
            best_score = scores[track]
    return best_track


def _rank_chunks(
    chunks: Sequence[ExperienceChunkModel],
    resume_track: ResumeTrack,
    jd_text: str,
    chunk_scores: Mapping[UUID, float] | None,
) -> list[ExperienceChunkModel]:
    jd_lower = jd_text.casefold()
    jd_tokens = {
        token for token in _TOKEN_PATTERN.findall(jd_lower) if token not in _TITLE_STOPWORDS
    }

    def score(chunk: ExperienceChunkModel) -> float:
        semantic = 0.0
        if chunk_scores is not None:
            raw = float(chunk_scores.get(chunk.id, 0.0))
            if math.isfinite(raw):
                semantic = raw
        track_boost = 1.0 if resume_track in chunk.track_tags else 0.0
        tech_matches = sum(
            1
            for tech in chunk.tech_stack
            if re.search(
                rf"(?<![a-z0-9]){re.escape(tech.casefold())}(?![a-z0-9])",
                jd_lower,
            )
        )
        title_tokens = {
            token
            for token in _TOKEN_PATTERN.findall(chunk.title.casefold())
            if token not in _TITLE_STOPWORDS
        }
        title_matches = len(title_tokens & jd_tokens)
        return semantic + track_boost + (0.25 * tech_matches) + (0.10 * title_matches)

    return sorted(
        chunks,
        key=lambda chunk: (-score(chunk), chunk.title.casefold(), str(chunk.id)),
    )


def select_resume_plan(
    vault: UserVaultModel,
    chunks: Sequence[ExperienceChunkModel],
    domain_tag: DomainTag,
    jd_text: str,
    chunk_scores: Mapping[UUID, float] | None = None,
    max_projects: int = 4,
) -> TailoredResumePlan:
    """Select verified resume content for the resolved track."""
    if max_projects < 0:
        raise ValueError("max_projects must be non-negative")
    project_limit = min(max_projects, 4)

    resume_track = resolve_resume_track(domain_tag, jd_text)
    profile = vault.profile_json

    coursework = list(profile.track_coursework[resume_track])
    skill_sections: list[tuple[str, list[str]]] = []
    for category in profile.track_skill_order[resume_track]:
        skills = list(profile.skills_by_category.get(category, []))
        if skills:
            skill_sections.append((category, skills))

    active_chunks = [chunk for chunk in chunks if chunk.is_active]
    ranked = _rank_chunks(active_chunks, resume_track, jd_text, chunk_scores)

    experience_items = [
        chunk
        for chunk in ranked
        if chunk.category in (ExperienceCategory.WORK, ExperienceCategory.INTERNSHIP)
    ]
    project_items = [chunk for chunk in ranked if chunk.category is ExperienceCategory.PROJECT][
        :project_limit
    ]
    certification_items = [
        chunk
        for chunk in ranked
        if chunk.category in (ExperienceCategory.CERTIFICATION, ExperienceCategory.ACHIEVEMENT)
    ]

    selected_chunk_ids = [
        *(chunk.id for chunk in experience_items),
        *(chunk.id for chunk in project_items),
        *(chunk.id for chunk in certification_items),
    ]

    return TailoredResumePlan(
        resume_track=resume_track,
        degree_legal_title=profile.degree_legal_title,
        coursework=coursework,
        skill_sections=skill_sections,
        pin_coding_profiles=resume_track in (ResumeTrack.SWE_BACKEND, ResumeTrack.FULLSTACK),
        coding_profiles=list(profile.coding_profiles),
        experience_items=experience_items,
        project_items=project_items,
        certification_items=certification_items,
        selected_chunk_ids=selected_chunk_ids,
    )

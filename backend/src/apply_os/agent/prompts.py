"""Track-aware prompt construction for grounded creative Q&A."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from apply_os.domain.models import ResumeTrack

if TYPE_CHECKING:
    from collections.abc import Sequence

    from apply_os.agent.state import CreativeQuestion
    from apply_os.domain.models import ExperienceChunkModel

__all__ = [
    "POSITIONING_HINTS",
    "build_creative_system_prompt",
    "build_creative_user_prompt",
    "positioning_hint",
    "select_context_chunks",
]

POSITIONING_HINTS: dict[ResumeTrack, str] = {
    ResumeTrack.SWE_BACKEND: (
        "Frame engineering impact around API latency, concurrency, schema design, "
        "automated testing, debugging, and deployment stability."
    ),
    ResumeTrack.FULLSTACK: (
        "Frame engineering impact around API latency, concurrency, schema design, "
        "automated testing, debugging, and deployment stability."
    ),
    ResumeTrack.AI_ML_AGENTIC: (
        "Frame engineering impact around evaluation metrics, retrieval accuracy, "
        "data pipeline integrity, token/cost efficiency, and deterministic "
        "production guardrails."
    ),
    ResumeTrack.DATA_ENGINEERING: (
        "Frame engineering impact around evaluation metrics, retrieval accuracy, "
        "data pipeline integrity, token/cost efficiency, and deterministic "
        "production guardrails."
    ),
}


def positioning_hint(track: ResumeTrack) -> str:
    return POSITIONING_HINTS[track]


def build_creative_system_prompt(track: ResumeTrack) -> str:
    return (
        "You are ApplyOS's grounded creative-question writer. "
        f"Track positioning: {positioning_hint(track)} "
        "Use ONLY facts present in the supplied experience chunks. "
        "Never invent employers, skills, dates, metrics, years of experience, or degrees. "
        "Return strict JSON with keys angle, answer, cited_chunk_ids, confidence. "
        "confidence must be between 0 and 1 and reflect how strongly the chunks "
        "support the answer."
    )


def select_context_chunks(
    chunks: Sequence[ExperienceChunkModel],
    track: ResumeTrack,
    *,
    limit: int = 3,
) -> list[ExperienceChunkModel]:
    ranked = [chunk for chunk in chunks if track in chunk.track_tags]
    remaining = [chunk for chunk in chunks if track not in chunk.track_tags]
    return (ranked + remaining)[:limit]


def build_creative_user_prompt(
    question: CreativeQuestion,
    chunks: Sequence[ExperienceChunkModel],
) -> str:
    payload = {
        "question": question.label,
        "control_type": question.control_type,
        "options": question.options,
        "max_length": question.max_length,
        "experience_chunks": [
            {
                "id": str(chunk.id),
                "title": chunk.title,
                "content": chunk.content,
            }
            for chunk in chunks
        ],
    }
    return json.dumps(payload, sort_keys=True, ensure_ascii=True, separators=(",", ":"))

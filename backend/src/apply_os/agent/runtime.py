"""Runtime-only dependencies for the application graph.

Nothing in this module is ever stored in :class:`ApplicationState`. Browser
handles, database sessions, LLM clients, embedders, and file sinks are injected
through this container so checkpoints remain msgpack-safe.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol, TypeVar

from pydantic import BaseModel, Field

from apply_os.domain.models import (
    ResumeTrack,
    StrictModel,
    TrackScope,
    UUIDValue,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from apply_os.browser.adapters import BrowserSession
    from apply_os.domain.models import ExperienceChunkModel, UserVaultModel
    from apply_os.llm.router import LLMRequest

__all__ = [
    "AgentRuntime",
    "CreativeAnswer",
    "JsonlTraceSink",
    "OtpCodeProvider",
    "QAMemoryCache",
    "QAMemoryMatch",
    "QuotaProbe",
    "ResumeArtifact",
    "ResumeService",
    "StructuredLLM",
    "TraceSink",
]

_ResponseT = TypeVar("_ResponseT", bound=BaseModel)


class ResumeArtifact(StrictModel):
    """Compiled, locally stored resume artifact produced before navigation."""

    resume_track: ResumeTrack
    resume_variant_hash: str = Field(
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    )
    pdf_path: str
    resume_text: str
    selected_chunk_ids: list[UUIDValue]


class QAMemoryMatch(StrictModel):
    """Approved Q&A memory row returned by a cosine-similarity cache."""

    canonical_question: str
    answer_text: str
    similarity: float = Field(ge=0, le=1)
    cited_chunk_ids: list[UUIDValue] = Field(default_factory=list)
    track_scope: str = TrackScope.ALL.value


class CreativeAnswer(StrictModel):
    """Strict JSON schema for the Tier-2 creative Q&A writer."""

    angle: str
    answer: str
    cited_chunk_ids: list[UUIDValue] = Field(default_factory=list)
    confidence: float = Field(ge=0, le=1)


class StructuredLLM(Protocol):
    """Minimal LLM surface consumed by the creative planning node."""

    async def complete_json(
        self,
        request: LLMRequest,
        response_model: type[_ResponseT],
    ) -> _ResponseT: ...


class ResumeService(Protocol):
    """Resolve a track, select chunks, compile Typst, and persist the PDF."""

    async def tailor(
        self,
        *,
        vault: UserVaultModel,
        track: ResumeTrack,
        chunks: Sequence[ExperienceChunkModel],
        output_dir: Path,
        jd_text: str,
    ) -> ResumeArtifact: ...


class QAMemoryCache(Protocol):
    """Cosine-similarity lookup over user-approved ``qa_memory`` rows."""

    async def lookup(
        self,
        *,
        question: str,
        track: ResumeTrack,
        min_similarity: float = 0.90,
    ) -> QAMemoryMatch | None: ...


class QuotaProbe(Protocol):
    """Cheap quota check performed before any LLM call."""

    async def can_spend(self, *, is_critical: bool = False) -> bool: ...


class OtpCodeProvider(Protocol):
    """Read-only OTP acquisition boundary (local IMAP or a test double)."""

    async def fetch_otp(self) -> str | None: ...


class TraceSink(Protocol):
    """Append one sanitized JSONL transition record."""

    async def write(self, record: Mapping[str, Any]) -> None: ...


class JsonlTraceSink:
    """Append-only JSONL sink safe for structured execution tracing."""

    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    async def write(self, record: Mapping[str, Any]) -> None:
        line = json.dumps(
            dict(record),
            sort_keys=True,
            ensure_ascii=True,
            separators=(",", ":"),
        )
        await asyncio.to_thread(self._append, line)

    def _append(self, line: str) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(f"{line}\n")


def _utc_now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class AgentRuntime:
    """Injected imperative shell shared by every graph node."""

    vault: UserVaultModel
    chunks: Sequence[ExperienceChunkModel]
    resume_service: ResumeService
    qa_cache: QAMemoryCache
    llm: StructuredLLM
    quota_probe: QuotaProbe
    browser: BrowserSession
    trace_sink: TraceSink
    artifact_dir: Path
    screenshot_dir: Path | None = None
    otp_provider: OtpCodeProvider | None = None
    clock: Callable[[], datetime] = _utc_now

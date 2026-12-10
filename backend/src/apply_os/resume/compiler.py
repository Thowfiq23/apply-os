"""Single-column, ATS-safe Typst resume compiler.

The compiler renders the deterministic Jinja2 template, verifies the immutable
legal degree title and every selected chunk, hashes the canonical Typst source,
and invokes the bundled Typst engine in-process. No external binary is spawned.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID  # noqa: TC003  # Pydantic resolves this annotation at runtime

import typst
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from pydantic import Field

from apply_os.domain.models import (
    ApplyErrorCode,
    ExperienceChunkModel,
    ResumeTrack,
    StrictModel,
    UserVaultModel,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from apply_os.resume.selector import TailoredResumePlan

__all__ = [
    "DEFAULT_TEMPLATE_PATH",
    "CompiledResumeResult",
    "TypstCompileError",
    "TypstResumeCompiler",
    "escape_typst",
    "save_pdf",
]

DEFAULT_TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "ats_clean.typ.j2"

_TYPST_SPECIAL_PATTERN = re.compile(r"([\\#$@*_<>\[\]`~])")
_TYPST_ESCAPE_REPLACEMENT = r"\\\1"


def escape_typst(value: str) -> str:
    """Escape Typst markup metacharacters with deterministic backslashes."""
    return _TYPST_SPECIAL_PATTERN.sub(_TYPST_ESCAPE_REPLACEMENT, value)


def _escape_filter(value: object) -> str:
    return escape_typst(str(value))


class TypstCompileError(RuntimeError):
    """Typed failure for template rendering, verification, or Typst compilation."""

    error_code: ApplyErrorCode = ApplyErrorCode.TYPST_COMPILE_ERROR

    def __init__(self, detail: str) -> None:
        self.detail = detail
        super().__init__(f"Typst resume compilation failed: {detail}")


class CompiledResumeResult(StrictModel):
    """Strict artifact returned to the graph and artifact uploader."""

    resume_track: ResumeTrack
    resume_variant_hash: str = Field(
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    )
    selected_chunk_ids: list[UUID]
    degree_legal_title: str
    rendered_typst_source: str
    pdf_bytes: bytes
    compile_duration_ms: int = Field(ge=0)


class TypstResumeCompiler:
    """Render and compile the ATS-safe single-column resume template."""

    def __init__(self, template_path: Path | None = None) -> None:
        self.template_path = (
            Path(template_path) if template_path is not None else DEFAULT_TEMPLATE_PATH
        )
        self._environment = Environment(
            loader=FileSystemLoader(str(self.template_path.parent)),
            autoescape=False,
            undefined=StrictUndefined,
            trim_blocks=True,
            lstrip_blocks=True,
            keep_trailing_newline=True,
        )
        self._environment.filters["escape_typst"] = _escape_filter

    def compile(
        self,
        vault: UserVaultModel,
        plan: TailoredResumePlan,
        chunks: Sequence[ExperienceChunkModel],
    ) -> CompiledResumeResult:
        """Render and compile synchronously, verifying all grounding invariants."""
        legal_title = vault.profile_json.degree_legal_title
        if plan.degree_legal_title != legal_title:
            raise TypstCompileError("resume plan degree_legal_title does not match user_vault")

        active_chunk_ids = {chunk.id for chunk in chunks if chunk.is_active}
        missing = [
            str(chunk_id)
            for chunk_id in plan.selected_chunk_ids
            if chunk_id not in active_chunk_ids
        ]
        if missing:
            raise TypstCompileError(
                "selected chunks are missing or inactive: " + ", ".join(missing)
            )

        started = time.perf_counter()
        try:
            template = self._environment.get_template(self.template_path.name)
            source = template.render(
                vault=vault,
                profile=vault.profile_json,
                plan=plan,
            )
        except Exception as exc:
            raise TypstCompileError(
                f"template rendering failed ({type(exc).__name__}): {exc}"
            ) from exc

        if legal_title not in source:
            raise TypstCompileError("degree_legal_title was stripped or altered during rendering")

        try:
            pdf_bytes = typst.compile(source.encode("utf-8"), ignore_system_fonts=True)
        except Exception as exc:
            raise TypstCompileError(
                f"typst compilation failed ({type(exc).__name__}): {exc}"
            ) from exc
        if not isinstance(pdf_bytes, bytes):
            raise TypstCompileError("typst compiler did not return PDF bytes")

        duration_ms = round((time.perf_counter() - started) * 1_000.0)
        return CompiledResumeResult(
            resume_track=plan.resume_track,
            resume_variant_hash=hashlib.sha256(source.encode("utf-8")).hexdigest(),
            selected_chunk_ids=list(plan.selected_chunk_ids),
            degree_legal_title=legal_title,
            rendered_typst_source=source,
            pdf_bytes=pdf_bytes,
            compile_duration_ms=max(0, duration_ms),
        )

    async def compile_async(
        self,
        vault: UserVaultModel,
        plan: TailoredResumePlan,
        chunks: Sequence[ExperienceChunkModel],
    ) -> CompiledResumeResult:
        """Offload rendering and CPU-bound compilation off the event loop."""
        return await asyncio.to_thread(self.compile, vault, plan, chunks)

    @staticmethod
    def save_pdf(result: CompiledResumeResult, output_dir: Path) -> Path:
        """Write the deterministic artifact filename used by the uploader."""
        return save_pdf(result, output_dir)


def save_pdf(result: CompiledResumeResult, output_dir: Path) -> Path:
    """Write ``{hash[:16]}_{track}.pdf`` and return the created path."""
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    output_path = destination / f"{result.resume_variant_hash[:16]}_{result.resume_track.value}.pdf"
    output_path.write_bytes(result.pdf_bytes)
    return output_path

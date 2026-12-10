"""Track-aware, zero-fabrication Typst resume generation."""

from __future__ import annotations

from apply_os.resume.compiler import (
    DEFAULT_TEMPLATE_PATH,
    CompiledResumeResult,
    TypstCompileError,
    TypstResumeCompiler,
    escape_typst,
    save_pdf,
)
from apply_os.resume.selector import (
    TailoredResumePlan,
    resolve_resume_track,
    select_resume_plan,
)

__all__ = [
    "DEFAULT_TEMPLATE_PATH",
    "CompiledResumeResult",
    "TailoredResumePlan",
    "TypstCompileError",
    "TypstResumeCompiler",
    "escape_typst",
    "resolve_resume_track",
    "save_pdf",
    "select_resume_plan",
]

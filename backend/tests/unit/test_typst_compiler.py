"""Offline unit tests for the single-column Typst resume compiler.

These tests run the real bundled Typst engine in-process. They never touch the
network, a database, or a browser. A module-scoped warm-up absorbs the one-time
font discovery cost before latency assertions.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import UUID

import pytest
import typst

from apply_os.domain.models import (
    ApplyErrorCode,
    CodingProfile,
    DomainTag,
    ExperienceCategory,
    ExperienceChunkModel,
    ResumeTrack,
    UserVaultModel,
)
from apply_os.resume.compiler import (
    DEFAULT_TEMPLATE_PATH,
    CompiledResumeResult,
    TypstCompileError,
    TypstResumeCompiler,
    escape_typst,
    save_pdf,
)
from apply_os.resume.selector import TailoredResumePlan, select_resume_plan
from tests.unit.domain_factories import make_profile, make_vault

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

DEGREE_TITLE = "B.Tech in Artificial Intelligence and Data Science"

_COURSEWORK: dict[ResumeTrack, list[str]] = {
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

_SKILL_ORDER: dict[ResumeTrack, list[str]] = {
    ResumeTrack.SWE_BACKEND: [
        "Languages",
        "Backend & APIs",
        "Databases & Vector",
        "Cloud & DevOps",
    ],
    ResumeTrack.FULLSTACK: [
        "Frontend",
        "Backend & APIs",
        "Languages",
        "Databases & Vector",
    ],
    ResumeTrack.AI_ML_AGENTIC: [
        "AI & Agentic Systems",
        "Languages",
        "Databases & Vector",
        "Backend & APIs",
    ],
    ResumeTrack.DATA_ENGINEERING: [
        "Databases & Vector",
        "Languages",
        "Cloud & DevOps",
        "Backend & APIs",
    ],
}

_SKILLS: dict[str, list[str]] = {
    "Languages": ["Python", "Java", "SQL", "TypeScript"],
    "Backend & APIs": ["FastAPI", "Flask", "Node.js", "REST APIs"],
    "Frontend": ["React", "Next.js", "Tailwind CSS"],
    "Databases & Vector": ["PostgreSQL", "pgvector", "Supabase", "MongoDB"],
    "AI & Agentic Systems": ["LangGraph", "RAG", "MCP", "LLMs", "PyTorch"],
    "Cloud & DevOps": ["Docker", "Git", "GitHub", "Railway", "Vercel"],
}


@pytest.fixture(scope="module", autouse=True)
def _warm_typst_font_cache() -> None:
    typst.compile(b'#set page(paper: "a4")\n= Warmup\nWarmup\n')
    typst.compile(b'#set page(paper: "a4")\n= Warmup\nWarmup\n')


def _profile() -> Any:
    return make_profile(
        degree_legal_title=DEGREE_TITLE,
        track_coursework={track: list(courses) for track, courses in _COURSEWORK.items()},
        track_skill_order={track: list(order) for track, order in _SKILL_ORDER.items()},
        skills_by_category={name: list(skills) for name, skills in _SKILLS.items()},
        coding_profiles=[
            CodingProfile(
                platform="LeetCode",
                handle="dev@example.com",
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
        ],
    )


def _chunks(track: ResumeTrack) -> list[ExperienceChunkModel]:
    return [
        ExperienceChunkModel(
            id=UUID(int=1),
            category=ExperienceCategory.WORK,
            title="Backend Engineering Intern",
            organization="Example Corp",
            date_range="May 2025 - Aug 2025",
            tech_stack=["Python", "FastAPI", "PostgreSQL"],
            track_tags=[track],
            content=(
                "Built C# services and Python APIs for a snake_case_var pipeline. "
                "Contact dev@example.com for details."
            ),
            metrics_json=[
                {"latency_ms": 120, "cost": "$120k", "coverage": "99.9%"},
            ],
            is_active=True,
        ),
        ExperienceChunkModel(
            id=UUID(int=2),
            category=ExperienceCategory.PROJECT,
            title="Track Project *Special* [Verified]",
            organization="Example Institute",
            date_range="2025",
            tech_stack=["Python", "PostgreSQL", "FastAPI", "Docker"],
            track_tags=[track],
            content=(
                "Shipped an end-to-end system with <angle> brackets, "
                "a back\\slash, and `code` formatting."
            ),
            metrics_json=[
                {"throughput_rps": 5000, "p95_latency_ms": 85, "note": "verified"},
            ],
            is_active=True,
        ),
        ExperienceChunkModel(
            id=UUID(int=3),
            category=ExperienceCategory.CERTIFICATION,
            title="Cloud Data Certification",
            organization="Example Academy",
            date_range="2024",
            tech_stack=[],
            track_tags=[],
            content="Completed the verified certification curriculum.",
            metrics_json=[],
            is_active=True,
        ),
    ]


def _case(
    track: ResumeTrack,
) -> tuple[UserVaultModel, TailoredResumePlan, list[ExperienceChunkModel]]:
    vault = make_vault(profile=_profile())
    chunks = _chunks(track)
    plan = select_resume_plan(
        vault,
        chunks,
        DomainTag(track.value),
        "Backend APIs, PostgreSQL, machine learning, and data pipelines.",
    )
    return vault, plan, chunks


def _assert_valid_result(
    result: CompiledResumeResult,
    vault: UserVaultModel,
    plan: TailoredResumePlan,
) -> None:
    assert isinstance(result.pdf_bytes, bytes)
    assert result.pdf_bytes.startswith(b"%PDF-")
    assert len(result.pdf_bytes) > 1_000
    assert result.resume_track is plan.resume_track
    assert result.degree_legal_title == DEGREE_TITLE
    assert DEGREE_TITLE in result.rendered_typst_source
    assert len(result.resume_variant_hash) == 64
    assert int(result.resume_variant_hash, 16) >= 0
    assert result.selected_chunk_ids == plan.selected_chunk_ids
    assert result.compile_duration_ms >= 0
    assert vault.profile_json.degree_legal_title == result.degree_legal_title


@pytest.mark.unit
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("dev@example.com", "dev\\@example.com"),
        ("C#", "C\\#"),
        ("$120k", "\\$120k"),
        ("snake_case_var", "snake\\_case\\_var"),
        ("*bold*", "\\*bold\\*"),
        ("[tags]", "\\[tags\\]"),
        ("<angle>", "\\<angle\\>"),
        ("back\\slash", "back\\\\slash"),
        ("`tick`~", "\\`tick\\`\\~"),
        ("99.9%", "99.9%"),
    ],
)
def test_escape_typst_protects_markup_metacharacters(raw: str, expected: str) -> None:
    assert escape_typst(raw) == expected


@pytest.mark.unit
def test_template_is_single_column_without_tables_grids_or_images() -> None:
    template = DEFAULT_TEMPLATE_PATH.read_text(encoding="utf-8")
    lowered = template.lower()

    assert "#table" not in lowered
    assert "#grid" not in lowered
    assert "#image" not in lowered
    assert "#svg" not in lowered
    assert "columns" not in lowered
    for heading in (
        "Education",
        "Technical Skills",
        "Experience",
        "Projects",
        "Competitive Programming & Certifications",
    ):
        assert heading in template


@pytest.mark.unit
@pytest.mark.parametrize("track", list(ResumeTrack))
def test_compiles_valid_pdf_for_every_track(track: ResumeTrack) -> None:
    vault, plan, chunks = _case(track)
    compiler = TypstResumeCompiler()

    compiler.compile(vault, plan, chunks)
    result = compiler.compile(vault, plan, chunks)

    _assert_valid_result(result, vault, plan)
    assert result.compile_duration_ms < 200
    source = result.rendered_typst_source
    assert "Education" in source
    assert "Technical Skills" in source
    assert plan.coursework[0] in source
    assert "C\\#" in source
    assert "$120k".replace("$", "\\$") in source
    assert "dev\\@example.com" in source


@pytest.mark.unit
def test_render_hash_is_deterministic_for_identical_inputs() -> None:
    vault, plan, chunks = _case(ResumeTrack.SWE_BACKEND)
    compiler = TypstResumeCompiler()

    first = compiler.compile(vault, plan, chunks)
    second = compiler.compile(vault, plan, chunks)

    assert first.rendered_typst_source == second.rendered_typst_source
    assert first.resume_variant_hash == second.resume_variant_hash


@pytest.mark.unit
async def test_compile_async_offloads_to_thread_and_matches_sync_result() -> None:
    vault, plan, chunks = _case(ResumeTrack.AI_ML_AGENTIC)
    compiler = TypstResumeCompiler()

    sync_result = compiler.compile(vault, plan, chunks)
    async_result = await compiler.compile_async(vault, plan, chunks)

    assert async_result.resume_variant_hash == sync_result.resume_variant_hash
    assert async_result.pdf_bytes == sync_result.pdf_bytes


@pytest.mark.unit
def test_save_pdf_writes_hash_prefixed_track_filename(tmp_path: Path) -> None:
    vault, plan, chunks = _case(ResumeTrack.DATA_ENGINEERING)
    result = TypstResumeCompiler().compile(vault, plan, chunks)

    output_path = save_pdf(result, tmp_path)

    assert output_path.parent == tmp_path
    assert output_path.name == f"{result.resume_variant_hash[:16]}_{plan.resume_track.value}.pdf"
    assert output_path.read_bytes() == result.pdf_bytes
    assert TypstResumeCompiler.save_pdf(result, tmp_path) == output_path


@pytest.mark.unit
def test_malformed_typst_syntax_raises_typed_compile_error(tmp_path: Path) -> None:
    vault, plan, chunks = _case(ResumeTrack.SWE_BACKEND)
    template = tmp_path / "broken.typ.j2"
    template.write_text(
        '#set page(paper: "a4")\n'
        "= {{ vault.profile_json.degree_legal_title | escape_typst }}\n"
        "#let broken = (\n",
        encoding="utf-8",
    )

    with pytest.raises(TypstCompileError) as exc_info:
        TypstResumeCompiler(template_path=template).compile(vault, plan, chunks)

    assert exc_info.value.error_code is ApplyErrorCode.TYPST_COMPILE_ERROR
    assert exc_info.value.detail


@pytest.mark.unit
def test_template_that_drops_degree_title_raises_typed_compile_error(tmp_path: Path) -> None:
    vault, plan, chunks = _case(ResumeTrack.SWE_BACKEND)
    template = tmp_path / "stripped.typ.j2"
    template.write_text('#set page(paper: "a4")\n= Resume\n', encoding="utf-8")

    with pytest.raises(TypstCompileError) as exc_info:
        TypstResumeCompiler(template_path=template).compile(vault, plan, chunks)

    assert exc_info.value.error_code is ApplyErrorCode.TYPST_COMPILE_ERROR
    assert "degree" in exc_info.value.detail.lower()


@pytest.mark.unit
def test_selected_chunk_missing_from_active_inputs_raises_typed_error() -> None:
    vault, plan, chunks = _case(ResumeTrack.FULLSTACK)
    removed_id = plan.selected_chunk_ids[0]
    active_chunks: Sequence[ExperienceChunkModel] = [
        chunk for chunk in chunks if chunk.id != removed_id
    ]

    with pytest.raises(TypstCompileError) as exc_info:
        TypstResumeCompiler().compile(vault, plan, active_chunks)

    assert exc_info.value.error_code is ApplyErrorCode.TYPST_COMPILE_ERROR
    assert str(removed_id) in exc_info.value.detail


@pytest.mark.unit
def test_jinja_syntax_error_is_wrapped_as_typed_compile_error(tmp_path: Path) -> None:
    vault, plan, chunks = _case(ResumeTrack.SWE_BACKEND)
    template = tmp_path / "invalid.j2"
    template.write_text("{% if vault %}\n", encoding="utf-8")

    with pytest.raises(TypstCompileError) as exc_info:
        TypstResumeCompiler(template_path=template).compile(vault, plan, chunks)

    assert exc_info.value.error_code is ApplyErrorCode.TYPST_COMPILE_ERROR
    assert exc_info.value.detail

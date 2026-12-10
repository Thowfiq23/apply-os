"""Offline metadata tests for the seven ApplyOS database tables."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from pgvector.sqlalchemy import Vector
from sqlalchemy import CheckConstraint, Column, Index, Table, UniqueConstraint
from sqlalchemy.dialects.postgresql import TSVECTOR

from apply_os.db.models import (
    ApplicationLog,
    AtsRateLimit,
    Base,
    ExperienceChunk,
    JobCatalog,
    QAMemory,
    QuotaLedger,
    UserVault,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

_EXPECTED_COLUMNS: dict[str, tuple[str, ...]] = {
    "user_vault": (
        "id",
        "full_name",
        "email",
        "phone",
        "location_city",
        "location_country",
        "profile_json",
        "preferences_json",
        "base_typst_template",
        "updated_at",
    ),
    "experience_chunks": (
        "id",
        "category",
        "title",
        "organization",
        "date_range",
        "tech_stack",
        "track_tags",
        "content",
        "metrics_json",
        "embedding",
        "is_active",
        "created_at",
        "updated_at",
    ),
    "qa_memory": (
        "id",
        "canonical_question",
        "answer_text",
        "question_category",
        "track_scope",
        "cited_chunk_ids",
        "usage_count",
        "embedding",
        "approved_by_user",
        "created_at",
        "updated_at",
    ),
    "jobs_catalog": (
        "id",
        "external_hash",
        "source",
        "ats_provider",
        "company",
        "title",
        "domain_tag",
        "location",
        "is_remote",
        "apply_url",
        "jd_text",
        "jd_tsv",
        "jd_embedding",
        "posted_at",
        "apply_deadline",
        "is_starred",
        "hard_filter_passed",
        "hard_filter_reason",
        "fit_score",
        "estimated_tokens",
        "priority_score",
        "status",
        "langgraph_thread_id",
        "last_error_code",
        "last_error_detail",
        "attempt_count",
        "created_at",
        "updated_at",
    ),
    "application_logs": (
        "id",
        "job_id",
        "run_mode",
        "browser_tier_used",
        "resume_track",
        "resume_variant_hash",
        "selected_chunk_ids",
        "resume_storage_path",
        "screenshot_storage_path",
        "qa_transcript",
        "critic_report",
        "total_tokens_used",
        "duration_ms",
        "outcome",
        "trace_file_path",
        "applied_at",
    ),
    "quota_ledger": (
        "provider",
        "model_tier",
        "daily_budget_tokens",
        "tokens_used_today",
        "requests_used_today",
        "cooldown_until",
        "resets_at",
        "updated_at",
    ),
    "ats_rate_limits": (
        "ats_provider",
        "last_attempt_at",
        "cooldown_until",
        "consecutive_429s",
        "last_submitted_at",
        "submits_today",
        "reset_date",
    ),
}

_EXPECTED_INDEXES: dict[str, set[str]] = {
    "user_vault": set(),
    "experience_chunks": {
        "idx_experience_chunks_embedding",
        "idx_experience_chunks_tracks",
    },
    "qa_memory": {"idx_qa_memory_embedding"},
    "jobs_catalog": {
        "idx_jobs_queue_pull",
        "idx_jobs_company",
        "idx_jobs_domain",
        "idx_jobs_ats",
        "idx_jobs_tsv",
        "idx_jobs_embedding",
    },
    "application_logs": {"idx_app_logs_job_id", "idx_app_logs_resume_track"},
    "quota_ledger": set(),
    "ats_rate_limits": set(),
}

_ATS_CHECK = (
    "ats_provider IN ('greenhouse', 'lever', 'ashby', 'workday', 'icims', "
    "'successfactors', 'smartrecruiters', 'oracle_hcm', 'linkedin', 'other')"
)
_DOMAIN_CHECK = (
    "domain_tag IN ('swe_backend', 'fullstack', 'ai_ml_agentic', 'data_engineering', 'swe_general')"
)
_STATUS_CHECK = (
    "status IN ('discovered', 'rejected_filter', 'queued', 'running', "
    "'paused_quota', 'needs_hitl', 'needs_manual_finish', 'applied', "
    "'dry_run_passed', 'failed', 'expired', 'oa_received', 'interview', "
    "'rejected_company', 'offer')"
)
_RESUME_TRACK_CHECK = (
    "resume_track IN ('swe_backend', 'fullstack', 'ai_ml_agentic', 'data_engineering')"
)


def _check_expressions(table: Table) -> dict[str, str]:
    return {
        str(constraint.name): str(constraint.sqltext)
        for constraint in table.constraints
        if isinstance(constraint, CheckConstraint)
    }


def _index(table: Table, name: str) -> Index:
    matches = [index for index in table.indexes if index.name == name]
    assert len(matches) == 1, f"{table.name}: expected one index named {name}"
    return matches[0]


def _vector_dimension(column: Column[object]) -> int:
    assert isinstance(column.type, Vector)
    assert column.type.dim == 384
    return column.type.dim


@pytest.mark.unit
def test_metadata_contains_exactly_the_seven_schema_tables() -> None:
    assert set(Base.metadata.tables) == set(_EXPECTED_COLUMNS)


@pytest.mark.unit
def test_all_model_tables_and_column_order_match_schema() -> None:
    models: Sequence[type[object]] = (
        UserVault,
        ExperienceChunk,
        QAMemory,
        JobCatalog,
        ApplicationLog,
        QuotaLedger,
        AtsRateLimit,
    )

    for model in models:
        table = model.__table__  # type: ignore[attr-defined]
        assert table.name in _EXPECTED_COLUMNS
        assert tuple(column.name for column in table.columns) == _EXPECTED_COLUMNS[table.name]


@pytest.mark.unit
def test_primary_keys_match_schema() -> None:
    assert [column.name for column in UserVault.__table__.primary_key.columns] == ["id"]
    assert [column.name for column in ExperienceChunk.__table__.primary_key.columns] == ["id"]
    assert [column.name for column in QAMemory.__table__.primary_key.columns] == ["id"]
    assert [column.name for column in JobCatalog.__table__.primary_key.columns] == ["id"]
    assert [column.name for column in ApplicationLog.__table__.primary_key.columns] == ["id"]
    assert [column.name for column in QuotaLedger.__table__.primary_key.columns] == [
        "provider",
        "model_tier",
    ]
    assert [column.name for column in AtsRateLimit.__table__.primary_key.columns] == [
        "ats_provider"
    ]


@pytest.mark.unit
def test_application_log_foreign_key_cascades_to_jobs_catalog() -> None:
    assert len(ApplicationLog.__table__.foreign_keys) == 1
    foreign_key = next(iter(ApplicationLog.__table__.foreign_keys))

    assert foreign_key.parent.name == "job_id"
    assert foreign_key.target_fullname == "jobs_catalog.id"
    assert foreign_key.ondelete == "CASCADE"


@pytest.mark.unit
def test_vector_columns_are_384_dimensions_and_nullable_only_for_jd_embedding() -> None:
    assert _vector_dimension(ExperienceChunk.__table__.c.embedding) == 384
    assert ExperienceChunk.__table__.c.embedding.nullable is False

    assert _vector_dimension(QAMemory.__table__.c.embedding) == 384
    assert QAMemory.__table__.c.embedding.nullable is False

    assert _vector_dimension(JobCatalog.__table__.c.jd_embedding) == 384
    assert JobCatalog.__table__.c.jd_embedding.nullable is True


@pytest.mark.unit
def test_jd_tsv_is_a_stored_generated_tsvector() -> None:
    column = JobCatalog.__table__.c.jd_tsv
    assert isinstance(column.type, TSVECTOR)
    assert column.computed is not None
    assert column.computed.persisted is True
    assert str(column.computed.sqltext) == (
        "to_tsvector('english', coalesce(title, '') || ' ' || coalesce(jd_text, ''))"
    )


@pytest.mark.unit
def test_experience_category_and_qa_track_scope_checks() -> None:
    experience_checks = _check_expressions(ExperienceChunk.__table__)
    assert experience_checks["ck_experience_chunks_category"] == (
        "category IN ('project', 'internship', 'work', 'achievement', "
        "'skill_story', 'certification')"
    )

    qa_checks = _check_expressions(QAMemory.__table__)
    assert qa_checks["ck_qa_memory_track_scope"] == (
        "track_scope IN ('all', 'swe_backend', 'fullstack', 'ai_ml_agentic', 'data_engineering')"
    )


@pytest.mark.unit
def test_jobs_catalog_checks_cover_all_providers_domains_and_statuses() -> None:
    checks = _check_expressions(JobCatalog.__table__)

    assert checks["ck_jobs_catalog_ats_provider"] == _ATS_CHECK
    assert checks["ck_jobs_catalog_domain_tag"] == _DOMAIN_CHECK
    assert checks["ck_jobs_catalog_status"] == _STATUS_CHECK
    assert "successfactors" in checks["ck_jobs_catalog_ats_provider"]
    assert "smartrecruiters" in checks["ck_jobs_catalog_ats_provider"]
    assert "oracle_hcm" in checks["ck_jobs_catalog_ats_provider"]


@pytest.mark.unit
def test_application_log_checks_cover_modes_browser_tiers_and_resume_tracks() -> None:
    checks = _check_expressions(ApplicationLog.__table__)

    assert checks["ck_application_logs_run_mode"] == (
        "run_mode IN ('DRY_RUN', 'CO_PILOT', 'AUTO_SUBMIT')"
    )
    assert checks["ck_application_logs_browser_tier_used"] == (
        "browser_tier_used IN ('TIER_0_HTTP', 'TIER_1_LIGHTPANDA', 'TIER_2_PATCHRIGHT')"
    )
    assert checks["ck_application_logs_resume_track"] == _RESUME_TRACK_CHECK
    assert set(_RESUME_TRACK_CHECK.split("'")[1::2]) == {
        "swe_backend",
        "fullstack",
        "ai_ml_agentic",
        "data_engineering",
    }


@pytest.mark.unit
def test_index_names_match_schema() -> None:
    for table_name, expected_names in _EXPECTED_INDEXES.items():
        table = Base.metadata.tables[table_name]
        assert {str(index.name) for index in table.indexes} == expected_names


@pytest.mark.unit
def test_vector_and_full_text_indexes_use_hnsw_and_gin() -> None:
    experience_embedding = _index(ExperienceChunk.__table__, "idx_experience_chunks_embedding")
    assert experience_embedding.dialect_kwargs["postgresql_using"] == "hnsw"
    assert experience_embedding.dialect_kwargs["postgresql_ops"] == {
        "embedding": "vector_cosine_ops"
    }

    experience_tracks = _index(ExperienceChunk.__table__, "idx_experience_chunks_tracks")
    assert experience_tracks.dialect_kwargs["postgresql_using"] == "gin"

    qa_embedding = _index(QAMemory.__table__, "idx_qa_memory_embedding")
    assert qa_embedding.dialect_kwargs["postgresql_using"] == "hnsw"
    assert qa_embedding.dialect_kwargs["postgresql_ops"] == {"embedding": "vector_cosine_ops"}

    jobs_tsv = _index(JobCatalog.__table__, "idx_jobs_tsv")
    assert jobs_tsv.dialect_kwargs["postgresql_using"] == "gin"

    jobs_embedding = _index(JobCatalog.__table__, "idx_jobs_embedding")
    assert jobs_embedding.dialect_kwargs["postgresql_using"] == "hnsw"
    assert jobs_embedding.dialect_kwargs["postgresql_ops"] == {"jd_embedding": "vector_cosine_ops"}


@pytest.mark.unit
def test_jobs_queue_pull_company_and_application_log_indexes() -> None:
    queue_pull = _index(JobCatalog.__table__, "idx_jobs_queue_pull")
    expressions = [str(expression) for expression in queue_pull.expressions]
    assert expressions[0] == "jobs_catalog.status"
    assert "is_starred DESC" in expressions[1]
    assert "apply_deadline ASC NULLS LAST" in expressions[2]
    assert "priority_score DESC" in expressions[3]

    company = _index(JobCatalog.__table__, "idx_jobs_company")
    assert "lower" in str(company.expressions[0]).lower()

    assert _index(JobCatalog.__table__, "idx_jobs_domain").expressions[0].name == "domain_tag"
    assert _index(JobCatalog.__table__, "idx_jobs_ats").expressions[0].name == "ats_provider"

    job_log_index = _index(ApplicationLog.__table__, "idx_app_logs_job_id")
    track_log_index = _index(ApplicationLog.__table__, "idx_app_logs_resume_track")
    assert job_log_index.expressions[0].name == "job_id"
    assert track_log_index.expressions[0].name == "resume_track"


@pytest.mark.unit
def test_external_hash_is_unique_and_key_server_defaults_exist() -> None:
    unique_sets = {
        tuple(column.name for column in constraint.columns)
        for constraint in JobCatalog.__table__.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    assert ("external_hash",) in unique_sets

    assert "gen_random_uuid()" in str(UserVault.__table__.c.id.server_default.arg)
    assert "NOW()" in str(UserVault.__table__.c.updated_at.server_default.arg)
    assert UserVault.__table__.c.updated_at.nullable is False
    assert JobCatalog.__table__.c.status.server_default is not None
    assert QAMemory.__table__.c.track_scope.server_default is not None

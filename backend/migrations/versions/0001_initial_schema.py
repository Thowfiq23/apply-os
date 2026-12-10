"""Initial ApplyOS schema: seven tables, pgvector and full-text indexes.

Revision ID: 0001
Revises:
Create Date: 2026-12-08

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ATS_PROVIDERS = (
    "'greenhouse', 'lever', 'ashby', 'workday', 'icims', "
    "'successfactors', 'smartrecruiters', 'oracle_hcm', 'linkedin', 'other'"
)
_DOMAIN_TAGS = (
    "'swe_backend', 'fullstack', 'ai_ml_agentic', 'data_engineering', 'swe_general'"
)
_JOB_STATUSES = (
    "'discovered', 'rejected_filter', 'queued', 'running', 'paused_quota', "
    "'needs_hitl', 'needs_manual_finish', 'applied', 'dry_run_passed', 'failed', "
    "'expired', 'oa_received', 'interview', 'rejected_company', 'offer'"
)
_RESUME_TRACKS = "'swe_backend', 'fullstack', 'ai_ml_agentic', 'data_engineering'"


def upgrade() -> None:
    op.execute('CREATE EXTENSION IF NOT EXISTS "pgcrypto"')
    op.execute('CREATE EXTENSION IF NOT EXISTS "vector"')

    op.create_table(
        "user_vault",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("full_name", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("phone", sa.Text(), nullable=False),
        sa.Column("location_city", sa.Text(), nullable=False),
        sa.Column("location_country", sa.Text(), nullable=False),
        sa.Column("profile_json", postgresql.JSONB(), nullable=False),
        sa.Column("preferences_json", postgresql.JSONB(), nullable=False),
        sa.Column("base_typst_template", sa.Text(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
    )

    op.create_table(
        "experience_chunks",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("category", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("organization", sa.Text(), nullable=True),
        sa.Column("date_range", sa.Text(), nullable=True),
        sa.Column(
            "tech_stack",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column(
            "track_tags",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column(
            "metrics_json",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column("embedding", Vector(384), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("TRUE")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.CheckConstraint(
            "category IN ('project', 'internship', 'work', 'achievement', "
            "'skill_story', 'certification')",
            name="ck_experience_chunks_category",
        ),
    )
    op.create_index(
        "idx_experience_chunks_embedding",
        "experience_chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    op.create_index(
        "idx_experience_chunks_tracks",
        "experience_chunks",
        ["track_tags"],
        postgresql_using="gin",
    )

    op.create_table(
        "qa_memory",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("canonical_question", sa.Text(), nullable=False),
        sa.Column("answer_text", sa.Text(), nullable=False),
        sa.Column("question_category", sa.Text(), nullable=False),
        sa.Column(
            "track_scope",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'all'"),
        ),
        sa.Column(
            "cited_chunk_ids",
            postgresql.ARRAY(postgresql.UUID(as_uuid=True)),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column(
            "usage_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1"),
        ),
        sa.Column("embedding", Vector(384), nullable=False),
        sa.Column(
            "approved_by_user",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("TRUE"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.CheckConstraint(
            "track_scope IN ('all', 'swe_backend', 'fullstack', 'ai_ml_agentic', "
            "'data_engineering')",
            name="ck_qa_memory_track_scope",
        ),
    )
    op.create_index(
        "idx_qa_memory_embedding",
        "qa_memory",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )

    op.create_table(
        "jobs_catalog",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("external_hash", sa.CHAR(64), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("ats_provider", sa.Text(), nullable=False),
        sa.Column("company", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("domain_tag", sa.Text(), nullable=False),
        sa.Column("location", sa.Text(), nullable=True),
        sa.Column("is_remote", sa.Boolean(), nullable=False, server_default=sa.text("FALSE")),
        sa.Column("apply_url", sa.Text(), nullable=False),
        sa.Column("jd_text", sa.Text(), nullable=False),
        sa.Column(
            "jd_tsv",
            postgresql.TSVECTOR(),
            sa.Computed(
                "to_tsvector('english', coalesce(title, '') || ' ' || "
                "coalesce(jd_text, ''))",
                persisted=True,
            ),
            nullable=True,
        ),
        sa.Column("jd_embedding", Vector(384), nullable=True),
        sa.Column("posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("apply_deadline", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_starred", sa.Boolean(), nullable=False, server_default=sa.text("FALSE")),
        sa.Column(
            "hard_filter_passed",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("FALSE"),
        ),
        sa.Column("hard_filter_reason", sa.Text(), nullable=True),
        sa.Column(
            "fit_score",
            sa.Numeric(5, 2),
            nullable=False,
            server_default=sa.text("0.00"),
        ),
        sa.Column(
            "estimated_tokens",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1500"),
        ),
        sa.Column(
            "priority_score",
            sa.Numeric(6, 2),
            nullable=False,
            server_default=sa.text("0.00"),
        ),
        sa.Column(
            "status",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'discovered'"),
        ),
        sa.Column("langgraph_thread_id", sa.Text(), nullable=True),
        sa.Column("last_error_code", sa.Text(), nullable=True),
        sa.Column("last_error_detail", sa.Text(), nullable=True),
        sa.Column(
            "attempt_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.CheckConstraint(
            f"ats_provider IN ({_ATS_PROVIDERS})",
            name="ck_jobs_catalog_ats_provider",
        ),
        sa.CheckConstraint(
            f"domain_tag IN ({_DOMAIN_TAGS})",
            name="ck_jobs_catalog_domain_tag",
        ),
        sa.CheckConstraint(
            f"status IN ({_JOB_STATUSES})",
            name="ck_jobs_catalog_status",
        ),
        sa.UniqueConstraint("external_hash", name="uq_jobs_catalog_external_hash"),
    )
    op.execute(
        "CREATE INDEX idx_jobs_queue_pull ON jobs_catalog "
        "(status, is_starred DESC, apply_deadline ASC NULLS LAST, priority_score DESC)"
    )
    op.create_index(
        "idx_jobs_company",
        "jobs_catalog",
        [sa.text("lower(company)")],
    )
    op.create_index("idx_jobs_domain", "jobs_catalog", ["domain_tag"])
    op.create_index("idx_jobs_ats", "jobs_catalog", ["ats_provider"])
    op.create_index(
        "idx_jobs_tsv",
        "jobs_catalog",
        ["jd_tsv"],
        postgresql_using="gin",
    )
    op.create_index(
        "idx_jobs_embedding",
        "jobs_catalog",
        ["jd_embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"jd_embedding": "vector_cosine_ops"},
    )

    op.create_table(
        "application_logs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "job_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("jobs_catalog.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("run_mode", sa.Text(), nullable=False),
        sa.Column("browser_tier_used", sa.Text(), nullable=False),
        sa.Column("resume_track", sa.Text(), nullable=False),
        sa.Column("resume_variant_hash", sa.CHAR(64), nullable=False),
        sa.Column(
            "selected_chunk_ids",
            postgresql.ARRAY(postgresql.UUID(as_uuid=True)),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column("resume_storage_path", sa.Text(), nullable=True),
        sa.Column("screenshot_storage_path", sa.Text(), nullable=True),
        sa.Column(
            "qa_transcript",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column(
            "critic_report",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column(
            "total_tokens_used",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("trace_file_path", sa.Text(), nullable=True),
        sa.Column(
            "applied_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.CheckConstraint(
            "run_mode IN ('DRY_RUN', 'CO_PILOT', 'AUTO_SUBMIT')",
            name="ck_application_logs_run_mode",
        ),
        sa.CheckConstraint(
            "browser_tier_used IN ('TIER_0_HTTP', 'TIER_1_LIGHTPANDA', "
            "'TIER_2_PATCHRIGHT')",
            name="ck_application_logs_browser_tier_used",
        ),
        sa.CheckConstraint(
            f"resume_track IN ({_RESUME_TRACKS})",
            name="ck_application_logs_resume_track",
        ),
    )
    op.create_index("idx_app_logs_job_id", "application_logs", ["job_id"])
    op.create_index("idx_app_logs_resume_track", "application_logs", ["resume_track"])

    op.create_table(
        "quota_ledger",
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model_tier", sa.Text(), nullable=False),
        sa.Column("daily_budget_tokens", sa.Integer(), nullable=False),
        sa.Column(
            "tokens_used_today",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "requests_used_today",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("cooldown_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resets_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("NOW()"),
        ),
        sa.PrimaryKeyConstraint("provider", "model_tier"),
    )

    op.create_table(
        "ats_rate_limits",
        sa.Column("ats_provider", sa.Text(), primary_key=True),
        sa.Column("last_submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "submits_today",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "reset_date",
            sa.Date(),
            nullable=False,
            server_default=sa.text("CURRENT_DATE"),
        ),
    )


def downgrade() -> None:
    op.drop_table("ats_rate_limits")
    op.drop_table("quota_ledger")
    op.drop_table("application_logs")
    op.drop_table("jobs_catalog")
    op.drop_table("qa_memory")
    op.drop_table("experience_chunks")
    op.drop_table("user_vault")

"""SQLAlchemy 2.0 ORM models mirroring docs/SCHEMA.md exactly."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CHAR,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

__all__ = [
    "ApplicationLog",
    "AtsRateLimit",
    "Base",
    "ExperienceChunk",
    "JobCatalog",
    "QAMemory",
    "QuotaLedger",
    "UserVault",
]

_ATS_PROVIDERS = (
    "'greenhouse', 'lever', 'ashby', 'workday', 'icims', "
    "'successfactors', 'smartrecruiters', 'oracle_hcm', 'linkedin', 'other'"
)
_DOMAIN_TAGS = "'swe_backend', 'fullstack', 'ai_ml_agentic', 'data_engineering', 'swe_general'"
_JOB_STATUSES = (
    "'discovered', 'rejected_filter', 'queued', 'running', 'paused_quota', "
    "'needs_hitl', 'needs_manual_finish', 'applied', 'dry_run_passed', 'failed', "
    "'expired', 'oa_received', 'interview', 'rejected_company', 'offer'"
)
_RESUME_TRACKS = "'swe_backend', 'fullstack', 'ai_ml_agentic', 'data_engineering'"


class Base(DeclarativeBase):
    """Declarative metadata root for all ApplyOS tables."""


class UserVault(Base):
    __tablename__ = "user_vault"

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        primary_key=True,
        nullable=False,
        server_default=text("gen_random_uuid()"),
    )
    full_name: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    phone: Mapped[str] = mapped_column(Text, nullable=False)
    location_city: Mapped[str] = mapped_column(Text, nullable=False)
    location_country: Mapped[str] = mapped_column(Text, nullable=False)
    profile_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    preferences_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    base_typst_template: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("NOW()"),
    )


class ExperienceChunk(Base):
    __tablename__ = "experience_chunks"
    __table_args__ = (
        CheckConstraint(
            "category IN ('project', 'internship', 'work', 'achievement', "
            "'skill_story', 'certification')",
            name="ck_experience_chunks_category",
        ),
        Index(
            "idx_experience_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
        Index("idx_experience_chunks_tracks", "track_tags", postgresql_using="gin"),
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        primary_key=True,
        nullable=False,
        server_default=text("gen_random_uuid()"),
    )
    category: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    organization: Mapped[str | None] = mapped_column(Text, nullable=True)
    date_range: Mapped[str | None] = mapped_column(Text, nullable=True)
    tech_stack: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        nullable=False,
        server_default=text("'{}'"),
    )
    track_tags: Mapped[list[str]] = mapped_column(
        ARRAY(Text),
        nullable=False,
        server_default=text("'{}'"),
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    metrics_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'[]'"),
    )
    embedding: Mapped[list[float]] = mapped_column(Vector(384), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        nullable=False,
        server_default=text("TRUE"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("NOW()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("NOW()"),
    )


class QAMemory(Base):
    __tablename__ = "qa_memory"
    __table_args__ = (
        CheckConstraint(
            "track_scope IN ('all', 'swe_backend', 'fullstack', 'ai_ml_agentic', "
            "'data_engineering')",
            name="ck_qa_memory_track_scope",
        ),
        Index(
            "idx_qa_memory_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        primary_key=True,
        nullable=False,
        server_default=text("gen_random_uuid()"),
    )
    canonical_question: Mapped[str] = mapped_column(Text, nullable=False)
    answer_text: Mapped[str] = mapped_column(Text, nullable=False)
    question_category: Mapped[str] = mapped_column(Text, nullable=False)
    track_scope: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'all'"),
    )
    cited_chunk_ids: Mapped[list[UUID]] = mapped_column(
        ARRAY(PGUUID(as_uuid=True)),
        nullable=False,
        server_default=text("'{}'"),
    )
    usage_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("1"),
    )
    embedding: Mapped[list[float]] = mapped_column(Vector(384), nullable=False)
    approved_by_user: Mapped[bool] = mapped_column(
        nullable=False,
        server_default=text("TRUE"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("NOW()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("NOW()"),
    )


class JobCatalog(Base):
    __tablename__ = "jobs_catalog"
    __table_args__ = (
        CheckConstraint(
            f"ats_provider IN ({_ATS_PROVIDERS})",
            name="ck_jobs_catalog_ats_provider",
        ),
        CheckConstraint(
            f"domain_tag IN ({_DOMAIN_TAGS})",
            name="ck_jobs_catalog_domain_tag",
        ),
        CheckConstraint(
            f"status IN ({_JOB_STATUSES})",
            name="ck_jobs_catalog_status",
        ),
        UniqueConstraint("external_hash", name="uq_jobs_catalog_external_hash"),
        Index("idx_jobs_domain", "domain_tag"),
        Index("idx_jobs_ats", "ats_provider"),
        Index("idx_jobs_tsv", "jd_tsv", postgresql_using="gin"),
        Index(
            "idx_jobs_embedding",
            "jd_embedding",
            postgresql_using="hnsw",
            postgresql_ops={"jd_embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        primary_key=True,
        nullable=False,
        server_default=text("gen_random_uuid()"),
    )
    external_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    ats_provider: Mapped[str] = mapped_column(Text, nullable=False)
    company: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    domain_tag: Mapped[str] = mapped_column(Text, nullable=False)
    location: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_remote: Mapped[bool] = mapped_column(
        nullable=False,
        server_default=text("FALSE"),
    )
    apply_url: Mapped[str] = mapped_column(Text, nullable=False)
    jd_text: Mapped[str] = mapped_column(Text, nullable=False)
    jd_tsv: Mapped[str | None] = mapped_column(
        TSVECTOR,
        Computed(
            "to_tsvector('english', coalesce(title, '') || ' ' || coalesce(jd_text, ''))",
            persisted=True,
        ),
        nullable=True,
    )
    jd_embedding: Mapped[list[float] | None] = mapped_column(Vector(384), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    apply_deadline: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    is_starred: Mapped[bool] = mapped_column(
        nullable=False,
        server_default=text("FALSE"),
    )
    hard_filter_passed: Mapped[bool] = mapped_column(
        nullable=False,
        server_default=text("FALSE"),
    )
    hard_filter_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    fit_score: Mapped[Decimal] = mapped_column(
        Numeric(5, 2),
        nullable=False,
        server_default=text("0.00"),
    )
    estimated_tokens: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("1500"),
    )
    priority_score: Mapped[Decimal] = mapped_column(
        Numeric(6, 2),
        nullable=False,
        server_default=text("0.00"),
    )
    status: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=text("'discovered'"),
    )
    langgraph_thread_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_error_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("NOW()"),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("NOW()"),
    )


Index(
    "idx_jobs_queue_pull",
    JobCatalog.__table__.c.status,
    JobCatalog.__table__.c.is_starred.desc(),
    JobCatalog.__table__.c.apply_deadline.asc().nulls_last(),
    JobCatalog.__table__.c.priority_score.desc(),
)
Index(
    "idx_jobs_company",
    func.lower(JobCatalog.__table__.c.company),
)


class ApplicationLog(Base):
    __tablename__ = "application_logs"
    __table_args__ = (
        CheckConstraint(
            "run_mode IN ('DRY_RUN', 'CO_PILOT', 'AUTO_SUBMIT')",
            name="ck_application_logs_run_mode",
        ),
        CheckConstraint(
            "browser_tier_used IN ('TIER_0_HTTP', 'TIER_1_LIGHTPANDA', 'TIER_2_PATCHRIGHT')",
            name="ck_application_logs_browser_tier_used",
        ),
        CheckConstraint(
            f"resume_track IN ({_RESUME_TRACKS})",
            name="ck_application_logs_resume_track",
        ),
        Index("idx_app_logs_job_id", "job_id"),
        Index("idx_app_logs_resume_track", "resume_track"),
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        primary_key=True,
        nullable=False,
        server_default=text("gen_random_uuid()"),
    )
    job_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("jobs_catalog.id", ondelete="CASCADE"),
        nullable=False,
    )
    run_mode: Mapped[str] = mapped_column(Text, nullable=False)
    browser_tier_used: Mapped[str] = mapped_column(Text, nullable=False)
    resume_track: Mapped[str] = mapped_column(Text, nullable=False)
    resume_variant_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    selected_chunk_ids: Mapped[list[UUID]] = mapped_column(
        ARRAY(PGUUID(as_uuid=True)),
        nullable=False,
        server_default=text("'{}'"),
    )
    resume_storage_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    screenshot_storage_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    qa_transcript: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'[]'"),
    )
    critic_report: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        server_default=text("'{}'"),
    )
    total_tokens_used: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    duration_ms: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    outcome: Mapped[str] = mapped_column(Text, nullable=False)
    trace_file_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    applied_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("NOW()"),
    )


class QuotaLedger(Base):
    __tablename__ = "quota_ledger"

    provider: Mapped[str] = mapped_column(Text, primary_key=True, nullable=False)
    model_tier: Mapped[str] = mapped_column(Text, primary_key=True, nullable=False)
    daily_budget_tokens: Mapped[int] = mapped_column(Integer, nullable=False)
    tokens_used_today: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    requests_used_today: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    cooldown_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    resets_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=text("NOW()"),
    )


class AtsRateLimit(Base):
    __tablename__ = "ats_rate_limits"

    ats_provider: Mapped[str] = mapped_column(Text, primary_key=True, nullable=False)
    last_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    cooldown_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    consecutive_429s: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    last_submitted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    submits_today: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        server_default=text("0"),
    )
    reset_date: Mapped[date] = mapped_column(
        Date,
        nullable=False,
        server_default=text("CURRENT_DATE"),
    )

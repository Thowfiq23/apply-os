# Database Schema — ApplyOS (Supabase PostgreSQL 16 + pgvector)

All tables use UUID primary keys, `TIMESTAMPTZ` in UTC, and `vector(384)` matching `BAAI/bge-small-en-v1.5`.
LangGraph checkpoint tables (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`) are managed automatically via `await AsyncPostgresSaver.setup()`.

## 1. SQL DDL (Initial Alembic Migration)

```sql
CREATE EXTENSION IF NOT EXISTS "pgcrypto";
CREATE EXTENSION IF NOT EXISTS "vector";

-- 1. Single-user structured profile, CSE-allied degree rules & hard constraints
CREATE TABLE user_vault (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    full_name TEXT NOT NULL,
    email TEXT NOT NULL,
    phone TEXT NOT NULL,
    location_city TEXT NOT NULL,
    location_country TEXT NOT NULL,
    profile_json JSONB NOT NULL,      -- see Section 2 exact JSON contract
    preferences_json JSONB NOT NULL,  -- see Section 2 exact JSON contract
    base_typst_template TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 2. Grounded modular experience blocks for RAG Q&A and dynamic Typst resume tailoring
CREATE TABLE experience_chunks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    category TEXT NOT NULL CHECK (category IN ('project', 'internship', 'work', 'achievement', 'skill_story', 'certification')),
    title TEXT NOT NULL,
    organization TEXT,
    date_range TEXT,
    tech_stack TEXT[] NOT NULL DEFAULT '{}',
    track_tags TEXT[] NOT NULL DEFAULT '{}', -- subset of ('swe_backend', 'fullstack', 'ai_ml_agentic', 'data_engineering')
    content TEXT NOT NULL,
    metrics_json JSONB NOT NULL DEFAULT '[]', -- verifiable numbers/outcomes only
    embedding vector(384) NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_experience_chunks_embedding ON experience_chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX idx_experience_chunks_tracks ON experience_chunks USING gin (track_tags);

-- 3. Self-learning approved Q&A memory vault
CREATE TABLE qa_memory (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    canonical_question TEXT NOT NULL,
    answer_text TEXT NOT NULL,
    question_category TEXT NOT NULL,  -- 'motivation', 'technical_challenge', 'logistics', 'behavioral'
    track_scope TEXT NOT NULL DEFAULT 'all' CHECK (
        track_scope IN ('all', 'swe_backend', 'fullstack', 'ai_ml_agentic', 'data_engineering')
    ),
    cited_chunk_ids UUID[] NOT NULL DEFAULT '{}',
    usage_count INTEGER NOT NULL DEFAULT 1,
    embedding vector(384) NOT NULL,
    approved_by_user BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_qa_memory_embedding ON qa_memory USING hnsw (embedding vector_cosine_ops);

-- 4. Discovered jobs catalog + deadline-aware priority queue
CREATE TABLE jobs_catalog (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    external_hash CHAR(64) NOT NULL UNIQUE, -- sha256(norm_company|norm_title|norm_location)
    source TEXT NOT NULL,                   -- 'greenhouse', 'lever', 'ashby', 'jobspy_linkedin', 'jobspy_indeed', 'manual'
    ats_provider TEXT NOT NULL CHECK (
        ats_provider IN (
            'greenhouse', 'lever', 'ashby', 'workday', 'icims',
            'successfactors', 'smartrecruiters', 'oracle_hcm', 'linkedin', 'other'
        )
    ),
    company TEXT NOT NULL,
    title TEXT NOT NULL,
    domain_tag TEXT NOT NULL CHECK (
        domain_tag IN ('swe_backend', 'fullstack', 'ai_ml_agentic', 'data_engineering', 'swe_general')
    ),
    location TEXT,
    is_remote BOOLEAN NOT NULL DEFAULT FALSE,
    apply_url TEXT NOT NULL,
    jd_text TEXT NOT NULL,
    jd_tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', coalesce(title, '') || ' ' || coalesce(jd_text, ''))) STORED,
    jd_embedding vector(384),
    posted_at TIMESTAMPTZ,
    apply_deadline TIMESTAMPTZ,
    is_starred BOOLEAN NOT NULL DEFAULT FALSE,
    hard_filter_passed BOOLEAN NOT NULL DEFAULT FALSE,
    hard_filter_reason TEXT,
    fit_score NUMERIC(5,2) NOT NULL DEFAULT 0.00,
    estimated_tokens INTEGER NOT NULL DEFAULT 1500,
    priority_score NUMERIC(6,2) NOT NULL DEFAULT 0.00,
    status TEXT NOT NULL DEFAULT 'discovered' CHECK (
        status IN (
            'discovered', 'rejected_filter', 'queued', 'running',
            'paused_quota', 'needs_hitl', 'needs_manual_finish',
            'applied', 'dry_run_passed', 'failed', 'expired',
            'oa_received', 'interview', 'rejected_company', 'offer'
        )
    ),
    langgraph_thread_id TEXT,
    last_error_code TEXT,
    last_error_detail TEXT,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_jobs_queue_pull ON jobs_catalog (status, is_starred DESC, apply_deadline ASC NULLS LAST, priority_score DESC);
CREATE INDEX idx_jobs_company ON jobs_catalog (lower(company));
CREATE INDEX idx_jobs_domain ON jobs_catalog (domain_tag);
CREATE INDEX idx_jobs_ats ON jobs_catalog (ats_provider);
CREATE INDEX idx_jobs_tsv ON jobs_catalog USING gin (jd_tsv);
CREATE INDEX idx_jobs_embedding ON jobs_catalog USING hnsw (jd_embedding vector_cosine_ops);

-- 5. Immutable audit log for every application run
CREATE TABLE application_logs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    job_id UUID NOT NULL REFERENCES jobs_catalog(id) ON DELETE CASCADE,
    run_mode TEXT NOT NULL CHECK (run_mode IN ('DRY_RUN', 'CO_PILOT', 'AUTO_SUBMIT')),
    browser_tier_used TEXT NOT NULL CHECK (browser_tier_used IN ('TIER_0_HTTP', 'TIER_1_LIGHTPANDA', 'TIER_2_PATCHRIGHT')),
    resume_track TEXT NOT NULL CHECK (
        resume_track IN ('swe_backend', 'fullstack', 'ai_ml_agentic', 'data_engineering')
    ),
    resume_variant_hash CHAR(64) NOT NULL,
    selected_chunk_ids UUID[] NOT NULL DEFAULT '{}',
    resume_storage_path TEXT,
    screenshot_storage_path TEXT,
    qa_transcript JSONB NOT NULL DEFAULT '[]', -- [{field_label, tier_used, retrieved_chunk_ids, answer, confidence, cache_hit}]
    critic_report JSONB NOT NULL DEFAULT '{}',
    total_tokens_used INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    outcome TEXT NOT NULL,
    trace_file_path TEXT,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_app_logs_job_id ON application_logs (job_id);
CREATE INDEX idx_app_logs_resume_track ON application_logs (resume_track);

-- 6. Real-time multi-provider free-tier quota ledger
CREATE TABLE quota_ledger (
    provider TEXT NOT NULL,                -- 'groq', 'nvidia', 'gemini', 'openrouter'
    model_tier TEXT NOT NULL,              -- 'small', 'large', 'vision'
    daily_budget_tokens INTEGER NOT NULL,
    tokens_used_today INTEGER NOT NULL DEFAULT 0,
    requests_used_today INTEGER NOT NULL DEFAULT 0,
    cooldown_until TIMESTAMPTZ,
    resets_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (provider, model_tier)
);

-- 7. Per-ATS domain cooldown & daily application cap tracker
CREATE TABLE ats_rate_limits (
    ats_provider TEXT PRIMARY KEY,
    last_submitted_at TIMESTAMPTZ,
    submits_today INTEGER NOT NULL DEFAULT 0,
    reset_date DATE NOT NULL DEFAULT CURRENT_DATE
);
```

## 2. Canonical `user_vault` JSONB Contracts (Pydantic v2 Validated)

### `profile_json`

```json
{
  "degree_legal_title": "B.Tech in Artificial Intelligence and Data Science",
  "degree_level": "Bachelor of Technology",
  "institution": "Example Institute of Technology",
  "cgpa": 8.5,
  "cgpa_scale": 10.0,
  "expected_graduation_year": 2027,
  "is_current_student": true,
  "available_for_full_time_now": true,
  "notice_period_days": 0,
  "requires_sponsorship": false,
  "work_authorized_countries": ["India"],
  "links": {
    "github": "https://github.com/username",
    "linkedin": "https://linkedin.com/in/username",
    "portfolio": "https://example.dev"
  },
  "coding_profiles": [
    {
      "platform": "LeetCode",
      "handle": "username",
      "rating": 2100,
      "badge": "Knight",
      "solved_count": 260
    },
    {
      "platform": "Codeforces",
      "handle": "username",
      "rating": 1450,
      "badge": "Specialist",
      "solved_count": null
    }
  ],
  "major_dropdown_priority": {
    "ai_data": [
      "Artificial Intelligence and Data Science",
      "Data Science",
      "Artificial Intelligence",
      "Computer Science and Engineering",
      "Computer Science"
    ],
    "cse_swe": [
      "Artificial Intelligence and Data Science",
      "Computer Science and Engineering",
      "Computer Science",
      "Data Science",
      "Information Technology"
    ]
  },
  "track_coursework": {
    "swe_backend": [
      "Data Structures & Algorithms",
      "Database Management Systems",
      "Operating Systems",
      "Computer Networks"
    ],
    "fullstack": [
      "Data Structures & Algorithms",
      "Database Management Systems",
      "Software Engineering",
      "Computer Networks"
    ],
    "ai_ml_agentic": [
      "Machine Learning",
      "Deep Learning",
      "Probability & Statistics",
      "Data Structures & Algorithms"
    ],
    "data_engineering": [
      "Database Management Systems",
      "Data Modeling & Warehousing",
      "Probability & Statistics",
      "Cloud Data Analytics"
    ]
  },
  "track_skill_order": {
    "swe_backend": ["Languages", "Backend & APIs", "Databases & Vector", "Cloud & DevOps", "AI & Agentic Systems"],
    "fullstack": ["Frontend", "Backend & APIs", "Languages", "Databases & Vector", "Cloud & DevOps"],
    "ai_ml_agentic": ["AI & Agentic Systems", "Languages", "Databases & Vector", "Backend & APIs", "Cloud & DevOps"],
    "data_engineering": ["Databases & Vector", "Languages", "AI & Agentic Systems", "Cloud & DevOps", "Backend & APIs"]
  },
  "skills_by_category": {
    "Languages": ["Python", "Java", "SQL", "TypeScript", "JavaScript"],
    "Backend & APIs": ["FastAPI", "Flask", "Node.js", "Express.js", "REST APIs"],
    "Frontend": ["React", "Next.js", "Tailwind CSS"],
    "Databases & Vector": ["PostgreSQL", "pgvector", "Supabase", "MongoDB", "Firebase"],
    "AI & Agentic Systems": ["LangGraph", "RAG", "MCP", "LLMs", "TensorFlow", "Keras", "Scikit-learn"],
    "Cloud & DevOps": ["Docker", "Git", "GitHub", "Railway", "Vercel"]
  }
}
```

### `preferences_json`

```json
{
  "target_domains": ["swe_backend", "fullstack", "ai_ml_agentic", "data_engineering", "swe_general"],
  "min_ctc_lpa": 10.0,
  "max_yoe_required": 1,
  "accepted_degree_patterns": [
    "computer science",
    "cse",
    "cs/it",
    "information technology",
    "data science",
    "artificial intelligence",
    "allied",
    "related field",
    "quantitative"
  ],
  "rejected_degree_patterns": [
    "phd required",
    "doctorate required",
    "mechanical engineering only",
    "civil engineering only"
  ],
  "blocked_companies": [],
  "preferred_locations": ["Chennai", "Bengaluru", "Hyderabad", "Remote"],
  "remote_ok": true,
  "min_fit_score": 72.0
}
```

## 3. Priority Pull SQL Query (Canonical)

Used by `scheduler/worker.py` on every tick and after quota reset sweeps:

```sql
SELECT *
FROM jobs_catalog
WHERE status IN ('queued', 'paused_quota')
  AND (apply_deadline IS NULL OR apply_deadline > NOW())
  AND (
      :allow_normal = TRUE
      OR is_starred = TRUE
      OR (apply_deadline IS NOT NULL AND apply_deadline <= NOW() + INTERVAL '24 hours')
  )
ORDER BY
    (is_starred OR (apply_deadline IS NOT NULL AND apply_deadline <= NOW() + INTERVAL '24 hours')) DESC,
    priority_score DESC,
    created_at ASC
LIMIT 1
FOR UPDATE SKIP LOCKED;
```

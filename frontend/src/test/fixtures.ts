/**
 * Deterministic fixtures shared by the offline test suite. Values are
 * deliberately boring: valid UUIDs, UTC timestamps, and no secrets.
 */
import type {
  AgentFieldFilledPayload,
  AgentHitlRequiredPayload,
  AgentStatusResponse,
  AgentStepPayload,
  ApplicationRunRecord,
  ConversionAnalyticsResponse,
  ExperienceChunk,
  JobCompletedPayload,
  JobDetailResponse,
  JobDiscoveredPayload,
  JobRecord,
  QaMemory,
  QuotaSummaryItem,
  QuotaUpdatedPayload,
  VaultResponse,
} from "@/lib/schemas";

export const JOB_ID = "5f0c1f8e-3a6d-4f4a-9f0e-5f6a7b8c9d01";
export const RUN_ID = "9b2d4c6e-8f01-4a3b-b5c7-d9e1f2a3b4c5";
export const CHUNK_ID = "1a2b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d";
export const MEMORY_ID = "7d8e9f01-2a3b-4c5d-8e9f-0a1b2c3d4e5f";
export const VAULT_ID = "3c4d5e6f-7a8b-4c9d-8e0f-1a2b3c4d5e6f";
export const RECORD_ID = "6e7f8a9b-0c1d-4e2f-9a3b-4c5d6e7f8a9b";

export const jobRecordFixture: JobRecord = {
  id: JOB_ID,
  external_hash: "gh:globex:backend-2026",
  source: "greenhouse",
  ats_provider: "greenhouse",
  company: "Globex",
  title: "Backend Engineer",
  domain_tag: "swe_backend",
  location: "Bengaluru, India",
  is_remote: false,
  apply_url: "https://boards.greenhouse.io/globex/jobs/123456",
  jd_text: "Build typed Python services with FastAPI and Postgres.",
  jd_embedding: null,
  posted_at: "2026-01-02T09:30:00.000Z",
  apply_deadline: "2026-02-15T18:29:59.000Z",
  is_starred: true,
  hard_filter_passed: true,
  hard_filter_reason: null,
  fit_score: 87.5,
  estimated_tokens: 1400,
  priority_score: 92.25,
  status: "applied",
  langgraph_thread_id: "thread-123",
  last_error_code: null,
  last_error_detail: null,
  attempt_count: 1,
  created_at: "2026-01-02T10:00:00.000Z",
  updated_at: "2026-01-05T11:00:00.000Z",
};

export const secondJobFixture: JobRecord = {
  ...jobRecordFixture,
  id: "8a9b0c1d-2e3f-4a5b-9c6d-7e8f9a0b1c2d",
  external_hash: "lever:initech:ml-2026",
  source: "lever",
  ats_provider: "lever",
  company: "Initech",
  title: "ML Platform Engineer",
  domain_tag: "ai_ml_agentic",
  apply_url: "https://jobs.lever.co/initech/abc789",
  is_starred: false,
  status: "needs_hitl",
  fit_score: 74,
  priority_score: 80,
  last_error_code: "LOW_CONFIDENCE_HITL_REQUIRED",
  last_error_detail: "Creative answer confidence 0.41 below floor.",
  attempt_count: 2,
};

export const applicationRunFixture: ApplicationRunRecord = {
  id: RECORD_ID,
  job_id: JOB_ID,
  run_mode: "AUTO_SUBMIT",
  browser_tier_used: "lightpanda",
  resume_track: "ai_ml_agentic",
  resume_variant_hash: "fnv1a64:9d2c7e4b8f10aabb",
  selected_chunk_ids: [CHUNK_ID],
  resume_storage_path: "resumes/globex/run-1.pdf",
  screenshot_storage_path: "screenshots/globex/run-1.webp",
  qa_transcript: [
    {
      field_label: "Why do you want to work here?",
      tier_used: 2,
      retrieved_chunk_ids: [CHUNK_ID],
      answer:
        "I want to build reliable data platforms; Globex's typed API work matches my verified FastAPI and Postgres projects.",
      confidence: 0.86,
      cache_hit: false,
    },
  ],
  critic_report: {
    passed: true,
    violations: [],
    checked_at: "2026-01-05T10:59:00.000Z",
    resume_track: "ai_ml_agentic",
  },
  total_tokens_used: 1180,
  duration_ms: 42_500,
  outcome: "applied",
  trace_file_path: "traces/2026-01-05/run-1.jsonl",
  applied_at: "2026-01-05T11:00:00.000Z",
};

export const jobDetailFixture: JobDetailResponse = {
  job: jobRecordFixture,
  application_logs: [applicationRunFixture],
  resume_pdf_url: "https://storage.example.test/signed/resume.pdf",
  screenshot_url: "https://storage.example.test/signed/screenshot.webp",
};

export const emptyJobDetailFixture: JobDetailResponse = {
  job: secondJobFixture,
  application_logs: [],
  resume_pdf_url: null,
  screenshot_url: null,
};

export const vaultFixture: VaultResponse = {
  id: VAULT_ID,
  full_name: "Ada Lovelace",
  email: "ada@example.test",
  phone: "+91 90000 00000",
  location_city: "Chennai",
  location_country: "India",
  profile_json: {
    degree_legal_title: "B.Tech in Artificial Intelligence and Data Science",
    degree_level: "B.Tech",
    institution: "Example Institute of Technology",
    cgpa: 8.7,
    cgpa_scale: 10,
    expected_graduation_year: 2027,
    is_current_student: true,
    available_for_full_time_now: false,
    notice_period_days: 0,
    requires_sponsorship: false,
    work_authorized_countries: ["India"],
    links: {
      github: "https://github.com/ada",
      linkedin: "https://linkedin.com/in/ada",
      portfolio: null,
    },
    coding_profiles: [
      {
        platform: "LeetCode",
        handle: "ada",
        rating: 1800,
        badge: "Knight",
        solved_count: 420,
      },
    ],
    major_dropdown_priority: {
      ai_data: [
        "Artificial Intelligence and Data Science",
        "Computer Science and Engineering (AI & DS)",
        "Computer Science and Engineering",
      ],
      cse_swe: ["Computer Science and Engineering", "Information Technology"],
    },
    track_coursework: {
      swe_backend: ["Database Systems", "Operating Systems"],
      fullstack: ["Web Technologies"],
      ai_ml_agentic: ["Machine Learning", "Deep Learning"],
      data_engineering: ["Data Warehousing"],
    },
    track_skill_order: {
      swe_backend: ["Python", "FastAPI", "PostgreSQL"],
      fullstack: ["TypeScript", "React", "FastAPI"],
      ai_ml_agentic: ["Python", "LangGraph", "pgvector"],
      data_engineering: ["SQL", "dbt", "Airflow"],
    },
    skills_by_category: {
      languages: ["Python", "TypeScript", "SQL"],
      backend: ["FastAPI", "PostgreSQL", "Redis"],
    },
  },
  preferences_json: {
    target_domains: ["swe_backend", "ai_ml_agentic"],
    min_ctc_lpa: 6,
    max_yoe_required: 0,
    accepted_degree_patterns: ["B.Tech", "B.E."],
    rejected_degree_patterns: ["MBA"],
    blocked_companies: [],
    preferred_locations: ["Chennai", "Bengaluru"],
    remote_ok: true,
    min_fit_score: 60,
  },
  base_typst_template: "= {{ full_name }}",
  updated_at: "2026-01-04T08:00:00.000Z",
  active_chunk_count: 1,
};

export const chunkFixture: ExperienceChunk = {
  id: CHUNK_ID,
  category: "project",
  title: "ApplyOS agentic pipeline",
  organization: "Personal project",
  date_range: "Sep 2025 – Nov 2025",
  tech_stack: ["Python", "LangGraph", "PostgreSQL"],
  track_tags: ["ai_ml_agentic", "swe_backend"],
  content:
    "Built a deterministic LangGraph pipeline with Postgres checkpointing and a local 384-dim embedding search.",
  metrics_json: [{ latency_ms: 420, tests: 312 }],
  embedding: [0.01, -0.02, 0.03],
  is_active: true,
  created_at: "2025-09-01T10:00:00.000Z",
  updated_at: "2025-11-30T10:00:00.000Z",
};

export const qaMemoryFixture: QaMemory = {
  id: MEMORY_ID,
  canonical_question: "Why do you want to work here?",
  answer_text:
    "I want to build reliable data platforms, which matches my verified FastAPI and Postgres projects.",
  question_category: "motivation",
  track_scope: "all",
  cited_chunk_ids: [CHUNK_ID],
  usage_count: 3,
  embedding: [0.02, 0.04],
  approved_by_user: true,
  created_at: "2025-12-01T10:00:00.000Z",
  updated_at: "2026-01-03T10:00:00.000Z",
};

export const quotaFixture: QuotaSummaryItem = {
  provider: "groq",
  model_tier: "large",
  daily_budget_tokens: 100_000,
  tokens_used_today: 85_000,
  used_ratio: 0.85,
  reserve_mode_active: true,
  resets_at: "2026-01-06T00:00:00.000Z",
};

export const agentStatusFixture: AgentStatusResponse = {
  scheduler_running: true,
  run_mode: "CO_PILOT",
  active_job_id: JOB_ID,
  quota_summary: [quotaFixture],
  daily_submits_used: 7,
  daily_submits_cap: 20,
};

export const analyticsFixture: ConversionAnalyticsResponse = {
  total: { applied: 10, oa_received: 5, interview: 2, offer: 1 },
  by_resume_track: {
    swe_backend: { applied: 6, oa_received: 3, interview: 1, offer: 0 },
    ai_ml_agentic: { applied: 4, oa_received: 2, interview: 1, offer: 1 },
  },
  by_domain_tag: {
    swe_backend: { applied: 6, oa_received: 3, interview: 1, offer: 0 },
    ai_ml_agentic: { applied: 4, oa_received: 2, interview: 1, offer: 1 },
  },
  by_ats_provider: {
    greenhouse: { applied: 7, oa_received: 4, interview: 2, offer: 1 },
    lever: { applied: 3, oa_received: 1, interview: 0, offer: 0 },
  },
};

export const jobDiscoveredPayloadFixture: JobDiscoveredPayload = {
  job_id: JOB_ID,
  company: "Globex",
  title: "Backend Engineer",
  domain_tag: "swe_backend",
  ats_provider: "greenhouse",
  fit_score: 87.5,
  hard_filter_passed: true,
};

export const agentStepPayloadFixture: AgentStepPayload = {
  run_id: RUN_ID,
  job_id: JOB_ID,
  node: "tier0_deterministic_fill",
  browser_tier: "lightpanda",
  resume_track: "swe_backend",
  message: "Filled 14 identity fields deterministically.",
  timestamp: "2026-01-05T10:58:00.000Z",
};

export const agentFieldFilledPayloadFixture: AgentFieldFilledPayload = {
  run_id: RUN_ID,
  job_id: JOB_ID,
  field_label: "Why do you want to work here?",
  tier_used: 2,
  confidence: 0.86,
  cache_hit: false,
};

export const agentHitlPayloadFixture: AgentHitlRequiredPayload = {
  run_id: RUN_ID,
  job_id: JOB_ID,
  company: "Globex",
  reason: "CO_PILOT_SUBMIT_APPROVAL",
  payload: { question: "Ready to submit?", draft_answer: "Yes." },
};

export const quotaUpdatedPayloadFixture: QuotaUpdatedPayload = {
  provider: "groq",
  model_tier: "large",
  used_ratio: 0.85,
  reserve_mode_active: true,
  resets_at: "2026-01-06T00:00:00.000Z",
};

export const jobCompletedPayloadFixture: JobCompletedPayload = {
  run_id: RUN_ID,
  job_id: JOB_ID,
  status: "applied",
  resume_track: "swe_backend",
  outcome: "applied",
  total_tokens_used: 1180,
  duration_ms: 42_500,
};

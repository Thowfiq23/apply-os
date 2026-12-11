/**
 * Strict Zod contracts mirroring `docs/API_CONTRACTS.md` and the FastAPI
 * response models. Every boundary (REST response, request payload, SSE frame)
 * is parsed through these schemas before it reaches a component.
 */
import { z } from "zod";

/* -------------------------------------------------------------------------- */
/* Canonical enums                                                            */
/* -------------------------------------------------------------------------- */

export const applyErrorCodeSchema = z.enum([
  "HARD_FILTER_DISQUALIFIED",
  "JOB_EXPIRED",
  "QUOTA_ALL_PROVIDERS_EXHAUSTED",
  "BROWSER_LIGHTPANDA_UNAVAILABLE",
  "ATS_IFRAME_ESCALATION_NEEDED",
  "ATS_SELECTOR_DRIFT",
  "MAJOR_DROPDOWN_HITL_REQUIRED",
  "CAPTCHA_HITL_REQUIRED",
  "OTP_HITL_REQUIRED",
  "CRITIC_VALIDATION_FAILED",
  "LOW_CONFIDENCE_HITL_REQUIRED",
  "TYPST_COMPILE_ERROR",
  "NETWORK_TIMEOUT",
  "ATS_RATE_LIMITED",
]);

export const jobStatusSchema = z.enum([
  "discovered",
  "rejected_filter",
  "queued",
  "running",
  "paused_quota",
  "needs_hitl",
  "needs_manual_finish",
  "applied",
  "dry_run_passed",
  "failed",
  "expired",
  "oa_received",
  "interview",
  "rejected_company",
  "offer",
]);

export const domainTagSchema = z.enum([
  "swe_backend",
  "fullstack",
  "ai_ml_agentic",
  "data_engineering",
  "swe_general",
]);

export const resumeTrackSchema = z.enum([
  "swe_backend",
  "fullstack",
  "ai_ml_agentic",
  "data_engineering",
]);

export const atsProviderSchema = z.enum([
  "greenhouse",
  "lever",
  "ashby",
  "workday",
  "icims",
  "successfactors",
  "smartrecruiters",
  "oracle_hcm",
  "linkedin",
  "other",
]);

export const runModeSchema = z.enum(["DRY_RUN", "CO_PILOT", "AUTO_SUBMIT"]);

export const trackScopeSchema = z.enum([
  "all",
  "swe_backend",
  "fullstack",
  "ai_ml_agentic",
  "data_engineering",
]);

export const experienceCategorySchema = z.enum([
  "project",
  "internship",
  "work",
  "achievement",
  "skill_story",
  "certification",
]);

export const llmProviderSchema = z.enum(["groq", "nvidia", "gemini", "openrouter"]);

export const modelTierSchema = z.enum(["small", "large", "vision"]);

export const hitlReasonSchema = z.enum([
  "CO_PILOT_SUBMIT_APPROVAL",
  "CAPTCHA_HITL_REQUIRED",
  "OTP_HITL_REQUIRED",
  "MAJOR_DROPDOWN_HITL_REQUIRED",
  "LOW_CONFIDENCE_REVIEW",
  "QUOTA_EXHAUSTED_MANUAL_FINISH",
]);

export const applicationOutcomeSchema = z.enum(["applied", "dry_run_passed", "failed"]);

export const jobSortFieldSchema = z.enum([
  "priority_score",
  "fit_score",
  "apply_deadline",
  "applied_at",
]);

export const sseEventNameSchema = z.enum([
  "job.discovered",
  "agent.step",
  "agent.field_filled",
  "agent.hitl_required",
  "quota.updated",
  "job.completed",
]);

/* -------------------------------------------------------------------------- */
/* Primitive contracts                                                        */
/* -------------------------------------------------------------------------- */

export const uuidSchema = z.string().uuid();
export const dateTimeSchema = z.string().datetime({ offset: true });

export type JsonValue =
  | string
  | number
  | boolean
  | null
  | JsonValue[]
  | { [key: string]: JsonValue };

export const jsonValueSchema: z.ZodType<JsonValue> = z.lazy(() =>
  z.union([
    z.string(),
    z.number(),
    z.boolean(),
    z.null(),
    z.array(jsonValueSchema),
    z.record(jsonValueSchema),
  ]),
);

export const metricValueSchema = z.union([z.string(), z.number(), z.boolean(), z.null()]);
export const metricsEntrySchema = z.record(metricValueSchema);

export const errorIssueSchema = z
  .object({
    loc: z.array(z.string()).default([]),
    msg: z.string(),
    type: z.string(),
  })
  .strict();

export const apiErrorResponseSchema = z
  .object({
    error_code: applyErrorCodeSchema,
    detail: z.string(),
    issues: z.array(errorIssueSchema).default([]),
  })
  .strict();

/* -------------------------------------------------------------------------- */
/* Vault / profile contracts                                                  */
/* -------------------------------------------------------------------------- */

export const profileLinksSchema = z
  .object({
    github: z.string().nullable(),
    linkedin: z.string().nullable(),
    portfolio: z.string().nullable(),
  })
  .strict();

export const codingProfileSchema = z
  .object({
    platform: z.string(),
    handle: z.string(),
    rating: z.number().int().nullable(),
    badge: z.string().nullable(),
    solved_count: z.number().int().nullable(),
  })
  .strict();

export const majorDropdownPrioritySchema = z
  .object({
    ai_data: z.array(z.string()),
    cse_swe: z.array(z.string()),
  })
  .strict();

export const profileJsonSchema = z
  .object({
    degree_legal_title: z.string(),
    degree_level: z.string(),
    institution: z.string(),
    cgpa: z.number(),
    cgpa_scale: z.number(),
    expected_graduation_year: z.number().int(),
    is_current_student: z.boolean(),
    available_for_full_time_now: z.boolean(),
    notice_period_days: z.number().int(),
    requires_sponsorship: z.boolean(),
    work_authorized_countries: z.array(z.string()),
    links: profileLinksSchema,
    coding_profiles: z.array(codingProfileSchema),
    major_dropdown_priority: majorDropdownPrioritySchema,
    track_coursework: z.record(resumeTrackSchema, z.array(z.string())),
    track_skill_order: z.record(resumeTrackSchema, z.array(z.string())),
    skills_by_category: z.record(z.array(z.string())),
  })
  .strict();

export const preferencesJsonSchema = z
  .object({
    target_domains: z.array(domainTagSchema),
    min_ctc_lpa: z.number(),
    max_yoe_required: z.number().int(),
    accepted_degree_patterns: z.array(z.string()),
    rejected_degree_patterns: z.array(z.string()),
    blocked_companies: z.array(z.string()),
    preferred_locations: z.array(z.string()),
    remote_ok: z.boolean(),
    min_fit_score: z.number().min(0).max(100),
  })
  .strict();

export const vaultResponseSchema = z
  .object({
    id: uuidSchema,
    full_name: z.string(),
    email: z.string(),
    phone: z.string(),
    location_city: z.string(),
    location_country: z.string(),
    profile_json: profileJsonSchema,
    preferences_json: preferencesJsonSchema,
    base_typst_template: z.string(),
    updated_at: dateTimeSchema.nullable().default(null),
    active_chunk_count: z.number().int().min(0),
  })
  .strict();

export const vaultUpdateRequestSchema = z
  .object({
    full_name: z.string().nullable().optional(),
    email: z.string().nullable().optional(),
    phone: z.string().nullable().optional(),
    location_city: z.string().nullable().optional(),
    location_country: z.string().nullable().optional(),
    profile_json: profileJsonSchema.nullable().optional(),
    preferences_json: preferencesJsonSchema.nullable().optional(),
    base_typst_template: z.string().nullable().optional(),
  })
  .strict();

/* -------------------------------------------------------------------------- */
/* Experience chunks                                                          */
/* -------------------------------------------------------------------------- */

export const experienceChunkSchema = z
  .object({
    id: uuidSchema,
    category: experienceCategorySchema,
    title: z.string(),
    organization: z.string().nullable().default(null),
    date_range: z.string().nullable().default(null),
    tech_stack: z.array(z.string()).default([]),
    track_tags: z.array(resumeTrackSchema).default([]),
    content: z.string(),
    metrics_json: z.array(metricsEntrySchema).default([]),
    embedding: z.array(z.number()).default([]),
    is_active: z.boolean().default(true),
    created_at: dateTimeSchema.nullable().default(null),
    updated_at: dateTimeSchema.nullable().default(null),
  })
  .strict();

export const chunkCreateRequestSchema = z
  .object({
    category: experienceCategorySchema,
    title: z.string().min(1),
    content: z.string().min(1),
    organization: z.string().nullable().optional(),
    date_range: z.string().nullable().optional(),
    tech_stack: z.array(z.string()).default([]),
    track_tags: z.array(resumeTrackSchema).default([]),
    metrics_json: z.array(metricsEntrySchema).default([]),
  })
  .strict();

export const chunkUpdateRequestSchema = z
  .object({
    category: experienceCategorySchema.optional(),
    title: z.string().min(1).optional(),
    content: z.string().min(1).optional(),
    organization: z.string().nullable().optional(),
    date_range: z.string().nullable().optional(),
    tech_stack: z.array(z.string()).optional(),
    track_tags: z.array(resumeTrackSchema).optional(),
    metrics_json: z.array(metricsEntrySchema).optional(),
  })
  .strict();

/* -------------------------------------------------------------------------- */
/* Q&A memory                                                                 */
/* -------------------------------------------------------------------------- */

export const qaMemorySchema = z
  .object({
    id: uuidSchema,
    canonical_question: z.string(),
    answer_text: z.string(),
    question_category: z.string(),
    track_scope: trackScopeSchema.default("all"),
    cited_chunk_ids: z.array(uuidSchema).default([]),
    usage_count: z.number().int().min(1).default(1),
    embedding: z.array(z.number()).default([]),
    approved_by_user: z.boolean().default(true),
    created_at: dateTimeSchema.nullable().default(null),
    updated_at: dateTimeSchema.nullable().default(null),
  })
  .strict();

export const qaMemoryUpdateRequestSchema = z
  .object({
    canonical_question: z.string().min(1).optional(),
    answer_text: z.string().min(1).optional(),
    question_category: z.string().min(1).optional(),
    track_scope: trackScopeSchema.optional(),
    approved_by_user: z.boolean().optional(),
  })
  .strict();

/* -------------------------------------------------------------------------- */
/* Resume preview                                                             */
/* -------------------------------------------------------------------------- */

export const resumePreviewRequestSchema = z
  .object({
    resume_track: resumeTrackSchema,
    jd_text: z.string().nullable().optional(),
  })
  .strict();

/* -------------------------------------------------------------------------- */
/* Discovery                                                                  */
/* -------------------------------------------------------------------------- */

export const discoveryRunRequestSchema = z
  .object({
    sources: z.array(z.string()).nullable().optional(),
    queries: z.array(z.string()).nullable().optional(),
  })
  .strict();

export const discoverySourceErrorSchema = z
  .object({
    source: z.string().min(1),
    target: z.string(),
    error_code: applyErrorCodeSchema,
    detail: z.string().min(1),
  })
  .strict();

export const discoveryRunSummarySchema = z
  .object({
    fetched_count: z.number().int().min(0),
    deduped_count: z.number().int().min(0),
    hard_rejected_count: z.number().int().min(0),
    queued_count: z.number().int().min(0),
    discovered_below_threshold_count: z.number().int().min(0),
    errors: z.array(discoverySourceErrorSchema).default([]),
  })
  .strict();

/* -------------------------------------------------------------------------- */
/* Jobs CRM                                                                   */
/* -------------------------------------------------------------------------- */

export const jobRecordSchema = z
  .object({
    id: uuidSchema,
    external_hash: z.string(),
    source: z.string(),
    ats_provider: atsProviderSchema,
    company: z.string(),
    title: z.string(),
    domain_tag: domainTagSchema,
    location: z.string().nullable().default(null),
    is_remote: z.boolean().default(false),
    apply_url: z.string(),
    jd_text: z.string(),
    jd_embedding: z.array(z.number()).nullable().default(null),
    posted_at: dateTimeSchema.nullable().default(null),
    apply_deadline: dateTimeSchema.nullable().default(null),
    is_starred: z.boolean().default(false),
    hard_filter_passed: z.boolean().default(false),
    hard_filter_reason: z.string().nullable().default(null),
    fit_score: z.number().min(0).max(100).default(0),
    estimated_tokens: z.number().int().min(0).default(1500),
    priority_score: z.number().min(0).default(0),
    status: jobStatusSchema.default("discovered"),
    langgraph_thread_id: z.string().nullable().default(null),
    last_error_code: applyErrorCodeSchema.nullable().default(null),
    last_error_detail: z.string().nullable().default(null),
    attempt_count: z.number().int().min(0).default(0),
    created_at: dateTimeSchema.nullable().default(null),
    updated_at: dateTimeSchema.nullable().default(null),
  })
  .strict();

export const manualJobCreateRequestSchema = z
  .object({
    apply_url: z.string().min(1),
    company: z.string().min(1),
    title: z.string().min(1),
    domain_tag: domainTagSchema.nullable().optional(),
    apply_deadline: dateTimeSchema.nullable().optional(),
    is_starred: z.boolean().default(false),
  })
  .strict();

export const jobPatchRequestSchema = z
  .object({
    is_starred: z.boolean().optional(),
    apply_deadline: dateTimeSchema.nullable().optional(),
    domain_tag: domainTagSchema.nullable().optional(),
    status: jobStatusSchema.optional(),
  })
  .strict();

export const qaTranscriptEntrySchema = z
  .object({
    field_label: z.string(),
    tier_used: z.number().int().min(0).max(2),
    retrieved_chunk_ids: z.array(uuidSchema),
    answer: z.string(),
    confidence: z.number().min(0).max(1),
    cache_hit: z.boolean().default(false),
  })
  .strict();

export const criticViolationSchema = z
  .object({
    rule: z.string(),
    message: z.string(),
    code: applyErrorCodeSchema.default("CRITIC_VALIDATION_FAILED"),
    field_label: z.string().nullable().default(null),
  })
  .strict();

export const criticReportSchema = z
  .object({
    passed: z.boolean(),
    violations: z.array(criticViolationSchema).default([]),
    checked_at: dateTimeSchema.nullable().default(null),
    resume_track: resumeTrackSchema.nullable().default(null),
  })
  .strict();

export const applicationRunRecordSchema = z
  .object({
    id: uuidSchema,
    job_id: uuidSchema,
    run_mode: z.string(),
    browser_tier_used: z.string(),
    resume_track: z.string(),
    resume_variant_hash: z.string().default(""),
    selected_chunk_ids: z.array(uuidSchema).default([]),
    resume_storage_path: z.string().nullable().default(null),
    screenshot_storage_path: z.string().nullable().default(null),
    qa_transcript: z.array(qaTranscriptEntrySchema).default([]),
    critic_report: criticReportSchema.nullable().default(null),
    total_tokens_used: z.number().int().min(0).default(0),
    duration_ms: z.number().int().min(0).default(0),
    outcome: applicationOutcomeSchema,
    trace_file_path: z.string().nullable().default(null),
    applied_at: dateTimeSchema,
  })
  .strict();

export const jobDetailResponseSchema = z
  .object({
    job: jobRecordSchema,
    application_logs: z.array(applicationRunRecordSchema).default([]),
    resume_pdf_url: z.string().nullable().default(null),
    screenshot_url: z.string().nullable().default(null),
  })
  .strict();

/* -------------------------------------------------------------------------- */
/* Conversion analytics                                                       */
/* -------------------------------------------------------------------------- */

export const conversionStageCountsSchema = z
  .object({
    applied: z.number().int().min(0).default(0),
    oa_received: z.number().int().min(0).default(0),
    interview: z.number().int().min(0).default(0),
    offer: z.number().int().min(0).default(0),
  })
  .strict();

export const conversionAnalyticsResponseSchema = z
  .object({
    total: conversionStageCountsSchema,
    by_resume_track: z.record(z.string(), conversionStageCountsSchema),
    by_domain_tag: z.record(z.string(), conversionStageCountsSchema),
    by_ats_provider: z.record(z.string(), conversionStageCountsSchema),
  })
  .strict();

/* -------------------------------------------------------------------------- */
/* Agent status, quota, control                                               */
/* -------------------------------------------------------------------------- */

export const quotaSummaryItemSchema = z
  .object({
    provider: llmProviderSchema,
    model_tier: modelTierSchema,
    daily_budget_tokens: z.number().int().min(0),
    tokens_used_today: z.number().int().min(0),
    used_ratio: z.number().min(0).max(1),
    reserve_mode_active: z.boolean(),
    resets_at: dateTimeSchema,
  })
  .strict();

export const agentStatusResponseSchema = z
  .object({
    scheduler_running: z.boolean(),
    run_mode: runModeSchema,
    active_job_id: uuidSchema.nullable().default(null),
    quota_summary: z.array(quotaSummaryItemSchema).default([]),
    daily_submits_used: z.number().int().min(0),
    daily_submits_cap: z.number().int().min(1),
  })
  .strict();

export const agentControlRequestSchema = z
  .object({
    action: z.enum(["start", "pause", "set_mode"]),
    run_mode: runModeSchema.optional(),
  })
  .strict()
  .superRefine((value, context) => {
    if (value.action === "set_mode" && value.run_mode === undefined) {
      context.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["run_mode"],
        message: "run_mode is required when action is set_mode",
      });
    }
  });

export const agentControlResponseSchema = z
  .object({
    scheduler_running: z.boolean(),
    run_mode: runModeSchema,
  })
  .strict();

/* -------------------------------------------------------------------------- */
/* HITL resume                                                                */
/* -------------------------------------------------------------------------- */

export const hitlEditedAnswerSchema = z
  .object({
    field_id: z.string().min(1),
    field_label: z.string().min(1).nullable().optional(),
    answer: z.string().min(1),
    save_to_qa_memory: z.boolean().default(false),
    track_scope: trackScopeSchema.nullable().optional(),
  })
  .strict();

export const hitlResumeRequestSchema = z
  .object({
    decision: z.enum(["approve", "edit", "abort"]),
    otp_code: z
      .string()
      .regex(/^\d{4,10}$/, "otp_code must be 4 to 10 digits")
      .nullable()
      .optional(),
    captcha_solved: z.boolean().nullable().optional(),
    selected_major_option: z.string().trim().min(1).nullable().optional(),
    edited_answers: z.array(hitlEditedAnswerSchema).default([]),
  })
  .strict();

/* -------------------------------------------------------------------------- */
/* Agent execution results                                                    */
/* -------------------------------------------------------------------------- */

export const jobExecutionOutcomeSchema = z
  .object({
    status: jobStatusSchema,
    error_code: applyErrorCodeSchema.nullable().default(null),
    langgraph_thread_id: z.string().nullable().default(null),
    resume_track_used: resumeTrackSchema.nullable().default(null),
    resume_variant_hash: z.string().nullable().default(null),
    retryable: z.boolean().default(false),
  })
  .strict();

export const deleteResponseSchema = z.object({ deleted: z.boolean() }).strict();

/* -------------------------------------------------------------------------- */
/* Server-sent events                                                         */
/* -------------------------------------------------------------------------- */

export const jobDiscoveredPayloadSchema = z
  .object({
    job_id: z.string().min(1),
    company: z.string(),
    title: z.string(),
    domain_tag: domainTagSchema,
    ats_provider: atsProviderSchema,
    fit_score: z.number(),
    hard_filter_passed: z.boolean(),
  })
  .strict();

export const agentStepPayloadSchema = z
  .object({
    run_id: z.string().min(1),
    job_id: z.string().min(1),
    node: z.string(),
    browser_tier: z.string(),
    resume_track: resumeTrackSchema,
    message: z.string(),
    timestamp: z.string().min(1),
  })
  .strict();

export const agentFieldFilledPayloadSchema = z
  .object({
    run_id: z.string().min(1),
    job_id: z.string().min(1),
    field_label: z.string(),
    tier_used: z.number().int().min(0).max(2),
    confidence: z.number().min(0).max(1),
    cache_hit: z.boolean(),
  })
  .strict();

export const agentHitlRequiredPayloadSchema = z
  .object({
    run_id: z.string().min(1),
    job_id: z.string().min(1),
    company: z.string(),
    reason: hitlReasonSchema,
    payload: z.record(jsonValueSchema).default({}),
  })
  .strict();

export const quotaUpdatedPayloadSchema = z
  .object({
    provider: llmProviderSchema,
    model_tier: modelTierSchema,
    used_ratio: z.number().min(0).max(1),
    reserve_mode_active: z.boolean(),
    resets_at: dateTimeSchema,
  })
  .strict();

export const jobCompletedPayloadSchema = z
  .object({
    run_id: z.string().min(1),
    job_id: z.string().min(1),
    status: jobStatusSchema,
    resume_track: resumeTrackSchema,
    outcome: applicationOutcomeSchema,
    total_tokens_used: z.number().int().min(0),
    duration_ms: z.number().int().min(0),
  })
  .strict();

export const agentStreamEventSchema = z.discriminatedUnion("event", [
  z.object({ event: z.literal("job.discovered"), data: jobDiscoveredPayloadSchema }).strict(),
  z.object({ event: z.literal("agent.step"), data: agentStepPayloadSchema }).strict(),
  z
    .object({ event: z.literal("agent.field_filled"), data: agentFieldFilledPayloadSchema })
    .strict(),
  z
    .object({ event: z.literal("agent.hitl_required"), data: agentHitlRequiredPayloadSchema })
    .strict(),
  z.object({ event: z.literal("quota.updated"), data: quotaUpdatedPayloadSchema }).strict(),
  z.object({ event: z.literal("job.completed"), data: jobCompletedPayloadSchema }).strict(),
]);

/**
 * Parse one raw SSE frame. Unknown names, malformed JSON, and payloads that do
 * not match the contract return `null` so the stream can skip them safely.
 */
export function parseAgentStreamEvent(eventName: string, rawData: string): AgentStreamEvent | null {
  const parsedName = sseEventNameSchema.safeParse(eventName);
  if (!parsedName.success) {
    return null;
  }
  let payload: unknown;
  try {
    payload = JSON.parse(rawData);
  } catch {
    return null;
  }
  const parsed = agentStreamEventSchema.safeParse({
    event: parsedName.data,
    data: payload,
  });
  return parsed.success ? parsed.data : null;
}

/* -------------------------------------------------------------------------- */
/* Inferred types                                                             */
/* -------------------------------------------------------------------------- */

export type ApplyErrorCode = z.infer<typeof applyErrorCodeSchema>;
export type JobStatus = z.infer<typeof jobStatusSchema>;
export type DomainTag = z.infer<typeof domainTagSchema>;
export type ResumeTrack = z.infer<typeof resumeTrackSchema>;
export type AtsProvider = z.infer<typeof atsProviderSchema>;
export type RunMode = z.infer<typeof runModeSchema>;
export type TrackScope = z.infer<typeof trackScopeSchema>;
export type ExperienceCategory = z.infer<typeof experienceCategorySchema>;
export type LlmProvider = z.infer<typeof llmProviderSchema>;
export type ModelTier = z.infer<typeof modelTierSchema>;
export type HitlReason = z.infer<typeof hitlReasonSchema>;
export type ApplicationOutcome = z.infer<typeof applicationOutcomeSchema>;
export type JobSortField = z.infer<typeof jobSortFieldSchema>;
export type SseEventName = z.infer<typeof sseEventNameSchema>;

export type ErrorIssue = z.infer<typeof errorIssueSchema>;
export type ApiErrorResponse = z.infer<typeof apiErrorResponseSchema>;

export type ProfileLinks = z.infer<typeof profileLinksSchema>;
export type CodingProfile = z.infer<typeof codingProfileSchema>;
export type MajorDropdownPriority = z.infer<typeof majorDropdownPrioritySchema>;
export type ProfileJson = z.infer<typeof profileJsonSchema>;
export type PreferencesJson = z.infer<typeof preferencesJsonSchema>;
export type VaultResponse = z.infer<typeof vaultResponseSchema>;
export type VaultUpdateRequest = z.infer<typeof vaultUpdateRequestSchema>;

export type ExperienceChunk = z.infer<typeof experienceChunkSchema>;
export type ChunkCreateRequest = z.input<typeof chunkCreateRequestSchema>;
export type ChunkUpdateRequest = z.input<typeof chunkUpdateRequestSchema>;

export type QaMemory = z.infer<typeof qaMemorySchema>;
export type QaMemoryUpdateRequest = z.infer<typeof qaMemoryUpdateRequestSchema>;

export type ResumePreviewRequest = z.infer<typeof resumePreviewRequestSchema>;
export type DiscoveryRunRequest = z.infer<typeof discoveryRunRequestSchema>;
export type DiscoveryRunSummary = z.infer<typeof discoveryRunSummarySchema>;

export type JobRecord = z.infer<typeof jobRecordSchema>;
export type ManualJobCreateRequest = z.input<typeof manualJobCreateRequestSchema>;
export type JobPatchRequest = z.input<typeof jobPatchRequestSchema>;
export type QaTranscriptEntry = z.infer<typeof qaTranscriptEntrySchema>;
export type CriticReport = z.infer<typeof criticReportSchema>;
export type ApplicationRunRecord = z.infer<typeof applicationRunRecordSchema>;
export type JobDetailResponse = z.infer<typeof jobDetailResponseSchema>;

export type ConversionStageCounts = z.infer<typeof conversionStageCountsSchema>;
export type ConversionAnalyticsResponse = z.infer<typeof conversionAnalyticsResponseSchema>;

export type QuotaSummaryItem = z.infer<typeof quotaSummaryItemSchema>;
export type AgentStatusResponse = z.infer<typeof agentStatusResponseSchema>;
export type AgentControlRequest = z.infer<typeof agentControlRequestSchema>;
export type AgentControlResponse = z.infer<typeof agentControlResponseSchema>;

export type HitlEditedAnswer = z.input<typeof hitlEditedAnswerSchema>;
export type HitlResumeRequest = z.input<typeof hitlResumeRequestSchema>;

export type JobExecutionOutcome = z.infer<typeof jobExecutionOutcomeSchema>;
export type DeleteResponse = z.infer<typeof deleteResponseSchema>;

export type JobDiscoveredPayload = z.infer<typeof jobDiscoveredPayloadSchema>;
export type AgentStepPayload = z.infer<typeof agentStepPayloadSchema>;
export type AgentFieldFilledPayload = z.infer<typeof agentFieldFilledPayloadSchema>;
export type AgentHitlRequiredPayload = z.infer<typeof agentHitlRequiredPayloadSchema>;
export type QuotaUpdatedPayload = z.infer<typeof quotaUpdatedPayloadSchema>;
export type JobCompletedPayload = z.infer<typeof jobCompletedPayloadSchema>;
export type AgentStreamEvent = z.infer<typeof agentStreamEventSchema>;

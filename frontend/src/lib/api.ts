/**
 * Typed REST client for the ApplyOS control plane.
 *
 * Every response is validated with Zod before it is handed to a component, and
 * every non-2xx body is normalized into a typed `ApiClientError` that carries
 * the backend `ApplyErrorCode`, sanitized issues, and HTTP status.
 */
import { z } from "zod";

import {
  agentControlResponseSchema,
  agentStatusResponseSchema,
  apiErrorResponseSchema,
  chunkCreateRequestSchema,
  chunkUpdateRequestSchema,
  conversionAnalyticsResponseSchema,
  deleteResponseSchema,
  discoveryRunSummarySchema,
  experienceChunkSchema,
  hitlResumeRequestSchema,
  jobDetailResponseSchema,
  jobExecutionOutcomeSchema,
  jobPatchRequestSchema,
  jobRecordSchema,
  manualJobCreateRequestSchema,
  qaMemorySchema,
  qaMemoryUpdateRequestSchema,
  resumePreviewRequestSchema,
  vaultResponseSchema,
  vaultUpdateRequestSchema,
  type AgentControlRequest,
  type AgentControlResponse,
  type AgentStatusResponse,
  type ApplyErrorCode,
  type AtsProvider,
  type ChunkCreateRequest,
  type ChunkUpdateRequest,
  type ConversionAnalyticsResponse,
  type DeleteResponse,
  type DiscoveryRunRequest,
  type DiscoveryRunSummary,
  type DomainTag,
  type ErrorIssue,
  type ExperienceCategory,
  type ExperienceChunk,
  type HitlResumeRequest,
  type JobDetailResponse,
  type JobExecutionOutcome,
  type JobPatchRequest,
  type JobRecord,
  type JobSortField,
  type ManualJobCreateRequest,
  type QaMemory,
  type QaMemoryUpdateRequest,
  type ResumePreviewRequest,
  type ResumeTrack,
  type TrackScope,
  type VaultResponse,
  type VaultUpdateRequest,
} from "./schemas";

const DEFAULT_API_BASE_URL = "http://127.0.0.1:8000";

export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? DEFAULT_API_BASE_URL
).replace(/\/+$/, "");

export interface ApiClientConfig {
  baseUrl?: string | undefined;
  fetchImpl?: typeof fetch | undefined;
}

export interface ApiClientErrorInit {
  code: ApplyErrorCode;
  detail: string;
  status: number;
  issues?: ErrorIssue[] | undefined;
}

export class ApiClientError extends Error {
  readonly code: ApplyErrorCode;
  readonly status: number;
  readonly issues: ErrorIssue[];

  constructor(init: ApiClientErrorInit) {
    super(init.detail);
    this.name = "ApiClientError";
    this.code = init.code;
    this.status = init.status;
    this.issues = init.issues ?? [];
  }
}

export function isApiClientError(error: unknown): error is ApiClientError {
  return error instanceof ApiClientError;
}

export function describeApiError(error: unknown): string {
  if (error instanceof ApiClientError) {
    return `${error.message} (${error.code})`;
  }
  if (error instanceof Error) {
    return error.message;
  }
  return "Unexpected client error.";
}

function toIssues(issues: z.ZodIssue[]): ErrorIssue[] {
  return issues.map((issue) => ({
    loc: issue.path.map((part) => String(part)),
    msg: issue.message,
    type: issue.code,
  }));
}

async function readJson(response: Response): Promise<unknown> {
  const text = await response.text();
  if (text.length === 0) {
    return null;
  }
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return null;
  }
}

function toApiError(status: number, body: unknown): ApiClientError {
  const parsed = apiErrorResponseSchema.safeParse(body);
  if (parsed.success) {
    return new ApiClientError({
      code: parsed.data.error_code,
      detail: parsed.data.detail,
      status,
      issues: parsed.data.issues,
    });
  }
  return new ApiClientError({
    code: "CRITIC_VALIDATION_FAILED",
    detail: `Request failed with status ${status}.`,
    status,
    issues: [],
  });
}

export type QueryValue = string | number | boolean | null | undefined;

export function buildQuery(params: Record<string, QueryValue>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") {
      continue;
    }
    search.set(key, String(value));
  }
  const query = search.toString();
  return query.length > 0 ? `?${query}` : "";
}

export interface JobListFilters {
  company?: string | undefined;
  domain?: DomainTag | undefined;
  resume_track?: ResumeTrack | undefined;
  ats_provider?: AtsProvider | undefined;
  status?: string | undefined;
  min_fit_score?: number | undefined;
  sort_by?: JobSortField | undefined;
  limit?: number | undefined;
  offset?: number | undefined;
}

export interface ChunkListFilters {
  category?: ExperienceCategory | undefined;
  track_tag?: ResumeTrack | undefined;
}

export function createApiClient(config: ApiClientConfig = {}) {
  const baseUrl = (config.baseUrl ?? API_BASE_URL).replace(/\/+$/, "");
  const doFetch: typeof fetch =
    config.fetchImpl ?? ((input: RequestInfo | URL, init?: RequestInit) => fetch(input, init));

  async function request<T>(
    path: string,
    schema: z.ZodType<T, z.ZodTypeDef, unknown>,
    init: RequestInit = {},
  ): Promise<T> {
    const headers = new Headers(init.headers);
    headers.set("Accept", "application/json");
    if (init.body !== undefined) {
      headers.set("Content-Type", "application/json");
    }

    let response: Response;
    try {
      response = await doFetch(`${baseUrl}${path}`, { ...init, headers });
    } catch {
      throw new ApiClientError({
        code: "NETWORK_TIMEOUT",
        detail: "Unable to reach the ApplyOS API.",
        status: 0,
        issues: [],
      });
    }

    const body = await readJson(response);
    if (!response.ok) {
      throw toApiError(response.status, body);
    }

    const parsed = schema.safeParse(body);
    if (!parsed.success) {
      throw new ApiClientError({
        code: "CRITIC_VALIDATION_FAILED",
        detail: `Response from ${path} did not match the API contract.`,
        status: response.status,
        issues: toIssues(parsed.error.issues),
      });
    }
    return parsed.data;
  }

  async function requestBlob(path: string, payload: unknown): Promise<Blob> {
    const headers = new Headers({ Accept: "application/pdf", "Content-Type": "application/json" });
    let response: Response;
    try {
      response = await doFetch(`${baseUrl}${path}`, {
        method: "POST",
        headers,
        body: JSON.stringify(payload),
      });
    } catch {
      throw new ApiClientError({
        code: "NETWORK_TIMEOUT",
        detail: "Unable to reach the ApplyOS API.",
        status: 0,
        issues: [],
      });
    }
    if (!response.ok) {
      const body = await readJson(response);
      throw toApiError(response.status, body);
    }
    return response.blob();
  }

  return {
    baseUrl,

    getVault(): Promise<VaultResponse> {
      return request("/api/v1/vault", vaultResponseSchema, { method: "GET" });
    },

    updateVault(payload: VaultUpdateRequest): Promise<VaultResponse> {
      const parsed = vaultUpdateRequestSchema.parse(payload);
      return request("/api/v1/vault", vaultResponseSchema, {
        method: "PUT",
        body: JSON.stringify(parsed),
      });
    },

    listChunks(filters: ChunkListFilters = {}): Promise<ExperienceChunk[]> {
      return request(
        `/api/v1/vault/chunks${buildQuery({
          category: filters.category,
          track_tag: filters.track_tag,
        })}`,
        z.array(experienceChunkSchema),
        { method: "GET" },
      );
    },

    createChunk(payload: ChunkCreateRequest): Promise<ExperienceChunk> {
      const parsed = chunkCreateRequestSchema.parse(payload);
      return request("/api/v1/vault/chunks", experienceChunkSchema, {
        method: "POST",
        body: JSON.stringify(parsed),
      });
    },

    updateChunk(id: string, payload: ChunkUpdateRequest): Promise<ExperienceChunk> {
      const parsed = chunkUpdateRequestSchema.parse(payload);
      return request(`/api/v1/vault/chunks/${encodeURIComponent(id)}`, experienceChunkSchema, {
        method: "PATCH",
        body: JSON.stringify(parsed),
      });
    },

    deleteChunk(id: string): Promise<DeleteResponse> {
      return request(
        `/api/v1/vault/chunks/${encodeURIComponent(id)}`,
        deleteResponseSchema,
        { method: "DELETE" },
      );
    },

    previewResume(payload: ResumePreviewRequest): Promise<Blob> {
      const parsed = resumePreviewRequestSchema.parse(payload);
      return requestBlob("/api/v1/vault/resume/preview", parsed);
    },

    listQaMemory(trackScope?: TrackScope): Promise<QaMemory[]> {
      return request(
        `/api/v1/qa-memory${buildQuery({ track_scope: trackScope })}`,
        z.array(qaMemorySchema),
        { method: "GET" },
      );
    },

    updateQaMemory(id: string, payload: QaMemoryUpdateRequest): Promise<QaMemory> {
      const parsed = qaMemoryUpdateRequestSchema.parse(payload);
      return request(`/api/v1/qa-memory/${encodeURIComponent(id)}`, qaMemorySchema, {
        method: "PATCH",
        body: JSON.stringify(parsed),
      });
    },

    deleteQaMemory(id: string): Promise<DeleteResponse> {
      return request(`/api/v1/qa-memory/${encodeURIComponent(id)}`, deleteResponseSchema, {
        method: "DELETE",
      });
    },

    runDiscovery(payload: DiscoveryRunRequest): Promise<DiscoveryRunSummary> {
      return request("/api/v1/discovery/run", discoveryRunSummarySchema, {
        method: "POST",
        body: JSON.stringify(payload),
      });
    },

    createManualJob(payload: ManualJobCreateRequest): Promise<JobRecord> {
      const parsed = manualJobCreateRequestSchema.parse(payload);
      return request("/api/v1/jobs/manual", jobRecordSchema, {
        method: "POST",
        body: JSON.stringify(parsed),
      });
    },

    listJobs(filters: JobListFilters = {}): Promise<JobRecord[]> {
      return request(
        `/api/v1/jobs${buildQuery({
          company: filters.company,
          domain: filters.domain,
          resume_track: filters.resume_track,
          ats_provider: filters.ats_provider,
          status: filters.status,
          min_fit_score: filters.min_fit_score,
          sort_by: filters.sort_by,
          limit: filters.limit,
          offset: filters.offset,
        })}`,
        z.array(jobRecordSchema),
        { method: "GET" },
      );
    },

    getJob(id: string): Promise<JobDetailResponse> {
      return request(`/api/v1/jobs/${encodeURIComponent(id)}`, jobDetailResponseSchema, {
        method: "GET",
      });
    },

    patchJob(id: string, payload: JobPatchRequest): Promise<JobRecord> {
      const parsed = jobPatchRequestSchema.parse(payload);
      return request(`/api/v1/jobs/${encodeURIComponent(id)}`, jobRecordSchema, {
        method: "PATCH",
        body: JSON.stringify(parsed),
      });
    },

    getConversionAnalytics(): Promise<ConversionAnalyticsResponse> {
      return request("/api/v1/analytics/conversion", conversionAnalyticsResponseSchema, {
        method: "GET",
      });
    },

    getAgentStatus(): Promise<AgentStatusResponse> {
      return request("/api/v1/agent/status", agentStatusResponseSchema, { method: "GET" });
    },

    controlAgent(payload: AgentControlRequest): Promise<AgentControlResponse> {
      return request("/api/v1/agent/control", agentControlResponseSchema, {
        method: "POST",
        body: JSON.stringify(payload),
      });
    },

    runJob(id: string): Promise<JobExecutionOutcome> {
      return request(`/api/v1/agent/jobs/${encodeURIComponent(id)}/run`, jobExecutionOutcomeSchema, {
        method: "POST",
      });
    },

    resumeJob(id: string, payload: HitlResumeRequest): Promise<JobExecutionOutcome> {
      const parsed = hitlResumeRequestSchema.parse(payload);
      return request(
        `/api/v1/agent/jobs/${encodeURIComponent(id)}/resume`,
        jobExecutionOutcomeSchema,
        { method: "POST", body: JSON.stringify(parsed) },
      );
    },
  };
}

export type ApiClient = ReturnType<typeof createApiClient>;

export const api = createApiClient();

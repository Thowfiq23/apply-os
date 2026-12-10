import { describe, expect, it } from "vitest";

import {
  agentControlRequestSchema,
  agentStreamEventSchema,
  apiErrorResponseSchema,
  conversionAnalyticsResponseSchema,
  hitlResumeRequestSchema,
  jobRecordSchema,
  parseAgentStreamEvent,
  profileJsonSchema,
  vaultResponseSchema,
} from "@/lib/schemas";
import {
  agentFieldFilledPayloadFixture,
  agentHitlPayloadFixture,
  agentStepPayloadFixture,
  analyticsFixture,
  jobCompletedPayloadFixture,
  jobDiscoveredPayloadFixture,
  jobRecordFixture,
  quotaUpdatedPayloadFixture,
  vaultFixture,
} from "@/test/fixtures";

describe("jobRecordSchema", () => {
  it("parses the canonical fixture and keeps narrowed enums", () => {
    const parsed = jobRecordSchema.parse(jobRecordFixture);
    expect(parsed.status).toBe("applied");
    expect(parsed.domain_tag).toBe("swe_backend");
    expect(parsed.fit_score).toBe(87.5);
  });

  it("applies defaults for the required backend fields only", () => {
    const parsed = jobRecordSchema.parse({
      id: jobRecordFixture.id,
      external_hash: "hash-1",
      source: "lever",
      ats_provider: "lever",
      company: "Initech",
      title: "Platform Engineer",
      domain_tag: "data_engineering",
      apply_url: "https://jobs.lever.co/initech/1",
      jd_text: "Pipelines.",
    });
    expect(parsed.status).toBe("discovered");
    expect(parsed.fit_score).toBe(0);
    expect(parsed.is_starred).toBe(false);
    expect(parsed.estimated_tokens).toBe(1500);
  });

  it("rejects unknown statuses and extra fields", () => {
    const badStatus = jobRecordSchema.safeParse({ ...jobRecordFixture, status: "ghosted" });
    expect(badStatus.success).toBe(false);

    const extra = jobRecordSchema.safeParse({ ...jobRecordFixture, injected: true });
    expect(extra.success).toBe(false);
  });
});

describe("apiErrorResponseSchema", () => {
  it("accepts the error envelope and defaults issues", () => {
    const parsed = apiErrorResponseSchema.parse({
      error_code: "CRITIC_VALIDATION_FAILED",
      detail: "Blocked by the deterministic safety critic.",
    });
    expect(parsed.issues).toEqual([]);
  });

  it("rejects undocumented error codes", () => {
    const parsed = apiErrorResponseSchema.safeParse({
      error_code: "PAID_API_REQUIRED",
      detail: "nope",
      issues: [],
    });
    expect(parsed.success).toBe(false);
  });
});

describe("hitlResumeRequestSchema", () => {
  it("defaults edited_answers and accepts a valid OTP", () => {
    const parsed = hitlResumeRequestSchema.parse({ decision: "approve", otp_code: "123456" });
    expect(parsed.edited_answers).toEqual([]);
    expect(parsed.otp_code).toBe("123456");
  });

  it("rejects malformed OTP codes", () => {
    expect(hitlResumeRequestSchema.safeParse({ decision: "approve", otp_code: "12" }).success).toBe(
      false,
    );
    expect(
      hitlResumeRequestSchema.safeParse({ decision: "approve", otp_code: "12ab56" }).success,
    ).toBe(false);
  });

  it("rejects a blank constrained major option", () => {
    const parsed = hitlResumeRequestSchema.safeParse({
      decision: "approve",
      selected_major_option: "   ",
    });
    expect(parsed.success).toBe(false);
  });

  it("requires a known decision value", () => {
    expect(hitlResumeRequestSchema.safeParse({ decision: "retry" }).success).toBe(false);
  });
});

describe("agentControlRequestSchema", () => {
  it("requires run_mode when switching modes", () => {
    expect(agentControlRequestSchema.safeParse({ action: "set_mode" }).success).toBe(false);
    expect(
      agentControlRequestSchema.safeParse({ action: "set_mode", run_mode: "AUTO_SUBMIT" }).success,
    ).toBe(true);
  });

  it("accepts pause and start without a mode", () => {
    expect(agentControlRequestSchema.safeParse({ action: "pause" }).success).toBe(true);
    expect(agentControlRequestSchema.safeParse({ action: "start" }).success).toBe(true);
  });
});

describe("vault contracts", () => {
  it("parses the vault fixture with the legal degree title intact", () => {
    const parsed = vaultResponseSchema.parse(vaultFixture);
    expect(parsed.profile_json.degree_legal_title).toBe(
      "B.Tech in Artificial Intelligence and Data Science",
    );
    expect(parsed.profile_json.major_dropdown_priority.cse_swe).toEqual([
      "Computer Science and Engineering",
      "Information Technology",
    ]);
    expect(parsed.active_chunk_count).toBe(1);
  });

  it("rejects a profile missing the legal degree title", () => {
    const { degree_legal_title: _omitted, ...withoutTitle } = vaultFixture.profile_json;
    expect(profileJsonSchema.safeParse(withoutTitle).success).toBe(false);
  });
});

describe("conversionAnalyticsResponseSchema", () => {
  it("parses stage counts by track, domain, and ATS", () => {
    const parsed = conversionAnalyticsResponseSchema.parse(analyticsFixture);
    expect(parsed.total.applied).toBe(10);
    expect(parsed.by_resume_track.ai_ml_agentic?.offer).toBe(1);
  });
});

describe("parseAgentStreamEvent", () => {
  const cases = [
    ["job.discovered", jobDiscoveredPayloadFixture],
    ["agent.step", agentStepPayloadFixture],
    ["agent.field_filled", agentFieldFilledPayloadFixture],
    ["agent.hitl_required", agentHitlPayloadFixture],
    ["quota.updated", quotaUpdatedPayloadFixture],
    ["job.completed", jobCompletedPayloadFixture],
  ] as const;

  it.each(cases)("parses a %s frame", (eventName, payload) => {
    const parsed = parseAgentStreamEvent(eventName, JSON.stringify(payload));
    expect(parsed).not.toBeNull();
    expect(parsed?.event).toBe(eventName);
    expect(agentStreamEventSchema.safeParse(parsed).success).toBe(true);
  });

  it("rejects unknown event names, malformed JSON, and wrong payloads", () => {
    expect(parseAgentStreamEvent("agent.mystery", "{}")).toBeNull();
    expect(parseAgentStreamEvent("agent.step", "{not-json")).toBeNull();
    expect(parseAgentStreamEvent("agent.step", JSON.stringify({ node: "only" }))).toBeNull();
    expect(
      parseAgentStreamEvent(
        "job.completed",
        JSON.stringify({ ...jobCompletedPayloadFixture, outcome: "hired" }),
      ),
    ).toBeNull();
  });
});

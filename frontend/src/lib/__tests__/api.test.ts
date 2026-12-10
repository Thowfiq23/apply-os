import { describe, expect, it, vi } from "vitest";

import { ApiClientError, buildQuery, createApiClient } from "@/lib/api";
import { jobRecordFixture } from "@/test/fixtures";
import { jsonResponse, must } from "@/test/utils";

function makeClient(fetchImpl: typeof fetch) {
  return createApiClient({ baseUrl: "http://api.test", fetchImpl });
}

describe("buildQuery", () => {
  it("omits empty values and encodes the rest", () => {
    const query = buildQuery({
      company: "Globex Corp",
      status: undefined,
      domain: null,
      empty: "",
      limit: 0,
      remote: false,
    });
    expect(query).toBe("?company=Globex+Corp&limit=0&remote=false");
  });

  it("returns an empty string when nothing is set", () => {
    expect(buildQuery({ a: undefined, b: null })).toBe("");
  });
});

describe("createApiClient", () => {
  it("builds the filtered jobs URL and parses the array", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(jsonResponse([jobRecordFixture]));
    const client = makeClient(fetchMock);

    const jobs = await client.listJobs({
      company: "Globex",
      status: "applied",
      min_fit_score: 65,
      sort_by: "fit_score",
      limit: 25,
    });

    expect(jobs).toHaveLength(1);
    expect(jobs[0]?.company).toBe("Globex");
    const [url, init] = must(fetchMock.mock.calls[0]);
    expect(String(url)).toBe(
      "http://api.test/api/v1/jobs?company=Globex&status=applied&min_fit_score=65&sort_by=fit_score&limit=25",
    );
    expect(init?.method).toBe("GET");
  });

  it("maps a typed error envelope to ApiClientError", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      jsonResponse(
        {
          error_code: "CRITIC_VALIDATION_FAILED",
          detail: "Safety critic blocked this submission.",
          issues: [{ loc: ["body", "cgpa"], msg: "must be positive", type: "greater_than" }],
        },
        422,
      ),
    );
    const client = makeClient(fetchMock);

    try {
      await client.getVault();
    } catch (error) {
      expect(error).toBeInstanceOf(ApiClientError);
      if (error instanceof ApiClientError) {
        expect(error.code).toBe("CRITIC_VALIDATION_FAILED");
        expect(error.status).toBe(422);
        expect(error.issues).toHaveLength(1);
        expect(error.message).toContain("Safety critic");
      }
    }
  });

  it("falls back to a typed error when the error body is not JSON", async () => {
    const fetchMock = vi
      .fn<typeof fetch>()
      .mockResolvedValue(new Response("<html>gateway</html>", { status: 502 }));
    const client = makeClient(fetchMock);

    try {
      await client.getAgentStatus();
      throw new Error("expected rejection");
    } catch (error) {
      expect(error).toBeInstanceOf(ApiClientError);
      if (error instanceof ApiClientError) {
        expect(error.status).toBe(502);
        expect(error.code).toBe("CRITIC_VALIDATION_FAILED");
        expect(error.message).toBe("Request failed with status 502.");
      }
    }
  });

  it("rejects a successful response that violates the contract", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(jsonResponse({ vault: "nope" }));
    const client = makeClient(fetchMock);

    try {
      await client.getVault();
      throw new Error("expected rejection");
    } catch (error) {
      expect(error).toBeInstanceOf(ApiClientError);
      if (error instanceof ApiClientError) {
        expect(error.status).toBe(200);
        expect(error.code).toBe("CRITIC_VALIDATION_FAILED");
        expect(error.issues.length).toBeGreaterThan(0);
      }
    }
  });

  it("maps transport failures to NETWORK_TIMEOUT without leaking the cause", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockRejectedValue(new Error("ECONNREFUSED"));
    const client = makeClient(fetchMock);

    try {
      await client.listJobs();
      throw new Error("expected rejection");
    } catch (error) {
      expect(error).toBeInstanceOf(ApiClientError);
      if (error instanceof ApiClientError) {
        expect(error.code).toBe("NETWORK_TIMEOUT");
        expect(error.status).toBe(0);
        expect(error.message).not.toContain("ECONNREFUSED");
      }
    }
  });

  it("posts a strict manual job payload with JSON headers", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(jsonResponse(jobRecordFixture, 201));
    const client = makeClient(fetchMock);

    await client.createManualJob({
      apply_url: "https://boards.greenhouse.io/globex/jobs/123456",
      company: "Globex",
      title: "Backend Engineer",
    });

    const [url, init] = must(fetchMock.mock.calls[0]);
    expect(String(url)).toBe("http://api.test/api/v1/jobs/manual");
    expect(init?.method).toBe("POST");
    const headers = new Headers(init?.headers);
    expect(headers.get("Content-Type")).toBe("application/json");
    const body = JSON.parse(String(init?.body)) as unknown;
    expect(body).toEqual({
      apply_url: "https://boards.greenhouse.io/globex/jobs/123456",
      company: "Globex",
      title: "Backend Engineer",
      is_starred: false,
    });
  });

  it("posts HITL resolutions to the resume endpoint", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      jsonResponse({
        status: "applied",
        error_code: null,
        langgraph_thread_id: "thread-1",
        resume_track_used: "swe_backend",
        resume_variant_hash: "fnv1a64:abc",
        retryable: false,
      }),
    );
    const client = makeClient(fetchMock);

    const outcome = await client.resumeJob(jobRecordFixture.id, {
      decision: "approve",
      edited_answers: [],
    });

    expect(outcome.status).toBe("applied");
    const [url] = must(fetchMock.mock.calls[0]);
    expect(String(url)).toBe(
      `http://api.test/api/v1/agent/jobs/${jobRecordFixture.id}/resume`,
    );
  });

  it("returns the PDF blob from the resume preview endpoint", async () => {
    const pdf = new Blob(["%PDF-1.7"], { type: "application/pdf" });
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      new Response(pdf, { status: 200, headers: { "Content-Type": "application/pdf" } }),
    );
    const client = makeClient(fetchMock);

    const blob = await client.previewResume({ resume_track: "ai_ml_agentic" });

    expect(blob.type).toBe("application/pdf");
    expect(blob.size).toBeGreaterThan(0);
    const [url, init] = must(fetchMock.mock.calls[0]);
    expect(String(url)).toBe("http://api.test/api/v1/vault/resume/preview");
    expect(init?.method).toBe("POST");
  });
});

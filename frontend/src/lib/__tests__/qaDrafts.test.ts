import { beforeEach, describe, expect, it } from "vitest";

import { queueQaMemoryDraft, readQaMemoryDrafts } from "@/lib/qaDrafts";

describe("qaDrafts", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it("returns an empty list when no drafts exist", () => {
    expect(readQaMemoryDrafts()).toEqual([]);
  });

  it("queues drafts with a timestamp and a nullable track scope", () => {
    queueQaMemoryDraft({
      question: "Why this company?",
      answer: "Verified answer.",
      track_scope: "swe_backend",
    });
    const drafts = queueQaMemoryDraft({
      question: "Notice period?",
      answer: "Immediate.",
      track_scope: null,
    });

    expect(drafts).toHaveLength(2);
    expect(drafts[1]?.question).toBe("Notice period?");
    expect(drafts[1]?.track_scope).toBeNull();
    expect(drafts[1]?.saved_at.length).toBeGreaterThan(0);
    expect(readQaMemoryDrafts()).toHaveLength(2);
  });

  it("drops corrupt stored payloads instead of throwing", () => {
    window.localStorage.setItem("applyos.qa-memory-drafts", "{not-json");
    expect(readQaMemoryDrafts()).toEqual([]);

    window.localStorage.setItem("applyos.qa-memory-drafts", JSON.stringify([{ question: 1 }]));
    expect(readQaMemoryDrafts()).toEqual([]);
  });
});

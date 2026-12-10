import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { buildFunnel, ConversionFunnel } from "@/components/analytics/ConversionFunnel";
import { api } from "@/lib/api";
import { analyticsFixture } from "@/test/fixtures";

vi.mock("@/lib/api", () => ({
  api: {
    getConversionAnalytics: vi.fn(),
  },
}));

const mockedApi = vi.mocked(api);

beforeEach(() => {
  mockedApi.getConversionAnalytics.mockResolvedValue(analyticsFixture);
});

describe("buildFunnel", () => {
  it("computes per-stage and applied-baseline conversion rates", () => {
    const funnel = buildFunnel(analyticsFixture.total);
    expect(funnel.map((stage) => stage.count)).toEqual([10, 5, 2, 1]);
    expect(funnel[0]?.rateFromPrevious).toBe(1);
    expect(funnel[1]?.rateFromPrevious).toBe(0.5);
    expect(funnel[2]?.rateFromPrevious).toBe(0.4);
    expect(funnel[3]?.rateFromApplied).toBe(0.1);
  });

  it("returns finite zero rates for an empty pipeline", () => {
    const funnel = buildFunnel({ applied: 0, oa_received: 0, interview: 0, offer: 0 });
    for (const stage of funnel) {
      expect(stage.rateFromPrevious).toBe(0);
      expect(stage.rateFromApplied).toBe(0);
      expect(Number.isNaN(stage.rateFromApplied)).toBe(false);
    }
  });
});

describe("ConversionFunnel", () => {
  it("renders the four-stage funnel and per-track breakdowns", async () => {
    render(<ConversionFunnel />);

    expect(await screen.findByText("Offer rate 10.0%")).toBeInTheDocument();
    expect(screen.getByText("Applied → OA → Interview → Offer")).toBeInTheDocument();
    expect(screen.getAllByText("AI/ML & Agentic").length).toBeGreaterThan(0);
    expect(screen.getAllByText("SWE Backend").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Full-stack").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Data Engineering").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Greenhouse").length).toBeGreaterThan(0);
    expect(screen.getByText("50% from previous · 50% of applied")).toBeInTheDocument();
  });
});

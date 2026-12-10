import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { QuotaBars, RESERVE_THRESHOLD, quotaKey } from "@/components/agent/QuotaBars";
import type { QuotaSummaryItem } from "@/lib/schemas";
import { quotaFixture } from "@/test/fixtures";

describe("QuotaBars", () => {
  it("highlights reserve mode and renders the 80/20 marker copy", () => {
    render(<QuotaBars buckets={[quotaFixture]} />);

    expect(RESERVE_THRESHOLD).toBe(0.8);
    expect(quotaKey("groq", "large")).toBe("groq:large");
    expect(screen.getByText("Reserve mode")).toBeInTheDocument();
    expect(screen.getByText("85.0%")).toBeInTheDocument();
    expect(screen.getByText(/15,000 left/)).toBeInTheDocument();
    expect(screen.getByText(/80% normal ceiling · 20% emergency reserve/)).toBeInTheDocument();
  });

  it("activates reserve mode exactly at the threshold", () => {
    const atThreshold: QuotaSummaryItem = {
      ...quotaFixture,
      tokens_used_today: 80_000,
      used_ratio: 0.8,
      reserve_mode_active: false,
    };
    render(<QuotaBars buckets={[atThreshold]} />);
    expect(screen.getByText("Reserve mode")).toBeInTheDocument();
  });

  it("does not flag a healthy bucket", () => {
    const healthy: QuotaSummaryItem = {
      ...quotaFixture,
      provider: "gemini",
      model_tier: "small",
      tokens_used_today: 20_000,
      used_ratio: 0.2,
      reserve_mode_active: false,
    };
    render(<QuotaBars buckets={[healthy]} />);
    expect(screen.queryByText("Reserve mode")).not.toBeInTheDocument();
    expect(screen.getByText("20.0%")).toBeInTheDocument();
  });

  it("explains the empty ledger state", () => {
    render(<QuotaBars buckets={[]} />);
    expect(screen.getByText("No quota buckets reported")).toBeInTheDocument();
  });
});

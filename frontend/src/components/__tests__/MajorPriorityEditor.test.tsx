import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { MajorPriorityEditor, moveItem } from "@/components/vault/MajorPriorityEditor";
import { vaultFixture } from "@/test/fixtures";
import { must } from "@/test/utils";

describe("moveItem", () => {
  it("swaps neighbours without mutating the input", () => {
    const input = ["A", "B", "C"];
    expect(moveItem(input, 0, 1)).toEqual(["B", "A", "C"]);
    expect(moveItem(input, 2, -1)).toEqual(["A", "C", "B"]);
    expect(input).toEqual(["A", "B", "C"]);
  });

  it("is a no-op at the boundaries", () => {
    const input = ["A", "B"];
    expect(moveItem(input, 0, -1)).toBe(input);
    expect(moveItem(input, 1, 1)).toBe(input);
  });
});

describe("MajorPriorityEditor", () => {
  it("preserves both ordered fallback lists and reports reordering", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    const value = vaultFixture.profile_json.major_dropdown_priority;
    render(<MajorPriorityEditor value={value} onChange={onChange} />);

    expect(screen.getByText(/Ordered fallbacks are used/)).toBeInTheDocument();
    expect(screen.getByText(value.ai_data[0] ?? "")).toBeInTheDocument();
    expect(screen.getAllByText(value.cse_swe[0] ?? "").length).toBeGreaterThan(0);

    await user.click(
      screen.getByRole("button", {
        name: `Move ${must(value.ai_data[1])} up`,
      }),
    );

    expect(onChange).toHaveBeenCalledTimes(1);
    const next = onChange.mock.calls[0]?.[0] as typeof value;
    expect(next.ai_data).toEqual([must(value.ai_data[1]), must(value.ai_data[0]), value.ai_data[2]]);
    expect(next.cse_swe).toEqual(value.cse_swe);
  });

  it("disables reorder buttons when the editor is locked", () => {
    render(
      <MajorPriorityEditor
        value={vaultFixture.profile_json.major_dropdown_priority}
        onChange={vi.fn()}
        disabled
      />,
    );
    for (const button of screen.getAllByRole("button", { name: /move .* up/i })) {
      expect(button).toBeDisabled();
    }
  });
});

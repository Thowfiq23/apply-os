import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ModeSwitcher } from "@/components/agent/ModeSwitcher";

describe("ModeSwitcher", () => {
  it("renders the three canonical run modes with the active one checked", () => {
    render(<ModeSwitcher mode="CO_PILOT" disabled={false} onChange={vi.fn()} />);

    expect(screen.getByRole("radiogroup", { name: "Agent run mode" })).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /dry run/i })).toHaveAttribute(
      "aria-checked",
      "false",
    );
    expect(screen.getByRole("radio", { name: /co-pilot/i })).toHaveAttribute(
      "aria-checked",
      "true",
    );
    expect(screen.getByRole("radio", { name: /auto-submit/i })).toHaveAttribute(
      "aria-checked",
      "false",
    );
  });

  it("reports every mode change", async () => {
    const user = userEvent.setup();
    const onChange = vi.fn();
    render(<ModeSwitcher mode="DRY_RUN" disabled={false} onChange={onChange} />);

    await user.click(screen.getByRole("radio", { name: /co-pilot/i }));
    expect(onChange).toHaveBeenCalledWith("CO_PILOT");

    await user.click(screen.getByRole("radio", { name: /auto-submit/i }));
    expect(onChange).toHaveBeenLastCalledWith("AUTO_SUBMIT");
  });

  it("shows the armed warning only for AUTO_SUBMIT", () => {
    const { rerender } = render(
      <ModeSwitcher mode="DRY_RUN" disabled={false} onChange={vi.fn()} />,
    );
    expect(screen.queryByText(/Auto-submit is armed/)).not.toBeInTheDocument();

    rerender(<ModeSwitcher mode="AUTO_SUBMIT" disabled={false} onChange={vi.fn()} />);
    expect(screen.getByText(/Auto-submit is armed/)).toBeInTheDocument();
  });

  it("disables all radios while a control request is in flight", () => {
    render(<ModeSwitcher mode="DRY_RUN" disabled onChange={vi.fn()} />);
    for (const radio of screen.getAllByRole("radio")) {
      expect(radio).toBeDisabled();
    }
  });
});

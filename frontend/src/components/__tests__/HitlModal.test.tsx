import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { HitlModal } from "@/components/agent/HitlModal";
import type { HitlReason, JsonValue } from "@/lib/schemas";
import { JOB_ID } from "@/test/fixtures";

const REASONS: ReadonlyArray<[HitlReason, string]> = [
  ["CO_PILOT_SUBMIT_APPROVAL", "Co-pilot submit approval"],
  ["CAPTCHA_HITL_REQUIRED", "CAPTCHA challenge"],
  ["OTP_HITL_REQUIRED", "Email OTP challenge"],
  ["MAJOR_DROPDOWN_HITL_REQUIRED", "Major dropdown fallback"],
  ["LOW_CONFIDENCE_REVIEW", "Low-confidence answer review"],
  ["QUOTA_EXHAUSTED_MANUAL_FINISH", "Quota exhausted"],
];

function renderModal(
  reason: HitlReason,
  payload: Record<string, JsonValue> = {},
  onSubmit = vi.fn().mockResolvedValue(undefined),
) {
  render(
    <HitlModal
      jobId={JOB_ID}
      company="Globex"
      reason={reason}
      payload={payload}
      onClose={vi.fn()}
      onSubmit={onSubmit}
    />,
  );
  return onSubmit;
}

describe("HitlModal", () => {
  it.each(REASONS)("renders the canonical resolution UI for %s", (reason, title) => {
    renderModal(reason);
    expect(screen.getByRole("dialog")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: title })).toBeInTheDocument();
    expect(screen.getByText(reason, { exact: false })).toBeInTheDocument();
  });

  it("requires a 4 to 10 digit OTP before resuming", async () => {
    const user = userEvent.setup();
    const onSubmit = renderModal("OTP_HITL_REQUIRED");

    await user.click(screen.getByRole("button", { name: "Verify OTP" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Enter the 4 to 10 digit OTP.");
    expect(onSubmit).not.toHaveBeenCalled();

    await user.type(screen.getByLabelText("One-time code"), "12ab3456");
    expect(screen.getByLabelText("One-time code")).toHaveValue("123456");

    await user.click(screen.getByRole("button", { name: "Verify OTP" }));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect(onSubmit).toHaveBeenCalledWith({
      decision: "approve",
      otp_code: "123456",
      edited_answers: [],
    });
  });

  it("requires explicit CAPTCHA confirmation", async () => {
    const user = userEvent.setup();
    const onSubmit = renderModal("CAPTCHA_HITL_REQUIRED");

    await user.click(screen.getByRole("button", { name: "Confirm solved" }));
    expect(screen.getByRole("alert")).toHaveTextContent(
      "Confirm the CAPTCHA is solved before continuing.",
    );
    expect(onSubmit).not.toHaveBeenCalled();

    await user.click(screen.getByLabelText(/I solved the CAPTCHA/));
    await user.click(screen.getByRole("button", { name: "Confirm solved" }));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect(onSubmit).toHaveBeenCalledWith({
      decision: "approve",
      captcha_solved: true,
      edited_answers: [],
    });
  });

  it("uses the ordered major options supplied by the backend", async () => {
    const user = userEvent.setup();
    const onSubmit = renderModal("MAJOR_DROPDOWN_HITL_REQUIRED", {
      options: ["Computer Science and Engineering", "Information Technology"],
    });

    const select = screen.getByLabelText("Closest ATS major option");
    await user.selectOptions(select, "Information Technology");
    await user.click(screen.getByRole("button", { name: "Confirm major" }));

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect(onSubmit).toHaveBeenCalledWith({
      decision: "approve",
      selected_major_option: "Information Technology",
      edited_answers: [],
    });
  });

  it("submits an edited low-confidence answer with the memory flag", async () => {
    const user = userEvent.setup();
    const onSubmit = renderModal("LOW_CONFIDENCE_REVIEW", {
      question: "Describe a project.",
      draft_answer: "Old draft.",
    });

    await user.clear(screen.getByLabelText("Answer"));
    await user.type(screen.getByLabelText("Answer"), "New verified answer.");
    await user.click(screen.getByRole("button", { name: "Submit edit" }));

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect(onSubmit).toHaveBeenCalledWith({
      decision: "edit",
      edited_answers: [
        {
          field_id: "Describe a project.",
          field_label: "Describe a project.",
          answer: "New verified answer.",
          save_to_qa_memory: true,
        },
      ],
    });
  });

  it("edits every draft returned by a multi-field low-confidence interrupt", async () => {
    const user = userEvent.setup();
    const onSubmit = renderModal("LOW_CONFIDENCE_REVIEW", {
      drafts: [
        { field_id: "#why_join", field_label: "Why join?", draft_answer: "Draft A" },
        {
          field_id: "#project",
          field_label: "Describe a project.",
          draft_answer: "Draft B",
        },
      ],
    });

    const answers = screen.getAllByLabelText(/^Answer/);
    expect(answers).toHaveLength(2);
    await user.clear(answers[0]!);
    await user.type(answers[0]!, "Grounded A");
    await user.clear(answers[1]!);
    await user.type(answers[1]!, "Grounded B");
    await user.click(screen.getByRole("button", { name: "Submit edit" }));

    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect(onSubmit).toHaveBeenCalledWith({
      decision: "edit",
      edited_answers: [
        {
          field_id: "#why_join",
          field_label: "Why join?",
          answer: "Grounded A",
          save_to_qa_memory: true,
        },
        {
          field_id: "#project",
          field_label: "Describe a project.",
          answer: "Grounded B",
          save_to_qa_memory: true,
        },
      ],
    });
  });

  it("approves low-confidence drafts without forcing an edit", async () => {
    const user = userEvent.setup();
    const onSubmit = renderModal("LOW_CONFIDENCE_REVIEW", {
      drafts: [{ field_id: "#why_join", field_label: "Why join?", draft_answer: "Draft A" }],
    });

    await user.click(screen.getByRole("button", { name: "Approve draft" }));

    await waitFor(() =>
      expect(onSubmit).toHaveBeenCalledWith({ decision: "approve", edited_answers: [] }),
    );
  });

  it("approves a co-pilot submit and marks quota exhaustion for manual finish", async () => {
    const user = userEvent.setup();
    const approve = renderModal("CO_PILOT_SUBMIT_APPROVAL");
    await user.click(screen.getByRole("button", { name: "Approve submit" }));
    await waitFor(() => expect(approve).toHaveBeenCalledWith({ decision: "approve", edited_answers: [] }));

    const quota = vi.fn().mockResolvedValue(undefined);
    render(
      <HitlModal
        jobId={JOB_ID}
        company="Initech"
        reason="QUOTA_EXHAUSTED_MANUAL_FINISH"
        payload={{}}
        onClose={vi.fn()}
        onSubmit={quota}
      />,
    );
    await user.click(screen.getByRole("button", { name: "Mark for manual finish" }));
    await waitFor(() => expect(quota).toHaveBeenCalledWith({ decision: "edit", edited_answers: [] }));
  });

  it("shows no resolution buttons for automatically resuming quota pauses", () => {
    renderModal("QUOTA_EXHAUSTED_MANUAL_FINISH", { auto_resume: true });

    expect(screen.getByRole("button", { name: "Close without resuming" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Abort run" })).not.toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: "Mark for manual finish" }),
    ).not.toBeInTheDocument();
    expect(screen.getByText(/resume automatically/i)).toBeInTheDocument();
  });

  it("aborts every interrupt reason with the canonical decision", async () => {
    const user = userEvent.setup();
    const onSubmit = renderModal("CAPTCHA_HITL_REQUIRED");

    await user.click(screen.getByRole("button", { name: "Abort run" }));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect(onSubmit).toHaveBeenCalledWith({ decision: "abort", edited_answers: [] });
  });
});

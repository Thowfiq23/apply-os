import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { AuditDrawer } from "@/components/jobs/AuditDrawer";
import {
  applicationRunFixture,
  emptyJobDetailFixture,
  jobDetailFixture,
} from "@/test/fixtures";
import { must } from "@/test/utils";

describe("AuditDrawer", () => {
  it("renders metadata, the tailored track/hash, and signed artifacts", () => {
    render(
      <AuditDrawer
        detail={jobDetailFixture}
        open
        busy={false}
        notice={null}
        onClose={vi.fn()}
        onPatch={vi.fn()}
        onSaveToMemory={vi.fn()}
      />,
    );

    expect(
      screen.getByRole("heading", { name: "Globex · Backend Engineer" }),
    ).toBeInTheDocument();
    expect(screen.getByText("AI/ML & Agentic")).toBeInTheDocument();
    expect(screen.getByText(/fnv1a64:9d2c7e4b/)).toBeInTheDocument();
    expect(screen.getByText(/Safety critic:/)).toHaveTextContent("passed");

    const pdfLink = screen.getByRole("link", { name: /open signed pdf/i });
    expect(pdfLink).toHaveAttribute("href", "https://storage.example.test/signed/resume.pdf");

    const screenshotLink = screen.getByRole("link", { name: /open screenshot/i });
    expect(screenshotLink).toHaveAttribute(
      "href",
      "https://storage.example.test/signed/screenshot.webp",
    );
    expect(
      screen.getByAltText("Final application page screenshot"),
    ).toHaveAttribute("src", "https://storage.example.test/signed/screenshot.webp");
  });

  it("saves a Q&A transcript entry to memory", async () => {
    const user = userEvent.setup();
    const onSaveToMemory = vi.fn().mockResolvedValue(undefined);
    render(
      <AuditDrawer
        detail={jobDetailFixture}
        open
        busy={false}
        onClose={vi.fn()}
        onPatch={vi.fn()}
        onSaveToMemory={onSaveToMemory}
      />,
    );

    await user.click(screen.getByRole("button", { name: "Save to Q&A Memory" }));
    await waitFor(() => expect(onSaveToMemory).toHaveBeenCalledTimes(1));
    expect(onSaveToMemory).toHaveBeenCalledWith(
      must(applicationRunFixture.qa_transcript[0]),
    );
  });

  it("patches CRM status and toggles the star flag", async () => {
    const user = userEvent.setup();
    const onPatch = vi.fn().mockResolvedValue(undefined);
    render(
      <AuditDrawer
        detail={jobDetailFixture}
        open
        busy={false}
        onClose={vi.fn()}
        onPatch={onPatch}
        onSaveToMemory={vi.fn()}
      />,
    );

    await user.selectOptions(screen.getByLabelText("Pipeline status"), "interview");
    await user.click(screen.getByRole("button", { name: "Apply status" }));
    await waitFor(() => expect(onPatch).toHaveBeenCalledWith({ status: "interview" }));

    await user.click(screen.getByRole("button", { name: "Starred" }));
    await waitFor(() => expect(onPatch).toHaveBeenCalledWith({ is_starred: false }));
  });

  it("shows an honest empty audit trail before the first run", () => {
    render(
      <AuditDrawer
        detail={emptyJobDetailFixture}
        open
        busy={false}
        onClose={vi.fn()}
        onPatch={vi.fn()}
        onSaveToMemory={vi.fn()}
      />,
    );

    expect(screen.getByText("No application run recorded yet.")).toBeInTheDocument();
    expect(screen.getByText("No signed resume URL yet.")).toBeInTheDocument();
    expect(screen.getByText("No free-text answers were needed for this run.")).toBeInTheDocument();
  });

  it("renders nothing while closed and closes from the header", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    const { container, rerender } = render(
      <AuditDrawer
        detail={jobDetailFixture}
        open={false}
        onClose={onClose}
        onPatch={vi.fn()}
        onSaveToMemory={vi.fn()}
      />,
    );
    expect(container).toBeEmptyDOMElement();

    rerender(
      <AuditDrawer
        detail={jobDetailFixture}
        open
        onClose={onClose}
        onPatch={vi.fn()}
        onSaveToMemory={vi.fn()}
      />,
    );
    await user.click(screen.getByRole("button", { name: "Close" }));
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

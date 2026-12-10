import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { JobsView } from "@/components/jobs/JobsView";
import { api } from "@/lib/api";
import { jobRecordFixture, secondJobFixture } from "@/test/fixtures";

vi.mock("@/lib/api", () => ({
  api: {
    listJobs: vi.fn(),
    getJob: vi.fn(),
    patchJob: vi.fn(),
    listQaMemory: vi.fn(),
    updateQaMemory: vi.fn(),
    createManualJob: vi.fn(),
  },
  describeApiError: (error: unknown) =>
    error instanceof Error ? error.message : "Unexpected client error.",
  isApiClientError: () => false,
}));

const mockedApi = vi.mocked(api);

beforeEach(() => {
  mockedApi.listJobs.mockResolvedValue([jobRecordFixture, secondJobFixture]);
});

describe("JobsView", () => {
  it("loads the pipeline and applies the starred-only filter client-side", async () => {
    const user = userEvent.setup();
    render(<JobsView />);

    expect(await screen.findByText("Globex")).toBeInTheDocument();
    expect(screen.getByText("Initech")).toBeInTheDocument();

    await user.click(screen.getByLabelText("Starred only"));
    expect(screen.getByText("Globex")).toBeInTheDocument();
    expect(screen.queryByText("Initech")).not.toBeInTheDocument();

    await user.click(screen.getByLabelText("Starred only"));
    expect(screen.getByText("Initech")).toBeInTheDocument();
  });

  it("passes status, ATS, domain, track, and fit filters to the backend", async () => {
    const user = userEvent.setup();
    render(<JobsView />);
    await screen.findByText("Globex");

    await user.selectOptions(screen.getByLabelText("Status"), "needs_hitl");
    await waitFor(() =>
      expect(mockedApi.listJobs).toHaveBeenLastCalledWith(
        expect.objectContaining({ status: "needs_hitl" }),
      ),
    );

    await user.selectOptions(screen.getByLabelText("ATS provider"), "lever");
    await waitFor(() =>
      expect(mockedApi.listJobs).toHaveBeenLastCalledWith(
        expect.objectContaining({ ats_provider: "lever" }),
      ),
    );

    await user.selectOptions(screen.getByLabelText("Domain track"), "ai_ml_agentic");
    await waitFor(() =>
      expect(mockedApi.listJobs).toHaveBeenLastCalledWith(
        expect.objectContaining({ domain: "ai_ml_agentic" }),
      ),
    );

    await user.selectOptions(screen.getByLabelText("Resume track"), "data_engineering");
    await waitFor(() =>
      expect(mockedApi.listJobs).toHaveBeenLastCalledWith(
        expect.objectContaining({ resume_track: "data_engineering" }),
      ),
    );

    await user.type(screen.getByLabelText("Minimum fit score"), "70");
    await waitFor(() =>
      expect(mockedApi.listJobs).toHaveBeenLastCalledWith(
        expect.objectContaining({ min_fit_score: 70 }),
      ),
    );
  });

  it("queues a manual job through the typed API client", async () => {
    const user = userEvent.setup();
    mockedApi.createManualJob.mockResolvedValue(jobRecordFixture);
    render(<JobsView />);
    await screen.findByText("Globex");

    await user.click(screen.getByRole("button", { name: /add manual job/i }));
    const form = screen.getByRole("form", { name: "Manual job submission" });
    const manual = within(form);
    await user.type(
      manual.getByLabelText("Apply URL"),
      "https://boards.greenhouse.io/globex/jobs/123456",
    );
    await user.type(manual.getByLabelText("Company"), "Globex");
    await user.type(manual.getByLabelText("Role title"), "Backend Engineer");
    await user.selectOptions(manual.getByLabelText("Domain track"), "swe_backend");
    await user.click(manual.getByRole("button", { name: /queue manual job/i }));

    await waitFor(() => expect(mockedApi.createManualJob).toHaveBeenCalledTimes(1));
    expect(mockedApi.createManualJob).toHaveBeenCalledWith({
      apply_url: "https://boards.greenhouse.io/globex/jobs/123456",
      company: "Globex",
      title: "Backend Engineer",
      domain_tag: "swe_backend",
      is_starred: false,
    });
  });

  it("opens the audit drawer for a row and loads the detail record", async () => {
    const user = userEvent.setup();
    mockedApi.getJob.mockResolvedValue({
      job: jobRecordFixture,
      application_logs: [],
      resume_pdf_url: null,
      screenshot_url: null,
    });
    render(<JobsView />);
    await screen.findByText("Globex");

    await user.click(screen.getByRole("button", { name: /Globex/ }));
    await waitFor(() => expect(mockedApi.getJob).toHaveBeenCalledWith(jobRecordFixture.id));
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });
});

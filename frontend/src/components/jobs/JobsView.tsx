"use client";

import { Loader2, Plus, RefreshCw, Search, Star } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { AuditDrawer } from "@/components/jobs/AuditDrawer";
import { ManualJobForm } from "@/components/jobs/ManualJobForm";
import {
  EmptyState,
  ErrorBanner,
  Notice,
  Panel,
  StatusBadge,
  inputClass,
  primaryButtonClass,
  secondaryButtonClass,
} from "@/components/ui";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatDateTime, humanize } from "@/lib/format";
import { queueQaMemoryDraft } from "@/lib/qaDrafts";
import {
  atsProviderSchema,
  domainTagSchema,
  jobSortFieldSchema,
  jobStatusSchema,
  resumeTrackSchema,
  type AtsProvider,
  type DomainTag,
  type JobDetailResponse,
  type JobPatchRequest,
  type JobRecord,
  type JobSortField,
  type JobStatus,
  type ManualJobCreateRequest,
  type QaTranscriptEntry,
  type ResumeTrack,
} from "@/lib/schemas";

interface FilterState {
  company: string;
  status: JobStatus | "";
  atsProvider: AtsProvider | "";
  domain: DomainTag | "";
  resumeTrack: ResumeTrack | "";
  minFit: string;
  starredOnly: boolean;
  sortBy: JobSortField;
}

const INITIAL_FILTERS: FilterState = {
  company: "",
  status: "",
  atsProvider: "",
  domain: "",
  resumeTrack: "",
  minFit: "",
  starredOnly: false,
  sortBy: "priority_score",
};

export function JobsView() {
  const [filters, setFilters] = useState<FilterState>(() => ({ ...INITIAL_FILTERS }));
  const [jobs, setJobs] = useState<JobRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [showManualForm, setShowManualForm] = useState(false);

  const [selectedJobId, setSelectedJobId] = useState<string | null>(null);
  const [detail, setDetail] = useState<JobDetailResponse | null>(null);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerBusy, setDrawerBusy] = useState(false);
  const [drawerNotice, setDrawerNotice] = useState<string | null>(null);
  const [drawerError, setDrawerError] = useState<unknown>(null);

  const loadJobs = useCallback(async () => {
    setLoading(true);
    setError(null);
    const parsedMinFit = filters.minFit.trim() === "" ? undefined : Number(filters.minFit);
    try {
      const result = await api.listJobs({
        company: filters.company.trim() === "" ? undefined : filters.company.trim(),
        status: filters.status === "" ? undefined : filters.status,
        ats_provider: filters.atsProvider === "" ? undefined : filters.atsProvider,
        domain: filters.domain === "" ? undefined : filters.domain,
        resume_track: filters.resumeTrack === "" ? undefined : filters.resumeTrack,
        min_fit_score:
          parsedMinFit !== undefined && Number.isFinite(parsedMinFit) ? parsedMinFit : undefined,
        sort_by: filters.sortBy,
        limit: 100,
      });
      setJobs(result);
    } catch (loadError) {
      setError(loadError);
    } finally {
      setLoading(false);
    }
  }, [filters]);

  useEffect(() => {
    void loadJobs();
  }, [loadJobs]);

  const visibleJobs = filters.starredOnly ? jobs.filter((job) => job.is_starred) : jobs;
  const starredCount = jobs.filter((job) => job.is_starred).length;
  const strongFitCount = jobs.filter((job) => job.fit_score >= 80).length;

  const loadDetail = useCallback(async (jobId: string) => {
    setDrawerError(null);
    try {
      const result = await api.getJob(jobId);
      setDetail(result);
    } catch (detailError) {
      setDrawerError(detailError);
    }
  }, []);

  function openAudit(jobId: string): void {
    setSelectedJobId(jobId);
    setDetail(null);
    setDrawerNotice(null);
    setDrawerError(null);
    setDrawerOpen(true);
    void loadDetail(jobId);
  }

  async function handlePatch(patch: JobPatchRequest): Promise<void> {
    if (selectedJobId === null) {
      return;
    }
    setDrawerBusy(true);
    setDrawerError(null);
    try {
      await api.patchJob(selectedJobId, patch);
      await loadDetail(selectedJobId);
      await loadJobs();
    } catch (patchError) {
      setDrawerError(patchError);
      throw patchError;
    } finally {
      setDrawerBusy(false);
    }
  }

  async function handleSaveToMemory(entry: QaTranscriptEntry): Promise<void> {
    const memories = await api.listQaMemory();
    const existing = memories.find((memory) => memory.canonical_question === entry.field_label);
    if (existing !== undefined) {
      await api.updateQaMemory(existing.id, {
        answer_text: entry.answer,
        approved_by_user: true,
      });
      setDrawerNotice(`Updated Q&A memory for "${entry.field_label}".`);
      return;
    }
    queueQaMemoryDraft({
      question: entry.field_label,
      answer: entry.answer,
      track_scope: null,
    });
    setDrawerNotice(
      `Queued "${entry.field_label}" as a local Q&A draft. It persists on the next HITL approval.`,
    );
  }

  async function handleCreateManual(payload: ManualJobCreateRequest): Promise<void> {
    const created = await api.createManualJob(payload);
    setShowManualForm(false);
    setNotice(`Queued ${created.company} · ${created.title} (${humanize(created.ats_provider)}).`);
    await loadJobs();
  }

  async function toggleStar(job: JobRecord): Promise<void> {
    try {
      await api.patchJob(job.id, { is_starred: !job.is_starred });
      await loadJobs();
    } catch (starError) {
      setError(starError);
    }
  }

  function resetFilters(): void {
    setFilters({ ...INITIAL_FILTERS });
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-[11px] font-semibold uppercase tracking-[0.24em] text-cyan-300">
            Applied Jobs CRM
          </p>
          <h1 className="mt-1 text-2xl font-semibold text-slate-50">Application pipeline</h1>
          <p className="mt-1 max-w-2xl text-sm text-slate-400">
            Filter your queue, add manual postings, and open the audit drawer for tailored resume
            artifacts, Q&A transcripts, and signed screenshots.
          </p>
        </div>
        <button
          type="button"
          className={primaryButtonClass}
          onClick={() => setShowManualForm((current) => !current)}
        >
          <Plus className="h-4 w-4" aria-hidden="true" />
          {showManualForm ? "Hide manual form" : "Add manual job"}
        </button>
      </div>

      {error !== null ? <ErrorBanner error={error} onDismiss={() => setError(null)} /> : null}
      {notice !== null ? (
        <Notice tone="success">
          <div className="flex items-center justify-between gap-3">
            <span>{notice}</span>
            <button
              type="button"
              className="text-xs text-emerald-200/80 hover:text-emerald-100"
              onClick={() => setNotice(null)}
            >
              Dismiss
            </button>
          </div>
        </Notice>
      ) : null}

      {showManualForm ? (
        <Panel
          title="Manual job submission"
          description="Bypasses discovery fetchers, detects the ATS provider from the URL, and queues immediately."
        >
          <ManualJobForm onCreate={handleCreateManual} onCancel={() => setShowManualForm(false)} />
        </Panel>
      ) : null}

      <Panel bodyClassName="space-y-4 p-4">
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
          <label className="relative block">
            <span className="sr-only">Company</span>
            <Search
              className="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-500"
              aria-hidden="true"
            />
            <input
              className={cn(inputClass, "pl-9")}
              value={filters.company}
              onChange={(event) =>
                setFilters((current) => ({ ...current, company: event.target.value }))
              }
              placeholder="Filter by company"
            />
          </label>
          <select
            aria-label="Status"
            className={inputClass}
            value={filters.status}
            onChange={(event) =>
              setFilters((current) => ({
                ...current,
                status: event.target.value as JobStatus | "",
              }))
            }
          >
            <option value="">All statuses</option>
            {jobStatusSchema.options.map((status) => (
              <option key={status} value={status}>
                {humanize(status)}
              </option>
            ))}
          </select>
          <select
            aria-label="ATS provider"
            className={inputClass}
            value={filters.atsProvider}
            onChange={(event) =>
              setFilters((current) => ({
                ...current,
                atsProvider: event.target.value as AtsProvider | "",
              }))
            }
          >
            <option value="">All ATS providers</option>
            {atsProviderSchema.options.map((provider) => (
              <option key={provider} value={provider}>
                {humanize(provider)}
              </option>
            ))}
          </select>
          <select
            aria-label="Domain track"
            className={inputClass}
            value={filters.domain}
            onChange={(event) =>
              setFilters((current) => ({
                ...current,
                domain: event.target.value as DomainTag | "",
              }))
            }
          >
            <option value="">All domain tracks</option>
            {domainTagSchema.options.map((domain) => (
              <option key={domain} value={domain}>
                {humanize(domain)}
              </option>
            ))}
          </select>
          <select
            aria-label="Resume track"
            className={inputClass}
            value={filters.resumeTrack}
            onChange={(event) =>
              setFilters((current) => ({
                ...current,
                resumeTrack: event.target.value as ResumeTrack | "",
              }))
            }
          >
            <option value="">All resume tracks</option>
            {resumeTrackSchema.options.map((track) => (
              <option key={track} value={track}>
                {humanize(track)}
              </option>
            ))}
          </select>
          <input
            aria-label="Minimum fit score"
            type="number"
            min={0}
            max={100}
            className={inputClass}
            value={filters.minFit}
            onChange={(event) =>
              setFilters((current) => ({ ...current, minFit: event.target.value }))
            }
            placeholder="Min fit score"
          />
          <select
            aria-label="Sort by"
            className={inputClass}
            value={filters.sortBy}
            onChange={(event) =>
              setFilters((current) => ({
                ...current,
                sortBy: event.target.value as JobSortField,
              }))
            }
          >
            {jobSortFieldSchema.options.map((field) => (
              <option key={field} value={field}>
                Sort: {humanize(field)}
              </option>
            ))}
          </select>
          <div className="flex items-center gap-2">
            <label className="flex flex-1 items-center gap-2 rounded-lg border border-white/10 bg-[#070d19] px-3 py-2 text-sm text-slate-300">
              <input
                type="checkbox"
                className="h-4 w-4 accent-amber-400"
                checked={filters.starredOnly}
                onChange={(event) =>
                  setFilters((current) => ({ ...current, starredOnly: event.target.checked }))
                }
              />
              Starred only
            </label>
            <button
              type="button"
              className={secondaryButtonClass}
              onClick={() => void loadJobs()}
              aria-label="Refresh jobs"
            >
              <RefreshCw className={cn("h-4 w-4", loading && "animate-spin")} aria-hidden="true" />
            </button>
            <button type="button" className={secondaryButtonClass} onClick={resetFilters}>
              Reset
            </button>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-4 border-t border-white/5 pt-3 text-[11px] text-slate-500">
          <span>{jobs.length} loaded</span>
          <span className="text-amber-300">{starredCount} starred</span>
          <span className="text-emerald-300">{strongFitCount} fit ≥ 80</span>
          <span>{visibleJobs.length} visible</span>
          <span className="ml-auto">Showing up to 100 rows · newest filters apply immediately</span>
        </div>
      </Panel>

      {drawerError !== null && !drawerOpen ? (
        <ErrorBanner error={drawerError} onDismiss={() => setDrawerError(null)} />
      ) : null}

      <Panel bodyClassName="p-0">
        {loading ? (
          <div className="flex items-center justify-center gap-2 px-6 py-16 text-sm text-slate-400">
            <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
            Loading jobs…
          </div>
        ) : visibleJobs.length === 0 ? (
          <div className="p-5">
            <EmptyState
              title="No jobs match these filters"
              description="Clear a filter, trigger discovery from the Live Agent console, or add a manual posting."
            />
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[980px] border-collapse text-left text-sm">
              <thead>
                <tr className="border-b border-white/10 text-[10px] uppercase tracking-[0.16em] text-slate-500">
                  <th className="px-4 py-3 font-medium">Star</th>
                  <th className="px-4 py-3 font-medium">Company / role</th>
                  <th className="px-4 py-3 font-medium">Status</th>
                  <th className="px-4 py-3 font-medium">Track</th>
                  <th className="px-4 py-3 font-medium">ATS</th>
                  <th className="px-4 py-3 font-medium">Fit</th>
                  <th className="px-4 py-3 font-medium">Priority</th>
                  <th className="px-4 py-3 font-medium">Deadline</th>
                  <th className="px-4 py-3 font-medium">Source</th>
                </tr>
              </thead>
              <tbody>
                {visibleJobs.map((job) => (
                  <tr
                    key={job.id}
                    className="border-b border-white/5 transition hover:bg-white/[0.03]"
                  >
                    <td className="px-4 py-3">
                      <button
                        type="button"
                        aria-label={job.is_starred ? "Unstar job" : "Star job"}
                        aria-pressed={job.is_starred}
                        className={cn(
                          "rounded-md p-1.5 transition",
                          job.is_starred
                            ? "text-amber-300 hover:bg-amber-400/10"
                            : "text-slate-600 hover:bg-white/5 hover:text-slate-300",
                        )}
                        onClick={() => void toggleStar(job)}
                      >
                        <Star
                          className={cn("h-4 w-4", job.is_starred && "fill-current")}
                          aria-hidden="true"
                        />
                      </button>
                    </td>
                    <td className="px-4 py-3">
                      <button
                        type="button"
                        className="text-left"
                        onClick={() => openAudit(job.id)}
                      >
                        <span className="block font-medium text-slate-100">{job.company}</span>
                        <span className="block text-xs text-slate-400">{job.title}</span>
                      </button>
                    </td>
                    <td className="px-4 py-3">
                      <StatusBadge status={job.status} />
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-300">
                      {humanize(job.domain_tag)}
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-300">
                      {humanize(job.ats_provider)}
                    </td>
                    <td className="px-4 py-3">
                      <span
                        className={cn(
                          "text-sm font-semibold tabular-nums",
                          job.fit_score >= 80
                            ? "text-emerald-300"
                            : job.fit_score >= 60
                              ? "text-amber-300"
                              : "text-slate-400",
                        )}
                      >
                        {job.fit_score.toFixed(1)}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-xs tabular-nums text-slate-300">
                      {job.priority_score.toFixed(1)}
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-400">
                      {formatDateTime(job.apply_deadline)}
                    </td>
                    <td className="px-4 py-3 text-xs text-slate-400">{humanize(job.source)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Panel>

      {selectedJobId !== null ? (
        <p className="sr-only" aria-live="polite">
          Audit drawer selected for job {selectedJobId}.
        </p>
      ) : null}

      <AuditDrawer
        detail={detail}
        open={drawerOpen}
        busy={drawerBusy}
        notice={drawerNotice}
        onClose={() => {
          setDrawerOpen(false);
          setSelectedJobId(null);
          setDetail(null);
          setDrawerNotice(null);
          setDrawerError(null);
        }}
        onPatch={handlePatch}
        onSaveToMemory={handleSaveToMemory}
      />

      {drawerOpen && detail === null && drawerError !== null ? (
        <div className="fixed bottom-4 right-4 z-[60] w-full max-w-md">
          <ErrorBanner error={drawerError} onDismiss={() => setDrawerError(null)} />
        </div>
      ) : null}
    </div>
  );
}

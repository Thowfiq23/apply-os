"use client";

import { ExternalLink, FileText, Image as ImageIcon, Loader2, Star, X } from "lucide-react";
import { useEffect, useState } from "react";

import {
  ErrorBanner,
  Field,
  StatusBadge,
  dangerButtonClass,
  inputClass,
  primaryButtonClass,
  secondaryButtonClass,
} from "@/components/ui";
import { cn } from "@/lib/cn";
import { formatDateTime, humanize, shortHash, truncate } from "@/lib/format";
import type {
  JobDetailResponse,
  JobPatchRequest,
  JobStatus,
  QaTranscriptEntry,
} from "@/lib/schemas";

const CRM_STATUSES: readonly JobStatus[] = [
  "oa_received",
  "interview",
  "rejected_company",
  "offer",
];

export interface AuditDrawerProps {
  detail: JobDetailResponse | null;
  open: boolean;
  busy?: boolean | undefined;
  notice?: string | null | undefined;
  onClose: () => void;
  onPatch: (patch: JobPatchRequest) => Promise<void>;
  onSaveToMemory: (entry: QaTranscriptEntry) => Promise<void>;
}

export function AuditDrawer({
  detail,
  open,
  busy = false,
  notice = null,
  onClose,
  onPatch,
  onSaveToMemory,
}: AuditDrawerProps) {
  const [statusDraft, setStatusDraft] = useState<JobStatus>("discovered");
  const [error, setError] = useState<unknown>(null);
  const [savingEntry, setSavingEntry] = useState<number | null>(null);
  const [showPdf, setShowPdf] = useState(false);

  useEffect(() => {
    if (detail !== null) {
      setStatusDraft(detail.job.status);
      setShowPdf(false);
      setError(null);
    }
  }, [detail]);

  if (!open) {
    return null;
  }

  const job = detail?.job ?? null;
  const logs = detail?.application_logs ?? [];
  const latestLog = logs.length > 0 ? (logs[logs.length - 1] ?? null) : null;
  const transcript = latestLog?.qa_transcript ?? [];

  async function applyStatus(): Promise<void> {
    if (job === null || statusDraft === job.status) {
      return;
    }
    setError(null);
    try {
      await onPatch({ status: statusDraft });
    } catch (patchError) {
      setError(patchError);
    }
  }

  async function toggleStar(): Promise<void> {
    if (job === null) {
      return;
    }
    setError(null);
    try {
      await onPatch({ is_starred: !job.is_starred });
    } catch (patchError) {
      setError(patchError);
    }
  }

  async function saveEntry(entry: QaTranscriptEntry, index: number): Promise<void> {
    setSavingEntry(index);
    setError(null);
    try {
      await onSaveToMemory(entry);
    } catch (saveError) {
      setError(saveError);
    } finally {
      setSavingEntry(null);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex justify-end">
      <button
        type="button"
        aria-label="Close audit drawer"
        className="absolute inset-0 bg-black/65 backdrop-blur-sm"
        onClick={onClose}
      />
      <aside
        role="dialog"
        aria-modal="true"
        aria-label={job !== null ? `Audit ${job.company} ${job.title}` : "Job audit drawer"}
        className="relative flex h-full w-full max-w-2xl flex-col border-l border-white/10 bg-[#070c16] shadow-[-30px_0_80px_rgba(0,0,0,0.45)]"
      >
        <header className="flex items-start justify-between gap-4 border-b border-white/10 px-5 py-4">
          <div>
            <p className="text-[11px] font-semibold uppercase tracking-[0.2em] text-cyan-300">
              Audit drawer
            </p>
            {job !== null ? (
              <>
                <h2 className="mt-1 text-lg font-semibold text-slate-100">
                  {job.company} · {job.title}
                </h2>
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <StatusBadge status={job.status} />
                  <span className="rounded-full border border-white/10 bg-white/5 px-2 py-0.5 text-[11px] text-slate-300">
                    {humanize(job.domain_tag)}
                  </span>
                  <span className="rounded-full border border-white/10 bg-white/5 px-2 py-0.5 text-[11px] text-slate-300">
                    {humanize(job.ats_provider)}
                  </span>
                </div>
              </>
            ) : (
              <h2 className="mt-1 flex items-center gap-2 text-lg font-semibold text-slate-200">
                <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                Loading audit trail…
              </h2>
            )}
          </div>
          <div className="flex items-center gap-2">
            {job !== null ? (
              <button
                type="button"
                className={cn(
                  secondaryButtonClass,
                  job.is_starred && "border-amber-400/40 bg-amber-400/15 text-amber-200",
                )}
                onClick={() => void toggleStar()}
                disabled={busy}
                aria-pressed={job.is_starred}
              >
                <Star
                  className={cn("h-4 w-4", job.is_starred && "fill-current")}
                  aria-hidden="true"
                />
                {job.is_starred ? "Starred" : "Star"}
              </button>
            ) : null}
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-white/10 bg-white/5 p-2 text-slate-300 hover:bg-white/10"
              aria-label="Close"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
        </header>

        <div className="flex-1 space-y-6 overflow-y-auto px-5 py-5">
          {error !== null ? <ErrorBanner error={error} onDismiss={() => setError(null)} /> : null}
          {notice !== null ? (
            <div className="rounded-xl border border-emerald-400/25 bg-emerald-400/10 px-4 py-3 text-sm text-emerald-100">
              {notice}
            </div>
          ) : null}

          {job === null ? (
            <div className="space-y-3">
              <div className="h-20 animate-pulse rounded-xl bg-white/5" />
              <div className="h-32 animate-pulse rounded-xl bg-white/5" />
              <div className="h-24 animate-pulse rounded-xl bg-white/5" />
            </div>
          ) : (
            <>
              <section className="space-y-3">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  Job metadata
                </h3>
                <dl className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-3">
                  <Metadata label="Fit score" value={`${job.fit_score.toFixed(1)} / 100`} />
                  <Metadata label="Priority" value={job.priority_score.toFixed(1)} />
                  <Metadata label="Est. tokens" value={String(job.estimated_tokens)} />
                  <Metadata label="Source" value={humanize(job.source)} />
                  <Metadata label="Attempts" value={String(job.attempt_count)} />
                  <Metadata label="Deadline" value={formatDateTime(job.apply_deadline)} />
                  <Metadata label="Created" value={formatDateTime(job.created_at)} />
                  <Metadata label="Location" value={job.location ?? "Not specified"} />
                  <Metadata label="External hash" value={shortHash(job.external_hash)} />
                </dl>
                <div className="flex flex-wrap items-center gap-3 text-xs">
                  <a
                    href={job.apply_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex items-center gap-1.5 text-cyan-300 hover:text-cyan-200"
                  >
                    <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
                    Open apply page
                  </a>
                  {job.last_error_code !== null ? (
                    <span className="rounded-full border border-rose-400/25 bg-rose-400/10 px-2 py-0.5 text-rose-200">
                      {job.last_error_code}
                      {job.last_error_detail !== null ? ` · ${truncate(job.last_error_detail, 48)}` : ""}
                    </span>
                  ) : null}
                </div>
              </section>

              <section className="rounded-xl border border-white/10 bg-[#050912] p-4">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  CRM status override
                </h3>
                <div className="mt-3 flex flex-col gap-3 sm:flex-row sm:items-end">
                  <Field label="Pipeline status" htmlFor="audit-status" className="flex-1">
                    <select
                      id="audit-status"
                      className={inputClass}
                      value={statusDraft}
                      onChange={(event) => setStatusDraft(event.target.value as JobStatus)}
                    >
                      {CRM_STATUSES.includes(statusDraft) ? null : (
                        <option value={statusDraft}>{humanize(statusDraft)} (current)</option>
                      )}
                      {CRM_STATUSES.map((status) => (
                        <option key={status} value={status}>
                          {humanize(status)}
                        </option>
                      ))}
                    </select>
                  </Field>
                  <button
                    type="button"
                    className={primaryButtonClass}
                    onClick={() => void applyStatus()}
                    disabled={busy || statusDraft === job.status}
                  >
                    Apply status
                  </button>
                </div>
                <p className="mt-2 text-[11px] text-slate-500">
                  Pipeline states are operator-owned. Backend rejects direct `applied` overrides.
                </p>
              </section>

              <section className="space-y-3">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  Latest run · tailored resume
                </h3>
                {latestLog === null ? (
                  <p className="rounded-xl border border-dashed border-white/10 px-4 py-6 text-center text-xs text-slate-500">
                    No application run recorded yet.
                  </p>
                ) : (
                  <div className="rounded-xl border border-white/10 bg-[#050912] p-4">
                    <div className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
                      <Metadata label="Track" value={humanize(latestLog.resume_track)} />
                      <Metadata label="Hash" value={shortHash(latestLog.resume_variant_hash)} />
                      <Metadata label="Tokens" value={String(latestLog.total_tokens_used)} />
                      <Metadata label="Duration" value={`${latestLog.duration_ms} ms`} />
                    </div>
                    <div className="mt-3 flex flex-wrap items-center gap-2 text-[11px]">
                      <StatusBadge status={latestLog.outcome} />
                      <span className="text-slate-500">
                        Applied {formatDateTime(latestLog.applied_at)} · {latestLog.run_mode} ·{" "}
                        {humanize(latestLog.browser_tier_used)}
                      </span>
                    </div>
                    {latestLog.critic_report !== null ? (
                      <div className="mt-3 rounded-lg border border-white/5 bg-white/[0.02] px-3 py-2 text-[11px] text-slate-400">
                        Safety critic:{" "}
                        <span
                          className={
                            latestLog.critic_report.passed ? "text-emerald-300" : "text-rose-300"
                          }
                        >
                          {latestLog.critic_report.passed ? "passed" : "failed"}
                        </span>
                        {latestLog.critic_report.violations.length > 0
                          ? ` · ${latestLog.critic_report.violations
                              .map((violation) => violation.rule)
                              .join(", ")}`
                          : ""}
                      </div>
                    ) : null}
                  </div>
                )}

                <div className="flex flex-wrap gap-2">
                  {detail?.resume_pdf_url !== null && detail?.resume_pdf_url !== undefined ? (
                    <>
                      <a
                        href={detail.resume_pdf_url}
                        target="_blank"
                        rel="noreferrer"
                        className={secondaryButtonClass}
                      >
                        <FileText className="h-4 w-4" aria-hidden="true" />
                        Open signed PDF
                      </a>
                      <button
                        type="button"
                        className={secondaryButtonClass}
                        onClick={() => setShowPdf((current) => !current)}
                      >
                        {showPdf ? "Hide PDF preview" : "Preview PDF"}
                      </button>
                    </>
                  ) : (
                    <span className="text-[11px] text-slate-500">No signed resume URL yet.</span>
                  )}
                  {detail?.screenshot_url !== null && detail?.screenshot_url !== undefined ? (
                    <a
                      href={detail.screenshot_url}
                      target="_blank"
                      rel="noreferrer"
                      className={secondaryButtonClass}
                    >
                      <ImageIcon className="h-4 w-4" aria-hidden="true" />
                      Open screenshot
                    </a>
                  ) : null}
                </div>

                {showPdf && detail?.resume_pdf_url !== null && detail?.resume_pdf_url !== undefined ? (
                  <iframe
                    title="Tailored resume PDF preview"
                    src={detail.resume_pdf_url}
                    className="h-[420px] w-full rounded-xl border border-white/10 bg-white"
                  />
                ) : null}

                {detail?.screenshot_url !== null && detail?.screenshot_url !== undefined ? (
                  <img
                    src={detail.screenshot_url}
                    alt="Final application page screenshot"
                    className="max-h-80 w-full rounded-xl border border-white/10 object-cover object-top"
                  />
                ) : null}
              </section>

              <section className="space-y-3">
                <div className="flex items-center justify-between">
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                    Q&A transcript
                  </h3>
                  <span className="text-[11px] text-slate-500">
                    {transcript.length} answer{transcript.length === 1 ? "" : "s"}
                  </span>
                </div>
                {transcript.length === 0 ? (
                  <p className="rounded-xl border border-dashed border-white/10 px-4 py-6 text-center text-xs text-slate-500">
                    No free-text answers were needed for this run.
                  </p>
                ) : (
                  <ul className="space-y-3">
                    {transcript.map((entry, index) => (
                      <li
                        key={`${entry.field_label}-${index}`}
                        className="rounded-xl border border-white/10 bg-[#050912] p-4"
                      >
                        <div className="flex flex-wrap items-start justify-between gap-2">
                          <div>
                            <p className="text-sm font-medium text-slate-200">
                              {entry.field_label}
                            </p>
                            <p className="mt-0.5 text-[11px] text-slate-500">
                              Tier {entry.tier_used} · confidence{" "}
                              {(entry.confidence * 100).toFixed(0)}%
                              {entry.cache_hit ? " · cache hit" : ""}
                            </p>
                          </div>
                          <button
                            type="button"
                            className={secondaryButtonClass}
                            onClick={() => void saveEntry(entry, index)}
                            disabled={savingEntry === index}
                          >
                            {savingEntry === index ? "Saving…" : "Save to Q&A Memory"}
                          </button>
                        </div>
                        <p className="mt-3 whitespace-pre-wrap text-sm leading-relaxed text-slate-300">
                          {entry.answer}
                        </p>
                      </li>
                    ))}
                  </ul>
                )}
              </section>

              {detail !== null && detail.application_logs.length > 1 ? (
                <section className="space-y-2">
                  <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                    Run history
                  </h3>
                  <ul className="space-y-2">
                    {detail.application_logs
                      .slice(0, -1)
                      .reverse()
                      .map((log) => (
                        <li
                          key={log.id}
                          className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-white/5 bg-white/[0.02] px-3 py-2 text-xs text-slate-400"
                        >
                          <span>{humanize(log.resume_track)}</span>
                          <span>{shortHash(log.resume_variant_hash)}</span>
                          <span>{humanize(log.outcome)}</span>
                          <span>{formatDateTime(log.applied_at)}</span>
                        </li>
                      ))}
                  </ul>
                </section>
              ) : null}

              {detail === null ? (
                <button type="button" className={dangerButtonClass} onClick={onClose}>
                  Close
                </button>
              ) : null}
            </>
          )}
        </div>
      </aside>
    </div>
  );
}

function Metadata({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-[10px] font-medium uppercase tracking-wider text-slate-500">{label}</dt>
      <dd className="mt-0.5 truncate text-sm text-slate-200" title={value}>
        {value}
      </dd>
    </div>
  );
}

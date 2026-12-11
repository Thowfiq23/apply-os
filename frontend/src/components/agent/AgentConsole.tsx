"use client";

import {
  CheckCircle2,
  Loader2,
  Pause,
  Play,
  Radar,
  RefreshCw,
  ShieldAlert,
  Zap,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { EventFeed } from "@/components/agent/EventFeed";
import { HitlModal } from "@/components/agent/HitlModal";
import { ModeSwitcher } from "@/components/agent/ModeSwitcher";
import { QuotaBars, quotaKey } from "@/components/agent/QuotaBars";
import {
  ErrorBanner,
  MetricTile,
  Notice,
  Panel,
  ProgressBar,
  StatusBadge,
  inputClass,
  primaryButtonClass,
  secondaryButtonClass,
} from "@/components/ui";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatPercent, humanize } from "@/lib/format";
import {
  uuidSchema,
  type AgentHitlRequiredPayload,
  type AgentStatusResponse,
  type DiscoveryRunSummary,
  type HitlReason,
  type HitlResumeRequest,
  type JobExecutionOutcome,
  type JobRecord,
  type QuotaSummaryItem,
  type RunMode,
} from "@/lib/schemas";
import { useAgentStream } from "@/lib/useAgentStream";

function hitlReasonFromJob(job: JobRecord): HitlReason {
  switch (job.last_error_code) {
    case "OTP_HITL_REQUIRED":
      return "OTP_HITL_REQUIRED";
    case "CAPTCHA_HITL_REQUIRED":
      return "CAPTCHA_HITL_REQUIRED";
    case "MAJOR_DROPDOWN_HITL_REQUIRED":
      return "MAJOR_DROPDOWN_HITL_REQUIRED";
    case "LOW_CONFIDENCE_HITL_REQUIRED":
      return "LOW_CONFIDENCE_REVIEW";
    case "QUOTA_ALL_PROVIDERS_EXHAUSTED":
      return "QUOTA_EXHAUSTED_MANUAL_FINISH";
    default:
      return "CO_PILOT_SUBMIT_APPROVAL";
  }
}

export function AgentConsole() {
  const [status, setStatus] = useState<AgentStatusResponse | null>(null);
  const [statusLoading, setStatusLoading] = useState(true);
  const [loadError, setLoadError] = useState<unknown>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [controlBusy, setControlBusy] = useState(false);
  const [discoveryBusy, setDiscoveryBusy] = useState(false);
  const [discoverySummary, setDiscoverySummary] = useState<DiscoveryRunSummary | null>(null);
  const [runnableJobs, setRunnableJobs] = useState<JobRecord[]>([]);
  const [selectedJobId, setSelectedJobId] = useState("");
  const [runBusy, setRunBusy] = useState(false);
  const [runResult, setRunResult] = useState<JobExecutionOutcome | null>(null);
  const [hitl, setHitl] = useState<AgentHitlRequiredPayload | null>(null);
  const [hitlResult, setHitlResult] = useState<string | null>(null);
  const handledHitlRef = useRef<string | null>(null);

  const { events, status: streamStatus, lastError } = useAgentStream();

  const loadStatus = useCallback(async () => {
    try {
      const result = await api.getAgentStatus();
      setStatus(result);
      setLoadError(null);
    } catch (statusError) {
      setLoadError(statusError);
    } finally {
      setStatusLoading(false);
    }
  }, []);

  const loadRunnableJobs = useCallback(async () => {
    try {
      const result = await api.listJobs({
        status: "queued,needs_hitl,paused_quota,needs_manual_finish",
        limit: 50,
      });
      setRunnableJobs(result);
    } catch {
      // The status banner already surfaces control-plane connectivity failures.
    }
  }, []);

  useEffect(() => {
    void loadStatus();
    void loadRunnableJobs();
    const interval = setInterval(() => {
      void loadStatus();
    }, 5_000);
    return () => clearInterval(interval);
  }, [loadStatus, loadRunnableJobs]);

  const latestHitl = useMemo<AgentHitlRequiredPayload | null>(() => {
    for (let index = events.length - 1; index >= 0; index -= 1) {
      const event = events[index];
      if (event !== undefined && event.event === "agent.hitl_required") {
        return event.data;
      }
    }
    return null;
  }, [events]);

  useEffect(() => {
    if (latestHitl === null) {
      return;
    }
    const eventKey = `${latestHitl.run_id}:${latestHitl.job_id}:${latestHitl.reason}`;
    if (handledHitlRef.current === eventKey) {
      return;
    }
    handledHitlRef.current = eventKey;
    setHitl(latestHitl);
  }, [latestHitl]);

  const quotaBuckets = useMemo<QuotaSummaryItem[]>(() => {
    const bucketMap = new Map<string, QuotaSummaryItem>();
    for (const bucket of status?.quota_summary ?? []) {
      bucketMap.set(quotaKey(bucket.provider, bucket.model_tier), bucket);
    }
    for (const event of events) {
      if (event.event !== "quota.updated") {
        continue;
      }
      const key = quotaKey(event.data.provider, event.data.model_tier);
      const existing = bucketMap.get(key);
      const budget = existing?.daily_budget_tokens ?? 0;
      bucketMap.set(key, {
        provider: event.data.provider,
        model_tier: event.data.model_tier,
        daily_budget_tokens: budget,
        tokens_used_today: Math.round(budget * event.data.used_ratio),
        used_ratio: event.data.used_ratio,
        reserve_mode_active: event.data.reserve_mode_active,
        resets_at: event.data.resets_at,
      });
    }
    return [...bucketMap.values()];
  }, [events, status]);

  const schedulerRunning = status?.scheduler_running ?? false;
  const currentMode: RunMode = status?.run_mode ?? "DRY_RUN";
  const submitRatio =
    status === null || status.daily_submits_cap <= 0
      ? 0
      : status.daily_submits_used / status.daily_submits_cap;
  const hitlJobs = runnableJobs.filter((job) => job.status === "needs_hitl");

  async function changeMode(mode: RunMode): Promise<void> {
    if (mode === currentMode) {
      return;
    }
    setControlBusy(true);
    setNotice(null);
    try {
      const result = await api.controlAgent({ action: "set_mode", run_mode: mode });
      setStatus((current) =>
        current === null
          ? current
          : {
              ...current,
              run_mode: result.run_mode,
              scheduler_running: result.scheduler_running,
            },
      );
      setNotice(`Run mode switched to ${humanize(result.run_mode)}.`);
    } catch (controlError) {
      setLoadError(controlError);
    } finally {
      setControlBusy(false);
    }
  }

  async function toggleScheduler(): Promise<void> {
    setControlBusy(true);
    setNotice(null);
    try {
      const action = schedulerRunning ? "pause" : "start";
      const result = await api.controlAgent({ action });
      setStatus((current) =>
        current === null
          ? current
          : {
              ...current,
              run_mode: result.run_mode,
              scheduler_running: result.scheduler_running,
            },
      );
      setNotice(
        result.scheduler_running ? "Scheduler started." : "Scheduler paused safely between jobs.",
      );
    } catch (controlError) {
      setLoadError(controlError);
    } finally {
      setControlBusy(false);
    }
  }

  async function triggerDiscovery(): Promise<void> {
    setDiscoveryBusy(true);
    setNotice(null);
    try {
      const summary = await api.runDiscovery({});
      setDiscoverySummary(summary);
      setNotice(
        `Discovery finished: ${summary.fetched_count} fetched, ${summary.queued_count} queued, ${summary.hard_rejected_count} rejected.`,
      );
      await Promise.all([loadStatus(), loadRunnableJobs()]);
    } catch (discoveryError) {
      setLoadError(discoveryError);
    } finally {
      setDiscoveryBusy(false);
    }
  }

  async function runSelectedJob(): Promise<void> {
    const parsed = uuidSchema.safeParse(selectedJobId.trim());
    if (!parsed.success) {
      setNotice("Enter a valid job UUID (or quick-pick a queued job).");
      return;
    }
    setRunBusy(true);
    setNotice(null);
    setRunResult(null);
    try {
      const result = await api.runJob(parsed.data);
      setRunResult(result);
      setNotice(`Run finished with status ${humanize(result.status)}.`);
      await Promise.all([loadStatus(), loadRunnableJobs()]);
    } catch (runError) {
      setLoadError(runError);
    } finally {
      setRunBusy(false);
    }
  }

  function openHitlForJob(job: JobRecord): void {
    setHitl({
      run_id: "manual-operator",
      job_id: job.id,
      company: job.company,
      reason: hitlReasonFromJob(job),
      payload: {
        question: "Operator opened this interrupt from the live console.",
        last_error_code: job.last_error_code ?? "CO_PILOT_SUBMIT_APPROVAL",
        auto_resume: job.status === "paused_quota",
      },
    });
  }

  async function handleHitlSubmit(payload: HitlResumeRequest): Promise<void> {
    if (hitl === null) {
      return;
    }
    const outcome = await api.resumeJob(hitl.job_id, payload);
    setHitlResult(
      `${humanize(outcome.status)}${outcome.error_code !== null ? ` · ${outcome.error_code}` : ""}`,
    );
    setHitl(null);
    setNotice("HITL resolution submitted and the graph resumed.");
    await Promise.all([loadStatus(), loadRunnableJobs()]);
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-[11px] font-semibold uppercase tracking-[0.24em] text-cyan-300">
            Live Agent Console
          </p>
          <h1 className="mt-1 text-2xl font-semibold text-slate-50">
            Scheduler, quota, and HITL control
          </h1>
          <p className="mt-1 max-w-2xl text-sm text-slate-400">
            Switch run modes, trigger discovery, run a single job, and resolve every interrupt
            reason without leaving the control plane.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={cn(
              "inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[11px] font-semibold",
              schedulerRunning
                ? "border-emerald-400/30 bg-emerald-400/10 text-emerald-200"
                : "border-slate-400/25 bg-slate-400/10 text-slate-300",
            )}
          >
            <span
              className={cn(
                "h-1.5 w-1.5 rounded-full",
                schedulerRunning ? "animate-pulse bg-emerald-400" : "bg-slate-400",
              )}
            />
            {schedulerRunning ? "Scheduler running" : "Scheduler paused"}
          </span>
          <span className="rounded-full border border-cyan-400/25 bg-cyan-400/10 px-3 py-1 text-[11px] font-semibold text-cyan-200">
            {humanize(currentMode)}
          </span>
          <button
            type="button"
            className={secondaryButtonClass}
            onClick={() => {
              void loadStatus();
              void loadRunnableJobs();
            }}
            aria-label="Refresh agent status"
          >
            <RefreshCw className={cn("h-4 w-4", statusLoading && "animate-spin")} aria-hidden="true" />
          </button>
        </div>
      </div>

      {loadError !== null ? (
        <ErrorBanner error={loadError} onDismiss={() => setLoadError(null)} />
      ) : null}
      {notice !== null ? (
        <Notice tone="success">
          <div className="flex items-center justify-between gap-3">
            <span className="inline-flex items-center gap-2">
              <CheckCircle2 className="h-4 w-4 shrink-0" aria-hidden="true" />
              {notice}
            </span>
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

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)]">
        <div className="space-y-4">
          <Panel
            title="Run mode"
            description="Mode switching is immediate; in-flight jobs finish under the mode they started with."
            actions={
              controlBusy ? (
                <span className="inline-flex items-center gap-1.5 text-[11px] text-slate-400">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  Applying control…
                </span>
              ) : null
            }
          >
            <ModeSwitcher
              mode={currentMode}
              disabled={controlBusy}
              onChange={(mode) => void changeMode(mode)}
            />
          </Panel>

          <Panel
            title="Runtime controls"
            description="Start/pause the scheduler, trigger discovery, or execute one job immediately."
          >
            <div className="grid gap-3 sm:grid-cols-2">
              <button
                type="button"
                className={schedulerRunning ? secondaryButtonClass : primaryButtonClass}
                onClick={() => void toggleScheduler()}
                disabled={controlBusy}
              >
                {schedulerRunning ? (
                  <Pause className="h-4 w-4" aria-hidden="true" />
                ) : (
                  <Play className="h-4 w-4" aria-hidden="true" />
                )}
                {schedulerRunning ? "Pause scheduler" : "Start scheduler"}
              </button>
              <button
                type="button"
                className={secondaryButtonClass}
                onClick={() => void triggerDiscovery()}
                disabled={discoveryBusy}
              >
                {discoveryBusy ? (
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                ) : (
                  <Radar className="h-4 w-4" aria-hidden="true" />
                )}
                {discoveryBusy ? "Running discovery…" : "Trigger discovery"}
              </button>
            </div>

            {discoverySummary !== null ? (
              <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-5">
                <MetricTile label="Fetched" value={String(discoverySummary.fetched_count)} />
                <MetricTile label="Deduped" value={String(discoverySummary.deduped_count)} />
                <MetricTile
                  label="Rejected"
                  value={String(discoverySummary.hard_rejected_count)}
                  tone="warn"
                />
                <MetricTile label="Queued" value={String(discoverySummary.queued_count)} tone="good" />
                <MetricTile
                  label="Below fit"
                  value={String(discoverySummary.discovered_below_threshold_count)}
                />
              </div>
            ) : null}

            <div className="mt-4 space-y-2 border-t border-white/5 pt-4">
              <p className="text-xs font-medium text-slate-300">Run one job now</p>
              <div className="flex flex-col gap-2 sm:flex-row">
                <input
                  className={cn(inputClass, "font-mono text-xs")}
                  value={selectedJobId}
                  onChange={(event) => setSelectedJobId(event.target.value)}
                  placeholder="Job UUID"
                  aria-label="Job UUID to run"
                />
                <select
                  aria-label="Quick-pick a queued job"
                  className={cn(inputClass, "sm:max-w-56")}
                  value=""
                  onChange={(event) => {
                    if (event.target.value !== "") {
                      setSelectedJobId(event.target.value);
                    }
                  }}
                >
                  <option value="">Quick pick…</option>
                  {runnableJobs.map((job) => (
                    <option key={job.id} value={job.id}>
                      {job.company} · {job.title} · {humanize(job.status)}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className={primaryButtonClass}
                  onClick={() => void runSelectedJob()}
                  disabled={runBusy}
                >
                  {runBusy ? (
                    <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                  ) : (
                    <Zap className="h-4 w-4" aria-hidden="true" />
                  )}
                  Run now
                </button>
              </div>
              {runResult !== null ? (
                <p className="text-[11px] text-slate-400">
                  Result: <StatusBadge status={runResult.status} />{" "}
                  {runResult.error_code !== null ? (
                    <span className="text-rose-300">{runResult.error_code}</span>
                  ) : null}
                  {runResult.resume_track_used !== null ? (
                    <span className="text-slate-500">
                      {" "}
                      · {humanize(runResult.resume_track_used)}
                    </span>
                  ) : null}
                </p>
              ) : null}
            </div>

            <div className="mt-4 space-y-2 border-t border-white/5 pt-4">
              <div className="flex items-center gap-2">
                <ShieldAlert className="h-4 w-4 text-fuchsia-300" aria-hidden="true" />
                <p className="text-xs font-medium text-slate-300">Paused for HITL</p>
              </div>
              {hitlJobs.length === 0 ? (
                <p className="text-[11px] text-slate-500">
                  No paused jobs. SSE interrupts open the resolution modal automatically.
                </p>
              ) : (
                <ul className="space-y-1.5">
                  {hitlJobs.map((job) => (
                    <li
                      key={job.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-fuchsia-400/15 bg-fuchsia-400/[0.04] px-3 py-2"
                    >
                      <span className="text-xs text-slate-300">
                        {job.company} · {job.title}
                        <span className="ml-2 text-[10px] text-slate-500">
                          {hitlReasonFromJob(job)}
                        </span>
                      </span>
                      <button
                        type="button"
                        className={secondaryButtonClass}
                        onClick={() => openHitlForJob(job)}
                      >
                        Resolve
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </Panel>

          <Panel
            title="80/20 quota ledger"
            description="Normal operations stop at 80%; the final 20% is reserved for safety-critical repairs."
          >
            <QuotaBars buckets={quotaBuckets} />
          </Panel>
        </div>

        <div className="space-y-4">
          <Panel bodyClassName="p-0" className="overflow-hidden">
            <EventFeed events={events} status={streamStatus} lastError={lastError} />
          </Panel>

          <Panel title="Daily submit budget">
            {status === null ? (
              <div className="flex items-center gap-2 text-xs text-slate-500">
                <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                Loading runtime counters…
              </div>
            ) : (
              <div className="space-y-3">
                <div className="flex items-end justify-between">
                  <span className="text-2xl font-semibold tabular-nums text-slate-100">
                    {status.daily_submits_used}
                    <span className="text-sm text-slate-500"> / {status.daily_submits_cap}</span>
                  </span>
                  <span className="text-xs text-slate-400">{formatPercent(submitRatio, 0)}</span>
                </div>
                <ProgressBar
                  value={submitRatio * 100}
                  tone={submitRatio >= 0.9 ? "rose" : submitRatio >= 0.7 ? "amber" : "emerald"}
                />
                <div className="grid grid-cols-2 gap-2 text-[11px] text-slate-500">
                  <span>Active job: {status.active_job_id ?? "none"}</span>
                  <span className="text-right">Mode: {humanize(status.run_mode)}</span>
                </div>
                {hitlResult !== null ? (
                  <p className="rounded-lg border border-white/10 bg-white/[0.03] px-3 py-2 text-[11px] text-slate-300">
                    Last HITL outcome: {hitlResult}
                  </p>
                ) : null}
              </div>
            )}
          </Panel>
        </div>
      </div>

      {hitl !== null ? (
        <HitlModal
          key={`${hitl.run_id}:${hitl.job_id}:${hitl.reason}`}
          jobId={hitl.job_id}
          company={hitl.company}
          reason={hitl.reason}
          payload={hitl.payload}
          onClose={() => setHitl(null)}
          onSubmit={handleHitlSubmit}
        />
      ) : null}
    </div>
  );
}

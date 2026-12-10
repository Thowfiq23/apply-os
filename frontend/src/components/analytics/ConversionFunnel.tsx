"use client";

import { BarChart3, Loader2, RefreshCw, TrendingUp } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import {
  EmptyState,
  ErrorBanner,
  MetricTile,
  Panel,
  ProgressBar,
  secondaryButtonClass,
} from "@/components/ui";
import { api } from "@/lib/api";
import { cn } from "@/lib/cn";
import { formatPercent, humanize, stageRate } from "@/lib/format";
import {
  resumeTrackSchema,
  type ConversionAnalyticsResponse,
  type ConversionStageCounts,
} from "@/lib/schemas";

export interface FunnelStage {
  key: keyof ConversionStageCounts;
  label: string;
  count: number;
  rateFromPrevious: number;
  rateFromApplied: number;
}

const STAGE_LABELS: ReadonlyArray<{ key: keyof ConversionStageCounts; label: string }> = [
  { key: "applied", label: "Applied" },
  { key: "oa_received", label: "OA received" },
  { key: "interview", label: "Interview" },
  { key: "offer", label: "Offer" },
];

export function buildFunnel(counts: ConversionStageCounts): FunnelStage[] {
  const applied = counts.applied;
  let previous = applied;
  return STAGE_LABELS.map(({ key, label }) => {
    const count = counts[key];
    const stage: FunnelStage = {
      key,
      label,
      count,
      rateFromPrevious: stageRate(count, previous),
      rateFromApplied: stageRate(count, applied),
    };
    previous = count;
    return stage;
  });
}

export function ConversionFunnel() {
  const [analytics, setAnalytics] = useState<ConversionAnalyticsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await api.getConversionAnalytics();
      setAnalytics(result);
    } catch (loadError) {
      setError(loadError);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const total = analytics?.total ?? null;
  const funnel = total === null ? [] : buildFunnel(total);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-[11px] font-semibold uppercase tracking-[0.24em] text-cyan-300">
            Track Conversion Funnel
          </p>
          <h1 className="mt-1 text-2xl font-semibold text-slate-50">
            Applied → OA → Interview → Offer
          </h1>
          <p className="mt-1 max-w-2xl text-sm text-slate-400">
            Conversion is measured from the jobs catalog only: applied outcomes, synced status
            emails, and operator overrides. No resume artifact is ever fabricated to chase a rate.
          </p>
        </div>
        <button
          type="button"
          className={secondaryButtonClass}
          onClick={() => void load()}
          aria-label="Refresh analytics"
        >
          <RefreshCw className={cn("h-4 w-4", loading && "animate-spin")} aria-hidden="true" />
          Refresh
        </button>
      </div>

      {error !== null ? <ErrorBanner error={error} onDismiss={() => setError(null)} /> : null}

      {loading && analytics === null ? (
        <div className="flex items-center justify-center gap-2 rounded-2xl border border-white/10 bg-white/[0.02] px-6 py-20 text-sm text-slate-400">
          <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
          Loading conversion analytics…
        </div>
      ) : analytics === null || total === null ? (
        <Panel title="Conversion analytics">
          <EmptyState
            title="No conversion data available"
            description="Analytics appear after the first application run records an outcome."
          />
        </Panel>
      ) : (
        <>
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
            {funnel.map((stage) => (
              <div
                key={stage.key}
                className={cn(
                  "rounded-2xl border p-4",
                  stage.key === "offer"
                    ? "border-emerald-400/30 bg-emerald-400/[0.06]"
                    : "border-white/10 bg-white/[0.025]",
                )}
              >
                <div className="flex items-center justify-between gap-2">
                  <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                    {stage.label}
                  </p>
                  <TrendingUp
                    className={cn(
                      "h-4 w-4",
                      stage.key === "offer" ? "text-emerald-300" : "text-slate-600",
                    )}
                    aria-hidden="true"
                  />
                </div>
                <p className="mt-2 text-3xl font-semibold tabular-nums text-slate-50">
                  {stage.count}
                </p>
                <p className="mt-1 text-[11px] text-slate-500">
                  {stage.key === "applied"
                    ? "baseline stage"
                    : `${formatPercent(stage.rateFromPrevious, 0)} from previous · ${formatPercent(stage.rateFromApplied, 0)} of applied`}
                </p>
                <ProgressBar
                  value={stage.rateFromApplied * 100}
                  tone={stage.key === "offer" ? "emerald" : "cyan"}
                  className="mt-3"
                />
              </div>
            ))}
          </div>

          <Panel
            title="Funnel detail"
            description="Counts are non-additive across stages: a job may advance more than once after status sync."
          >
            <div className="space-y-4">
              {funnel.map((stage, index) => (
                <div key={stage.key} className="flex items-center gap-3">
                  <span className="w-24 shrink-0 text-xs font-medium text-slate-300">
                    {stage.label}
                  </span>
                  <div className="relative h-7 flex-1 overflow-hidden rounded-lg bg-white/5">
                    <div
                      className={cn(
                        "h-full rounded-lg",
                        index === 0
                          ? "bg-cyan-400/40"
                          : index === 1
                            ? "bg-sky-400/40"
                            : index === 2
                              ? "bg-violet-400/40"
                              : "bg-emerald-400/40",
                      )}
                      style={{
                        width: `${Math.max(
                          stage.count === 0 ? 0 : 3,
                          Math.min(100, stage.rateFromApplied * 100),
                        )}%`,
                      }}
                    />
                    <span className="absolute inset-y-0 left-2 flex items-center text-[11px] font-semibold text-slate-100">
                      {stage.count}
                    </span>
                  </div>
                  <span className="w-16 shrink-0 text-right text-[11px] tabular-nums text-slate-400">
                    {formatPercent(stage.rateFromApplied, 0)}
                  </span>
                </div>
              ))}
            </div>
          </Panel>

          <div className="grid gap-4 xl:grid-cols-3">
            <BreakdownCard
              title="By resume track"
              groups={analytics.by_resume_track}
              tracks={resumeTrackSchema.options}
            />
            <BreakdownCard title="By domain tag" groups={analytics.by_domain_tag} />
            <BreakdownCard title="By ATS provider" groups={analytics.by_ats_provider} />
          </div>

          <Panel
            title="Read the funnel honestly"
            description="Zero-cost, local-first telemetry: these counts come from recorded outcomes, not from optimistic guesses."
          >
            <div className="grid gap-3 sm:grid-cols-3">
              <MetricTile
                label="Applied baseline"
                value={String(total.applied)}
                hint="Runs with a recorded applied or dry-run outcome"
              />
              <MetricTile
                label="Interviews"
                value={String(total.interview)}
                tone="good"
                hint="Includes OA screens that converted"
              />
              <MetricTile
                label="Offers"
                value={String(total.offer)}
                tone={total.offer > 0 ? "good" : "warn"}
                hint={`Offer rate ${formatPercent(stageRate(total.offer, total.applied), 1)}`}
              />
            </div>
            <p className="mt-4 flex items-center gap-2 text-[11px] text-slate-500">
              <BarChart3 className="h-3.5 w-3.5" aria-hidden="true" />
              Track presets may only reorder verified material, so conversion deltas reflect
              positioning, not invented experience.
            </p>
          </Panel>
        </>
      )}
    </div>
  );
}

const ZERO_STAGE_COUNTS: ConversionStageCounts = {
  applied: 0,
  oa_received: 0,
  interview: 0,
  offer: 0,
};

function BreakdownCard({
  title,
  groups,
  tracks,
}: {
  title: string;
  groups: Record<string, ConversionStageCounts>;
  tracks?: readonly string[] | undefined;
}) {
  const rows: Array<[string, ConversionStageCounts]> = [];
  for (const track of tracks ?? []) {
    rows.push([track, groups[track] ?? ZERO_STAGE_COUNTS]);
  }
  for (const [key, counts] of Object.entries(groups)) {
    if (tracks === undefined || !tracks.includes(key)) {
      rows.push([key, counts]);
    }
  }
  rows.sort(([, a], [, b]) => b.applied - a.applied);
  return (
    <Panel title={title}>
      {rows.length === 0 ? (
        <p className="rounded-xl border border-dashed border-white/10 px-4 py-8 text-center text-xs text-slate-500">
          No recorded conversions yet.
        </p>
      ) : (
        <table className="w-full border-collapse text-left text-xs">
          <thead>
            <tr className="text-[10px] uppercase tracking-wider text-slate-500">
              <th className="pb-2 font-medium">Group</th>
              <th className="pb-2 text-right font-medium">Applied</th>
              <th className="pb-2 text-right font-medium">OA</th>
              <th className="pb-2 text-right font-medium">Int.</th>
              <th className="pb-2 text-right font-medium">Offer</th>
              <th className="pb-2 text-right font-medium">Offer %</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(([key, counts]) => (
              <tr key={key} className="border-t border-white/5 text-slate-300">
                <td className="py-2 pr-2 font-medium text-slate-200">{humanize(key)}</td>
                <td className="py-2 text-right tabular-nums">{counts.applied}</td>
                <td className="py-2 text-right tabular-nums">{counts.oa_received}</td>
                <td className="py-2 text-right tabular-nums">{counts.interview}</td>
                <td className="py-2 text-right tabular-nums">{counts.offer}</td>
                <td
                  className={cn(
                    "py-2 text-right tabular-nums",
                    counts.offer > 0 ? "text-emerald-300" : "text-slate-500",
                  )}
                >
                  {formatPercent(stageRate(counts.offer, counts.applied), 0)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Panel>
  );
}

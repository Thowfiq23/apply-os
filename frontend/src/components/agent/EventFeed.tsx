"use client";

import { cn } from "@/lib/cn";
import { formatDateTime, formatPercent, humanize, truncate } from "@/lib/format";
import type { AgentStreamEvent } from "@/lib/schemas";
import type { AgentStreamStatus } from "@/lib/useAgentStream";

const STATUS_COPY: Record<AgentStreamStatus, { label: string; tone: string }> = {
  idle: { label: "Idle", tone: "border-slate-400/25 bg-slate-400/10 text-slate-300" },
  connecting: { label: "Connecting", tone: "border-sky-400/25 bg-sky-400/10 text-sky-200" },
  open: { label: "Live", tone: "border-emerald-400/25 bg-emerald-400/10 text-emerald-200" },
  reconnecting: {
    label: "Reconnecting",
    tone: "border-amber-400/25 bg-amber-400/10 text-amber-200",
  },
  closed: { label: "Closed", tone: "border-slate-500/30 bg-slate-500/10 text-slate-400" },
};

function describeEvent(event: AgentStreamEvent): string {
  switch (event.event) {
    case "job.discovered":
      return `${event.data.company} · ${event.data.title} · fit ${event.data.fit_score.toFixed(1)} · ${humanize(event.data.ats_provider)}`;
    case "agent.step":
      return `${event.data.node} · ${event.data.message}`;
    case "agent.field_filled":
      return `${event.data.field_label} · tier ${event.data.tier_used} · confidence ${(event.data.confidence * 100).toFixed(0)}%${event.data.cache_hit ? " · cache" : ""}`;
    case "agent.hitl_required":
      return `${event.data.company} · ${humanize(event.data.reason)}`;
    case "quota.updated":
      return `${humanize(event.data.provider)} ${humanize(event.data.model_tier)} · ${formatPercent(event.data.used_ratio, 1)}${event.data.reserve_mode_active ? " · reserve" : ""}`;
    case "job.completed":
      return `${humanize(event.data.status)} · ${humanize(event.data.outcome)} · ${event.data.total_tokens_used.toLocaleString()} tokens · ${event.data.duration_ms} ms`;
  }
}

export function EventFeed({
  events,
  status,
  lastError,
}: {
  events: AgentStreamEvent[];
  status: AgentStreamStatus;
  lastError: string | null;
}) {
  const badge = STATUS_COPY[status];
  const ordered = [...events].reverse();

  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between border-b border-white/10 px-4 py-3">
        <div>
          <h2 className="text-sm font-semibold text-slate-100">Live event feed</h2>
          <p className="text-[11px] text-slate-500">
            `GET /api/v1/stream/events` · 15s heartbeat
          </p>
        </div>
        <span
          className={cn(
            "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[10px] font-semibold",
            badge.tone,
          )}
        >
          <span
            className={cn(
              "h-1.5 w-1.5 rounded-full",
              status === "open"
                ? "bg-emerald-400"
                : status === "reconnecting"
                  ? "animate-pulse bg-amber-400"
                  : "bg-slate-400",
            )}
          />
          {badge.label}
        </span>
      </div>

      {lastError !== null ? (
        <p className="border-b border-amber-400/10 bg-amber-400/[0.05] px-4 py-2 text-[11px] text-amber-200/80">
          {lastError}
        </p>
      ) : null}

      <div className="max-h-[460px] flex-1 overflow-y-auto p-3">
        {ordered.length === 0 ? (
          <div className="grid h-40 place-items-center rounded-xl border border-dashed border-white/10 text-center">
            <p className="px-4 text-xs text-slate-500">
              Waiting for typed events. Start the agent or trigger discovery to populate the feed.
            </p>
          </div>
        ) : (
          <ol className="space-y-2">
            {ordered.map((event, index) => (
              <li
                key={`${event.event}-${events.length - index}`}
                className="rounded-lg border border-white/5 bg-[#050912] px-3 py-2"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="rounded border border-cyan-400/20 bg-cyan-400/5 px-1.5 py-0.5 font-mono text-[10px] text-cyan-200">
                    {event.event}
                  </span>
                  <span className="text-[10px] text-slate-600">
                    {event.event === "agent.step" ? formatDateTime(event.data.timestamp) : ""}
                  </span>
                </div>
                <p className="mt-1 break-words text-xs text-slate-300" title={describeEvent(event)}>
                  {truncate(describeEvent(event), 160)}
                </p>
              </li>
            ))}
          </ol>
        )}
      </div>
    </div>
  );
}

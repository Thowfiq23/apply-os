import type { ReactNode } from "react";

import { describeApiError, isApiClientError } from "@/lib/api";
import { cn } from "@/lib/cn";
import { humanize } from "@/lib/format";

export const inputClass =
  "w-full rounded-lg border border-white/10 bg-[#070d19] px-3 py-2 text-sm text-slate-100 outline-none transition placeholder:text-slate-600 focus:border-cyan-400/60 focus:ring-2 focus:ring-cyan-400/15 disabled:cursor-not-allowed disabled:opacity-60";

export const primaryButtonClass =
  "inline-flex items-center justify-center gap-2 rounded-lg border border-cyan-400/30 bg-cyan-400/15 px-3 py-2 text-sm font-medium text-cyan-100 transition hover:bg-cyan-400/25 focus:outline-none focus:ring-2 focus:ring-cyan-400/30 disabled:cursor-not-allowed disabled:opacity-50";

export const secondaryButtonClass =
  "inline-flex items-center justify-center gap-2 rounded-lg border border-white/10 bg-white/5 px-3 py-2 text-sm font-medium text-slate-200 transition hover:bg-white/10 focus:outline-none focus:ring-2 focus:ring-white/20 disabled:cursor-not-allowed disabled:opacity-50";

export const dangerButtonClass =
  "inline-flex items-center justify-center gap-2 rounded-lg border border-rose-400/30 bg-rose-400/10 px-3 py-2 text-sm font-medium text-rose-200 transition hover:bg-rose-400/20 focus:outline-none focus:ring-2 focus:ring-rose-400/25 disabled:cursor-not-allowed disabled:opacity-50";

export const successButtonClass =
  "inline-flex items-center justify-center gap-2 rounded-lg border border-emerald-400/30 bg-emerald-400/15 px-3 py-2 text-sm font-medium text-emerald-100 transition hover:bg-emerald-400/25 focus:outline-none focus:ring-2 focus:ring-emerald-400/30 disabled:cursor-not-allowed disabled:opacity-50";

const STATUS_TONES: Record<string, string> = {
  discovered: "border-slate-400/25 bg-slate-400/10 text-slate-300",
  queued: "border-amber-400/25 bg-amber-400/10 text-amber-200",
  running: "border-sky-400/30 bg-sky-400/10 text-sky-200",
  paused_quota: "border-orange-400/30 bg-orange-400/10 text-orange-200",
  needs_hitl: "border-fuchsia-400/30 bg-fuchsia-400/10 text-fuchsia-200",
  needs_manual_finish: "border-orange-400/30 bg-orange-400/10 text-orange-200",
  dry_run_passed: "border-emerald-400/30 bg-emerald-400/10 text-emerald-200",
  applied: "border-emerald-400/30 bg-emerald-400/10 text-emerald-200",
  oa_received: "border-teal-400/30 bg-teal-400/10 text-teal-200",
  interview: "border-cyan-400/30 bg-cyan-400/10 text-cyan-200",
  offer: "border-green-400/35 bg-green-400/15 text-green-200",
  rejected_filter: "border-rose-400/25 bg-rose-400/10 text-rose-300",
  rejected_company: "border-rose-400/25 bg-rose-400/10 text-rose-300",
  failed: "border-rose-400/30 bg-rose-400/10 text-rose-300",
  expired: "border-slate-500/30 bg-slate-500/10 text-slate-400",
};

export function StatusBadge({
  status,
  className,
}: {
  status: string;
  className?: string | undefined;
}) {
  const tone = STATUS_TONES[status] ?? "border-white/15 bg-white/5 text-slate-300";
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-[11px] font-semibold tracking-wide",
        tone,
        className,
      )}
    >
      {humanize(status)}
    </span>
  );
}

export function Panel({
  title,
  description,
  actions,
  children,
  className,
  bodyClassName,
}: {
  title?: string | undefined;
  description?: string | undefined;
  actions?: ReactNode | undefined;
  children: ReactNode;
  className?: string | undefined;
  bodyClassName?: string | undefined;
}) {
  return (
    <section
      className={cn(
        "rounded-2xl border border-white/10 bg-white/[0.025] shadow-[0_18px_60px_rgba(0,0,0,0.25)]",
        className,
      )}
    >
      {title !== undefined || actions !== undefined ? (
        <div className="flex flex-wrap items-start justify-between gap-3 border-b border-white/10 px-5 py-4">
          <div>
            {title !== undefined ? (
              <h2 className="text-sm font-semibold tracking-wide text-slate-100">{title}</h2>
            ) : null}
            {description !== undefined ? (
              <p className="mt-1 max-w-2xl text-xs leading-relaxed text-slate-400">{description}</p>
            ) : null}
          </div>
          {actions !== undefined ? <div className="flex items-center gap-2">{actions}</div> : null}
        </div>
      ) : null}
      <div className={cn("p-5", bodyClassName)}>{children}</div>
    </section>
  );
}

export function ErrorBanner({
  error,
  onDismiss,
}: {
  error: unknown;
  onDismiss?: (() => void) | undefined;
}) {
  if (error === null || error === undefined) {
    return null;
  }
  const apiError = isApiClientError(error) ? error : null;
  return (
    <div
      role="alert"
      className="rounded-xl border border-rose-400/30 bg-rose-400/10 px-4 py-3 text-sm text-rose-100"
    >
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="font-medium">{describeApiError(error)}</p>
          {apiError !== null && apiError.issues.length > 0 ? (
            <ul className="mt-2 list-disc space-y-1 pl-5 text-xs text-rose-200/80">
              {apiError.issues.slice(0, 6).map((issue, index) => (
                <li key={`${issue.loc.join(".")}-${index}`}>
                  {issue.loc.length > 0 ? `${issue.loc.join(".")}: ` : ""}
                  {issue.msg}
                </li>
              ))}
            </ul>
          ) : null}
        </div>
        {onDismiss !== undefined ? (
          <button
            type="button"
            onClick={onDismiss}
            className="rounded-md px-2 py-0.5 text-xs text-rose-200/80 hover:bg-rose-400/10"
          >
            Dismiss
          </button>
        ) : null}
      </div>
    </div>
  );
}

export function Notice({
  tone = "info",
  children,
}: {
  tone?: "info" | "success" | "warning" | undefined;
  children: ReactNode;
}) {
  const toneClass =
    tone === "success"
      ? "border-emerald-400/25 bg-emerald-400/10 text-emerald-100"
      : tone === "warning"
        ? "border-amber-400/25 bg-amber-400/10 text-amber-100"
        : "border-sky-400/25 bg-sky-400/10 text-sky-100";
  return (
    <div className={cn("rounded-xl border px-4 py-3 text-sm", toneClass)}>{children}</div>
  );
}

export function EmptyState({
  title,
  description,
}: {
  title: string;
  description?: string | undefined;
}) {
  return (
    <div className="rounded-xl border border-dashed border-white/10 bg-white/[0.015] px-6 py-10 text-center">
      <p className="text-sm font-medium text-slate-300">{title}</p>
      {description !== undefined ? (
        <p className="mx-auto mt-1 max-w-md text-xs leading-relaxed text-slate-500">
          {description}
        </p>
      ) : null}
    </div>
  );
}

export function Field({
  label,
  hint,
  htmlFor,
  children,
  className,
}: {
  label: string;
  hint?: string | undefined;
  htmlFor?: string | undefined;
  children: ReactNode;
  className?: string | undefined;
}) {
  return (
    <div className={cn("space-y-1.5", className)}>
      <label htmlFor={htmlFor} className="block text-xs font-medium text-slate-300">
        {label}
      </label>
      {children}
      {hint !== undefined ? <p className="text-[11px] leading-relaxed text-slate-500">{hint}</p> : null}
    </div>
  );
}

export function ProgressBar({
  value,
  tone = "cyan",
  markerPercent,
  className,
}: {
  value: number;
  tone?: "cyan" | "emerald" | "amber" | "rose" | "violet" | undefined;
  markerPercent?: number | undefined;
  className?: string | undefined;
}) {
  const clamped = Math.min(100, Math.max(0, value));
  const toneClass =
    tone === "emerald"
      ? "bg-emerald-400"
      : tone === "amber"
        ? "bg-amber-400"
        : tone === "rose"
          ? "bg-rose-400"
          : tone === "violet"
            ? "bg-violet-400"
            : "bg-cyan-400";
  return (
    <div className={cn("relative h-2 w-full overflow-hidden rounded-full bg-white/10", className)}>
      <div
        className={cn("h-full rounded-full transition-[width] duration-500", toneClass)}
        style={{ width: `${clamped}%` }}
      />
      {markerPercent !== undefined ? (
        <span
          aria-hidden="true"
          className="absolute top-0 h-full w-px bg-white/70"
          style={{ left: `${Math.min(100, Math.max(0, markerPercent))}%` }}
        />
      ) : null}
    </div>
  );
}

export function MetricTile({
  label,
  value,
  hint,
  tone = "default",
}: {
  label: string;
  value: string;
  hint?: string | undefined;
  tone?: "default" | "good" | "warn" | "bad" | undefined;
}) {
  const toneClass =
    tone === "good"
      ? "text-emerald-300"
      : tone === "warn"
        ? "text-amber-300"
        : tone === "bad"
          ? "text-rose-300"
          : "text-slate-100";
  return (
    <div className="rounded-xl border border-white/10 bg-[#070d19] px-4 py-3">
      <p className="text-[11px] font-medium uppercase tracking-wider text-slate-500">{label}</p>
      <p className={cn("mt-1 text-xl font-semibold tabular-nums", toneClass)}>{value}</p>
      {hint !== undefined ? <p className="mt-0.5 text-[11px] text-slate-500">{hint}</p> : null}
    </div>
  );
}

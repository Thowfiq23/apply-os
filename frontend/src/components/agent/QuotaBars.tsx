"use client";

import { EmptyState, ProgressBar } from "@/components/ui";
import { cn } from "@/lib/cn";
import { formatDateTime, formatPercent, humanize } from "@/lib/format";
import type { LlmProvider, ModelTier, QuotaSummaryItem } from "@/lib/schemas";

export const RESERVE_THRESHOLD = 0.8;

export function quotaKey(provider: LlmProvider, tier: ModelTier): string {
  return `${provider}:${tier}`;
}

export function QuotaBars({ buckets }: { buckets: QuotaSummaryItem[] }) {
  if (buckets.length === 0) {
    return (
      <EmptyState
        title="No quota buckets reported"
        description="Buckets appear once an LLM provider records its first daily ledger entry."
      />
    );
  }

  return (
    <div className="space-y-3">
      {buckets.map((bucket) => {
        const reserve = bucket.reserve_mode_active || bucket.used_ratio >= RESERVE_THRESHOLD;
        const remaining = Math.max(0, bucket.daily_budget_tokens - bucket.tokens_used_today);
        return (
          <div
            key={quotaKey(bucket.provider, bucket.model_tier)}
            className={cn(
              "rounded-xl border p-3",
              reserve
                ? "border-amber-400/30 bg-amber-400/[0.06]"
                : "border-white/10 bg-[#050912]",
            )}
          >
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2">
                <span className="text-sm font-semibold text-slate-100">
                  {humanize(bucket.provider)}
                </span>
                <span className="rounded-full border border-white/10 bg-white/5 px-2 py-0.5 text-[10px] text-slate-300">
                  {humanize(bucket.model_tier)}
                </span>
                {reserve ? (
                  <span className="rounded-full border border-amber-400/30 bg-amber-400/10 px-2 py-0.5 text-[10px] font-semibold text-amber-200">
                    Reserve mode
                  </span>
                ) : null}
              </div>
              <span className="text-xs tabular-nums text-slate-300">
                {formatPercent(bucket.used_ratio, 1)}
              </span>
            </div>
            <ProgressBar
              value={bucket.used_ratio * 100}
              markerPercent={RESERVE_THRESHOLD * 100}
              tone={reserve ? "amber" : bucket.used_ratio >= 0.6 ? "cyan" : "emerald"}
              className="mt-2"
            />
            <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500">
              <span>
                {bucket.tokens_used_today.toLocaleString()} /{" "}
                {bucket.daily_budget_tokens.toLocaleString()} tokens · {remaining.toLocaleString()}{" "}
                left
              </span>
              <span>Resets {formatDateTime(bucket.resets_at)}</span>
            </div>
            <p className="mt-1 text-[10px] text-slate-600">
              80% normal ceiling · 20% emergency reserve for HITL/repair calls
            </p>
          </div>
        );
      })}
    </div>
  );
}

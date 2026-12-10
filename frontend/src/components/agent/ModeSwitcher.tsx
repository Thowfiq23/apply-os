"use client";

import { Bot, Eye, ShieldCheck, type LucideIcon } from "lucide-react";

import { cn } from "@/lib/cn";
import { runModeSchema, type RunMode } from "@/lib/schemas";

const MODE_META: Record<
  RunMode,
  { label: string; description: string; icon: LucideIcon; tone: string }
> = {
  DRY_RUN: {
    label: "Dry run",
    description: "Fills and verifies every field, compiles the resume, but never clicks submit.",
    icon: Eye,
    tone: "border-sky-400/40 bg-sky-400/10 text-sky-100",
  },
  CO_PILOT: {
    label: "Co-pilot",
    description: "Pauses before the final submit so you can approve or abort every application.",
    icon: ShieldCheck,
    tone: "border-amber-400/40 bg-amber-400/10 text-amber-100",
  },
  AUTO_SUBMIT: {
    label: "Auto-submit",
    description: "Submits automatically inside hard constraints after the deterministic safety gate.",
    icon: Bot,
    tone: "border-rose-400/40 bg-rose-400/10 text-rose-100",
  },
};

export function ModeSwitcher({
  mode,
  disabled,
  onChange,
}: {
  mode: RunMode;
  disabled: boolean;
  onChange: (mode: RunMode) => void;
}) {
  return (
    <div className="space-y-2">
      <div role="radiogroup" aria-label="Agent run mode" className="grid gap-2 sm:grid-cols-3">
        {runModeSchema.options.map((option) => {
          const meta = MODE_META[option];
          const active = option === mode;
          const Icon = meta.icon;
          return (
            <button
              key={option}
              type="button"
              role="radio"
              aria-checked={active}
              disabled={disabled}
              onClick={() => onChange(option)}
              className={cn(
                "flex flex-col gap-1 rounded-xl border px-3 py-3 text-left transition",
                active
                  ? meta.tone
                  : "border-white/10 bg-white/[0.025] text-slate-300 hover:border-white/20 hover:bg-white/5",
                "disabled:cursor-not-allowed disabled:opacity-50",
              )}
            >
              <span className="flex items-center gap-2 text-sm font-semibold">
                <Icon className="h-4 w-4" aria-hidden="true" />
                {meta.label}
              </span>
              <span
                className={cn(
                  "text-[11px] leading-relaxed",
                  active ? "text-current/80 opacity-80" : "text-slate-500",
                )}
              >
                {meta.description}
              </span>
            </button>
          );
        })}
      </div>
      {mode === "AUTO_SUBMIT" ? (
        <p className="rounded-lg border border-rose-400/20 bg-rose-400/[0.07] px-3 py-2 text-[11px] text-rose-200">
          Auto-submit is armed. The deterministic safety critic and daily cap still gate every
          submission.
        </p>
      ) : null}
    </div>
  );
}

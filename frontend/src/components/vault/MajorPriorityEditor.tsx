"use client";

import { ArrowDown, ArrowUp, GraduationCap } from "lucide-react";

import { cn } from "@/lib/cn";
import type { MajorDropdownPriority } from "@/lib/schemas";

export function moveItem(items: string[], index: number, direction: -1 | 1): string[] {
  const target = index + direction;
  if (target < 0 || target >= items.length) {
    return items;
  }
  const current = items[index];
  const neighbour = items[target];
  if (current === undefined || neighbour === undefined) {
    return items;
  }
  const next = [...items];
  next[index] = neighbour;
  next[target] = current;
  return next;
}

export function MajorPriorityEditor({
  value,
  onChange,
  disabled = false,
}: {
  value: MajorDropdownPriority;
  onChange: (next: MajorDropdownPriority) => void;
  disabled?: boolean | undefined;
}) {
  return (
    <div className="space-y-3">
      <div className="flex items-start gap-2 rounded-lg border border-cyan-400/20 bg-cyan-400/[0.06] px-3 py-2 text-[11px] leading-relaxed text-cyan-100/80">
        <GraduationCap className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
        <span>
          Ordered fallbacks are used <strong>only</strong> for constrained ATS dropdowns that omit
          the legal degree title. The Typst resume always prints the verbatim legal title.
        </span>
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <PriorityList
          title="AI & Data Science priority"
          items={value.ai_data}
          disabled={disabled}
          onChange={(items) => onChange({ ...value, ai_data: items })}
        />
        <PriorityList
          title="CSE / SWE priority"
          items={value.cse_swe}
          disabled={disabled}
          onChange={(items) => onChange({ ...value, cse_swe: items })}
        />
      </div>
    </div>
  );
}

function PriorityList({
  title,
  items,
  disabled,
  onChange,
}: {
  title: string;
  items: string[];
  disabled: boolean;
  onChange: (items: string[]) => void;
}) {
  return (
    <div className="rounded-xl border border-white/10 bg-[#050912] p-3">
      <p className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
        {title}
      </p>
      {items.length === 0 ? (
        <p className="rounded-lg border border-dashed border-white/10 px-3 py-4 text-center text-xs text-slate-500">
          No fallback options configured.
        </p>
      ) : (
        <ol className="space-y-1.5">
          {items.map((item, index) => (
            <li
              key={`${item}-${index}`}
              className="flex items-center justify-between gap-2 rounded-lg border border-white/5 bg-white/[0.03] px-2.5 py-1.5 text-xs text-slate-200"
            >
              <span className="min-w-0 truncate" title={item}>
                <span className="mr-2 text-[10px] tabular-nums text-slate-500">{index + 1}.</span>
                {item}
              </span>
              <span className="flex shrink-0 items-center gap-1">
                <button
                  type="button"
                  aria-label={`Move ${item} up`}
                  className={cn(
                    "rounded border border-white/10 p-1 text-slate-400 hover:bg-white/10 hover:text-slate-100",
                    "disabled:cursor-not-allowed disabled:opacity-30",
                  )}
                  onClick={() => onChange(moveItem(items, index, -1))}
                  disabled={disabled || index === 0}
                >
                  <ArrowUp className="h-3 w-3" aria-hidden="true" />
                </button>
                <button
                  type="button"
                  aria-label={`Move ${item} down`}
                  className={cn(
                    "rounded border border-white/10 p-1 text-slate-400 hover:bg-white/10 hover:text-slate-100",
                    "disabled:cursor-not-allowed disabled:opacity-30",
                  )}
                  onClick={() => onChange(moveItem(items, index, 1))}
                  disabled={disabled || index === items.length - 1}
                >
                  <ArrowDown className="h-3 w-3" aria-hidden="true" />
                </button>
              </span>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

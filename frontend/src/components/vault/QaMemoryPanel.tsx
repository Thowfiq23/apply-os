"use client";

import { Check, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";

import {
  ErrorBanner,
  inputClass,
  primaryButtonClass,
  secondaryButtonClass,
} from "@/components/ui";
import { cn } from "@/lib/cn";
import { formatDateTime, humanize } from "@/lib/format";
import {
  trackScopeSchema,
  type QaMemory,
  type QaMemoryUpdateRequest,
  type TrackScope,
} from "@/lib/schemas";

export function QaMemoryPanel({
  memories,
  busy,
  onUpdate,
  onDelete,
}: {
  memories: QaMemory[];
  busy: boolean;
  onUpdate: (id: string, payload: QaMemoryUpdateRequest) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
}) {
  if (memories.length === 0) {
    return (
      <p className="rounded-xl border border-dashed border-white/10 px-6 py-10 text-center text-xs text-slate-500">
        No learned Q&A entries yet. Answers approved during HITL review appear here.
      </p>
    );
  }

  return (
    <ul className="space-y-3">
      {memories.map((memory) => (
        <QaMemoryRow
          key={memory.id}
          memory={memory}
          busy={busy}
          onUpdate={onUpdate}
          onDelete={onDelete}
        />
      ))}
    </ul>
  );
}

function QaMemoryRow({
  memory,
  busy,
  onUpdate,
  onDelete,
}: {
  memory: QaMemory;
  busy: boolean;
  onUpdate: (id: string, payload: QaMemoryUpdateRequest) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
}) {
  const [answer, setAnswer] = useState(memory.answer_text);
  const [approved, setApproved] = useState(memory.approved_by_user);
  const [scope, setScope] = useState<TrackScope>(memory.track_scope);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    setAnswer(memory.answer_text);
    setApproved(memory.approved_by_user);
    setScope(memory.track_scope);
    setError(null);
  }, [memory]);

  async function save(): Promise<void> {
    setSaving(true);
    setError(null);
    try {
      await onUpdate(memory.id, {
        answer_text: answer,
        approved_by_user: approved,
        track_scope: scope,
      });
    } catch (saveError) {
      setError(saveError);
    } finally {
      setSaving(false);
    }
  }

  async function remove(): Promise<void> {
    setError(null);
    try {
      await onDelete(memory.id);
    } catch (deleteError) {
      setError(deleteError);
    }
  }

  const disabled = busy || saving;

  return (
    <li className="rounded-xl border border-white/10 bg-[#050912] p-4">
      {error !== null ? (
        <div className="mb-3">
          <ErrorBanner error={error} onDismiss={() => setError(null)} />
        </div>
      ) : null}
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="text-sm font-medium text-slate-100">{memory.canonical_question}</p>
          <p className="mt-0.5 text-[11px] text-slate-500">
            {humanize(memory.question_category)} · used {memory.usage_count}× ·{" "}
            {memory.cited_chunk_ids.length} cited chunks · updated{" "}
            {formatDateTime(memory.updated_at)}
          </p>
        </div>
        <span
          className={cn(
            "rounded-full border px-2 py-0.5 text-[10px] font-medium",
            memory.approved_by_user
              ? "border-emerald-400/25 bg-emerald-400/10 text-emerald-200"
              : "border-amber-400/25 bg-amber-400/10 text-amber-200",
          )}
        >
          {memory.approved_by_user ? "Approved" : "Pending review"}
        </span>
      </div>

      <textarea
        aria-label={`Answer for ${memory.canonical_question}`}
        className={cn(inputClass, "mt-3 min-h-24 resize-y")}
        value={answer}
        onChange={(event) => setAnswer(event.target.value)}
      />

      <div className="mt-3 flex flex-wrap items-center gap-3">
        <label className="flex items-center gap-2 text-xs text-slate-300">
          <input
            type="checkbox"
            className="h-4 w-4 accent-emerald-400"
            checked={approved}
            onChange={(event) => setApproved(event.target.checked)}
          />
          Approved by operator
        </label>
        <select
          aria-label={`Track scope for ${memory.canonical_question}`}
          className={cn(inputClass, "w-auto")}
          value={scope}
          onChange={(event) => setScope(event.target.value as TrackScope)}
        >
          {trackScopeSchema.options.map((option) => (
            <option key={option} value={option}>
              {option === "all" ? "All tracks" : humanize(option)}
            </option>
          ))}
        </select>
        <div className="ml-auto flex items-center gap-2">
          <button
            type="button"
            className={primaryButtonClass}
            onClick={() => void save()}
            disabled={disabled}
          >
            <Check className="h-4 w-4" aria-hidden="true" />
            Save answer
          </button>
          <button
            type="button"
            className={secondaryButtonClass}
            onClick={() => void remove()}
            disabled={disabled}
            aria-label={`Delete ${memory.canonical_question}`}
          >
            <Trash2 className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </div>
    </li>
  );
}

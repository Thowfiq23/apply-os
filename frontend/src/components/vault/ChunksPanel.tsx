"use client";

import { Pencil, Plus, Trash2, X } from "lucide-react";
import { useState, type FormEvent } from "react";

import {
  ErrorBanner,
  Field,
  inputClass,
  primaryButtonClass,
  secondaryButtonClass,
} from "@/components/ui";
import { cn } from "@/lib/cn";
import { humanize } from "@/lib/format";
import {
  chunkCreateRequestSchema,
  experienceCategorySchema,
  resumeTrackSchema,
  type ChunkCreateRequest,
  type ChunkUpdateRequest,
  type ExperienceCategory,
  type ExperienceChunk,
  type ResumeTrack,
} from "@/lib/schemas";

export interface ChunkFilters {
  category: ExperienceCategory | "";
  track: ResumeTrack | "";
}

interface ChunkDraft {
  id: string | null;
  category: ExperienceCategory;
  title: string;
  content: string;
  organization: string;
  dateRange: string;
  techStack: string;
  trackTags: ResumeTrack[];
}

const EMPTY_DRAFT: ChunkDraft = {
  id: null,
  category: "project",
  title: "",
  content: "",
  organization: "",
  dateRange: "",
  techStack: "",
  trackTags: ["swe_backend"],
};

function draftFromChunk(chunk: ExperienceChunk): ChunkDraft {
  return {
    id: chunk.id,
    category: chunk.category,
    title: chunk.title,
    content: chunk.content,
    organization: chunk.organization ?? "",
    dateRange: chunk.date_range ?? "",
    techStack: chunk.tech_stack.join(", "),
    trackTags: [...chunk.track_tags],
  };
}

export function ChunksPanel({
  chunks,
  filters,
  busy,
  onFilterChange,
  onCreate,
  onUpdate,
  onDelete,
}: {
  chunks: ExperienceChunk[];
  filters: ChunkFilters;
  busy: boolean;
  onFilterChange: (next: ChunkFilters) => void;
  onCreate: (payload: ChunkCreateRequest) => Promise<void>;
  onUpdate: (id: string, payload: ChunkUpdateRequest) => Promise<void>;
  onDelete: (id: string) => Promise<void>;
}) {
  const [draft, setDraft] = useState<ChunkDraft>(() => ({ ...EMPTY_DRAFT }));
  const [formOpen, setFormOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);

  function updateDraft(patch: Partial<ChunkDraft>): void {
    setDraft((current) => ({ ...current, ...patch }));
  }

  function startCreate(): void {
    setDraft({ ...EMPTY_DRAFT });
    setFormOpen(true);
    setError(null);
  }

  function startEdit(chunk: ExperienceChunk): void {
    setDraft(draftFromChunk(chunk));
    setFormOpen(true);
    setError(null);
  }

  function toggleTrack(track: ResumeTrack): void {
    setDraft((current) => ({
      ...current,
      trackTags: current.trackTags.includes(track)
        ? current.trackTags.filter((value) => value !== track)
        : [...current.trackTags, track],
    }));
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setError(null);

    const parsed = chunkCreateRequestSchema.safeParse({
      category: draft.category,
      title: draft.title.trim(),
      content: draft.content.trim(),
      organization: draft.organization.trim() === "" ? null : draft.organization.trim(),
      date_range: draft.dateRange.trim() === "" ? null : draft.dateRange.trim(),
      tech_stack: draft.techStack
        .split(",")
        .map((item) => item.trim())
        .filter((item) => item.length > 0),
      track_tags: draft.trackTags,
      metrics_json: [],
    });
    if (!parsed.success) {
      setError(new Error(parsed.error.issues[0]?.message ?? "Invalid chunk payload."));
      return;
    }

    setSaving(true);
    try {
      if (draft.id === null) {
        await onCreate(parsed.data);
      } else {
        const { metrics_json: _metrics, ...update } = parsed.data;
        await onUpdate(draft.id, update);
      }
      setDraft({ ...EMPTY_DRAFT });
      setFormOpen(false);
    } catch (saveError) {
      setError(saveError);
    } finally {
      setSaving(false);
    }
  }

  async function handleDelete(id: string): Promise<void> {
    setError(null);
    try {
      await onDelete(id);
    } catch (deleteError) {
      setError(deleteError);
    }
  }

  const disabled = busy || saving;

  return (
    <div className="space-y-4">
      {error !== null ? <ErrorBanner error={error} onDismiss={() => setError(null)} /> : null}

      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex flex-wrap gap-3">
          <Field label="Category" htmlFor="chunk-filter-category">
            <select
              id="chunk-filter-category"
              className={inputClass}
              value={filters.category}
              onChange={(event) =>
                onFilterChange({
                  ...filters,
                  category: event.target.value as ExperienceCategory | "",
                })
              }
            >
              <option value="">All categories</option>
              {experienceCategorySchema.options.map((category) => (
                <option key={category} value={category}>
                  {humanize(category)}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Track tag" htmlFor="chunk-filter-track">
            <select
              id="chunk-filter-track"
              className={inputClass}
              value={filters.track}
              onChange={(event) =>
                onFilterChange({ ...filters, track: event.target.value as ResumeTrack | "" })
              }
            >
              <option value="">All tracks</option>
              {resumeTrackSchema.options.map((track) => (
                <option key={track} value={track}>
                  {humanize(track)}
                </option>
              ))}
            </select>
          </Field>
        </div>
        <button type="button" className={primaryButtonClass} onClick={startCreate}>
          <Plus className="h-4 w-4" aria-hidden="true" />
          New chunk
        </button>
      </div>

      {formOpen ? (
        <form
          onSubmit={(event) => void handleSubmit(event)}
          className="space-y-4 rounded-xl border border-cyan-400/20 bg-cyan-400/[0.04] p-4"
        >
          <div className="flex items-center justify-between">
            <h4 className="text-sm font-semibold text-cyan-100">
              {draft.id === null ? "Create experience chunk" : "Edit experience chunk"}
            </h4>
            <button
              type="button"
              aria-label="Close chunk form"
              className="rounded-md p-1 text-slate-400 hover:bg-white/10 hover:text-slate-100"
              onClick={() => {
                setFormOpen(false);
                setError(null);
              }}
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Category" htmlFor="chunk-category">
              <select
                id="chunk-category"
                className={inputClass}
                value={draft.category}
                onChange={(event) =>
                  updateDraft({ category: event.target.value as ExperienceCategory })
                }
              >
                {experienceCategorySchema.options.map((category) => (
                  <option key={category} value={category}>
                    {humanize(category)}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Title" htmlFor="chunk-title">
              <input
                id="chunk-title"
                className={inputClass}
                value={draft.title}
                onChange={(event) => updateDraft({ title: event.target.value })}
                required
              />
            </Field>
            <Field label="Organization" htmlFor="chunk-organization">
              <input
                id="chunk-organization"
                className={inputClass}
                value={draft.organization}
                onChange={(event) => updateDraft({ organization: event.target.value })}
              />
            </Field>
            <Field label="Date range" htmlFor="chunk-date-range" hint="Example: Jun 2025 – Aug 2025">
              <input
                id="chunk-date-range"
                className={inputClass}
                value={draft.dateRange}
                onChange={(event) => updateDraft({ dateRange: event.target.value })}
              />
            </Field>
          </div>
          <Field label="Verified content" htmlFor="chunk-content">
            <textarea
              id="chunk-content"
              className={cn(inputClass, "min-h-28 resize-y")}
              value={draft.content}
              onChange={(event) => updateDraft({ content: event.target.value })}
              required
            />
          </Field>
          <Field label="Tech stack" htmlFor="chunk-tech" hint="Comma-separated verified technologies.">
            <input
              id="chunk-tech"
              className={inputClass}
              value={draft.techStack}
              onChange={(event) => updateDraft({ techStack: event.target.value })}
            />
          </Field>
          <fieldset>
            <legend className="text-xs font-medium text-slate-300">Track tags</legend>
            <div className="mt-2 flex flex-wrap gap-2">
              {resumeTrackSchema.options.map((track) => {
                const checked = draft.trackTags.includes(track);
                return (
                  <label
                    key={track}
                    className={cn(
                      "inline-flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-1.5 text-xs transition",
                      checked
                        ? "border-cyan-400/40 bg-cyan-400/15 text-cyan-100"
                        : "border-white/10 bg-white/5 text-slate-400 hover:bg-white/10",
                    )}
                  >
                    <input
                      type="checkbox"
                      className="h-3.5 w-3.5 accent-cyan-400"
                      checked={checked}
                      onChange={() => toggleTrack(track)}
                    />
                    {humanize(track)}
                  </label>
                );
              })}
            </div>
          </fieldset>
          <div className="flex justify-end gap-2">
            <button
              type="button"
              className={secondaryButtonClass}
              onClick={() => {
                setFormOpen(false);
                setDraft({ ...EMPTY_DRAFT });
              }}
              disabled={saving}
            >
              Cancel
            </button>
            <button type="submit" className={primaryButtonClass} disabled={disabled}>
              {draft.id === null ? "Create chunk" : "Save chunk"}
            </button>
          </div>
        </form>
      ) : null}

      {chunks.length === 0 ? (
        <p className="rounded-xl border border-dashed border-white/10 px-6 py-10 text-center text-xs text-slate-500">
          No active chunks match these filters. Every resume line must come from a verified chunk.
        </p>
      ) : (
        <ul className="grid gap-3 lg:grid-cols-2">
          {chunks.map((chunk) => (
            <li
              key={chunk.id}
              className="rounded-xl border border-white/10 bg-[#050912] p-4"
            >
              <div className="flex items-start justify-between gap-3">
                <div>
                  <p className="text-sm font-semibold text-slate-100">{chunk.title}</p>
                  <p className="mt-0.5 text-[11px] text-slate-500">
                    {humanize(chunk.category)}
                    {chunk.organization !== null ? ` · ${chunk.organization}` : ""}
                    {chunk.date_range !== null ? ` · ${chunk.date_range}` : ""}
                  </p>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  <button
                    type="button"
                    className="rounded-md border border-white/10 p-1.5 text-slate-400 hover:bg-white/10 hover:text-slate-100"
                    aria-label={`Edit ${chunk.title}`}
                    onClick={() => startEdit(chunk)}
                  >
                    <Pencil className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                  <button
                    type="button"
                    className="rounded-md border border-rose-400/20 p-1.5 text-rose-300 hover:bg-rose-400/10"
                    aria-label={`Delete ${chunk.title}`}
                    onClick={() => void handleDelete(chunk.id)}
                    disabled={disabled}
                  >
                    <Trash2 className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </div>
              </div>
              <p className="mt-3 whitespace-pre-wrap text-sm leading-relaxed text-slate-300">
                {chunk.content}
              </p>
              <div className="mt-3 flex flex-wrap items-center gap-1.5">
                {chunk.track_tags.map((track) => (
                  <span
                    key={track}
                    className="rounded-full border border-cyan-400/20 bg-cyan-400/5 px-2 py-0.5 text-[10px] text-cyan-200"
                  >
                    {humanize(track)}
                  </span>
                ))}
                {chunk.tech_stack.map((tech) => (
                  <span
                    key={tech}
                    className="rounded-full border border-white/10 bg-white/5 px-2 py-0.5 text-[10px] text-slate-400"
                  >
                    {tech}
                  </span>
                ))}
                <span className="ml-auto text-[10px] text-slate-600">
                  {chunk.embedding.length}-dim embedding
                </span>
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

"use client";

import { useState, type FormEvent } from "react";

import { describeApiError } from "@/lib/api";
import { manualJobCreateRequestSchema, type ManualJobCreateRequest } from "@/lib/schemas";
import {
  ErrorBanner,
  Field,
  inputClass,
  primaryButtonClass,
  secondaryButtonClass,
} from "@/components/ui";

export function ManualJobForm({
  onCreate,
  onCancel,
}: {
  onCreate: (payload: ManualJobCreateRequest) => Promise<void>;
  onCancel: () => void;
}) {
  const [applyUrl, setApplyUrl] = useState("");
  const [company, setCompany] = useState("");
  const [title, setTitle] = useState("");
  const [domainTag, setDomainTag] = useState<string>("");
  const [deadline, setDeadline] = useState("");
  const [starred, setStarred] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  async function handleSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setError(null);

    const candidate = {
      apply_url: applyUrl.trim(),
      company: company.trim(),
      title: title.trim(),
      ...(domainTag === "" ? {} : { domain_tag: domainTag }),
      ...(deadline === "" ? {} : { apply_deadline: new Date(deadline).toISOString() }),
      is_starred: starred,
    };

    const parsed = manualJobCreateRequestSchema.safeParse(candidate);
    if (!parsed.success) {
      setError(new Error(parsed.error.issues[0]?.message ?? "Invalid job payload."));
      return;
    }

    setBusy(true);
    try {
      await onCreate(parsed.data);
      setApplyUrl("");
      setCompany("");
      setTitle("");
      setDomainTag("");
      setDeadline("");
      setStarred(false);
    } catch (createError) {
      setError(createError);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      onSubmit={handleSubmit}
      aria-label="Manual job submission"
      className="space-y-4"
    >
      {error !== null ? <ErrorBanner error={error} /> : null}
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Apply URL" htmlFor="manual-apply-url" hint="ATS provider is detected from this URL.">
          <input
            id="manual-apply-url"
            className={inputClass}
            value={applyUrl}
            onChange={(event) => setApplyUrl(event.target.value)}
            placeholder="https://careers.example.com/job/123"
            required
          />
        </Field>
        <Field label="Company" htmlFor="manual-company">
          <input
            id="manual-company"
            className={inputClass}
            value={company}
            onChange={(event) => setCompany(event.target.value)}
            placeholder="Globex"
            required
          />
        </Field>
        <Field label="Role title" htmlFor="manual-title">
          <input
            id="manual-title"
            className={inputClass}
            value={title}
            onChange={(event) => setTitle(event.target.value)}
            placeholder="Backend Engineer"
            required
          />
        </Field>
        <Field label="Domain track" htmlFor="manual-domain" hint="Leave blank to auto-classify from the title.">
          <select
            id="manual-domain"
            className={inputClass}
            value={domainTag}
            onChange={(event) => setDomainTag(event.target.value)}
          >
            <option value="">Auto-classify</option>
            <option value="swe_backend">SWE / Backend</option>
            <option value="fullstack">Full-stack</option>
            <option value="ai_ml_agentic">AI/ML & Agentic</option>
            <option value="data_engineering">Data Engineering</option>
            <option value="swe_general">SWE General</option>
          </select>
        </Field>
        <Field label="Apply deadline" htmlFor="manual-deadline">
          <input
            id="manual-deadline"
            type="datetime-local"
            className={inputClass}
            value={deadline}
            onChange={(event) => setDeadline(event.target.value)}
          />
        </Field>
        <label className="flex items-center gap-2 self-end rounded-lg border border-white/10 bg-[#070d19] px-3 py-2 text-sm text-slate-300">
          <input
            type="checkbox"
            className="h-4 w-4 accent-cyan-400"
            checked={starred}
            onChange={(event) => setStarred(event.target.checked)}
          />
          Star this job
        </label>
      </div>
      <div className="flex items-center justify-end gap-2">
        <button type="button" className={secondaryButtonClass} onClick={onCancel} disabled={busy}>
          Cancel
        </button>
        <button type="submit" className={primaryButtonClass} disabled={busy}>
          {busy ? "Queueing…" : "Queue manual job"}
        </button>
      </div>
      {error === null ? null : (
        <p className="text-[11px] text-slate-500">{describeApiError(error)}</p>
      )}
    </form>
  );
}

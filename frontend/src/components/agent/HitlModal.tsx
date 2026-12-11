"use client";

import { AlertTriangle, X } from "lucide-react";
import { useState } from "react";

import {
  ErrorBanner,
  Field,
  dangerButtonClass,
  inputClass,
  primaryButtonClass,
  secondaryButtonClass,
} from "@/components/ui";
import { describeApiError } from "@/lib/api";
import { cn } from "@/lib/cn";
import {
  hitlResumeRequestSchema,
  type HitlReason,
  type HitlResumeRequest,
  type JsonValue,
} from "@/lib/schemas";

const REASON_COPY: Record<HitlReason, { title: string; description: string }> = {
  CO_PILOT_SUBMIT_APPROVAL: {
    title: "Co-pilot submit approval",
    description:
      "The safety critic passed. Review the prepared application, then approve or abort the final submit.",
  },
  CAPTCHA_HITL_REQUIRED: {
    title: "CAPTCHA challenge",
    description:
      "Solve the CAPTCHA in the Patchright browser session, then confirm here so the graph can continue.",
  },
  OTP_HITL_REQUIRED: {
    title: "Email OTP challenge",
    description:
      "The local IMAP listener could not extract the code. Enter the OTP exactly as received.",
  },
  MAJOR_DROPDOWN_HITL_REQUIRED: {
    title: "Major dropdown fallback",
    description:
      "The ATS dropdown omits the legal degree title. Choose the closest ordered fallback option.",
  },
  LOW_CONFIDENCE_REVIEW: {
    title: "Low-confidence answer review",
    description:
      "A generated free-text answer scored below the confidence floor. Approve the draft or edit it before submission.",
  },
  QUOTA_EXHAUSTED_MANUAL_FINISH: {
    title: "Quota exhausted",
    description:
      "All free LLM providers are exhausted. The run can be marked for manual completion without spending tokens.",
  },
};

function readString(payload: Record<string, JsonValue>, keys: readonly string[]): string | undefined {
  for (const key of keys) {
    const value = payload[key];
    if (typeof value === "string" && value.trim().length > 0) {
      return value;
    }
  }
  return undefined;
}

function readStringList(
  payload: Record<string, JsonValue>,
  keys: readonly string[],
): string[] {
  for (const key of keys) {
    const value = payload[key];
    if (Array.isArray(value) && value.every((item) => typeof item === "string")) {
      return value;
    }
  }
  return [];
}

interface DraftRow {
  field_id: string;
  field_label: string;
  answer: string;
  save_to_qa_memory: boolean;
}

function readDrafts(payload: Record<string, JsonValue>): DraftRow[] {
  const raw = payload.drafts;
  if (Array.isArray(raw)) {
    const rows: DraftRow[] = [];
    for (const item of raw) {
      if (typeof item !== "object" || item === null || Array.isArray(item)) {
        continue;
      }
      const record = item as Record<string, JsonValue>;
      const fieldId = typeof record.field_id === "string" ? record.field_id.trim() : "";
      const fieldLabel =
        typeof record.field_label === "string" ? record.field_label.trim() : "";
      const draftAnswer =
        typeof record.draft_answer === "string" ? record.draft_answer : "";
      if (fieldId === "" && fieldLabel === "") {
        continue;
      }
      rows.push({
        field_id: fieldId === "" ? fieldLabel : fieldId,
        field_label: fieldLabel,
        answer: draftAnswer,
        save_to_qa_memory: true,
      });
    }
    if (rows.length > 0) {
      return rows;
    }
  }
  const label =
    readString(payload, ["question", "field_label", "label", "prompt"]) ??
    "Generated free-text answer";
  return [
    {
      field_id: label,
      field_label: label,
      answer: readString(payload, ["draft_answer", "answer", "suggested_answer"]) ?? "",
      save_to_qa_memory: true,
    },
  ];
}

export interface HitlModalProps {
  jobId: string;
  company: string;
  reason: HitlReason;
  payload: Record<string, JsonValue>;
  onClose: () => void;
  onSubmit: (payload: HitlResumeRequest) => Promise<void>;
}

export function HitlModal({
  jobId,
  company,
  reason,
  payload,
  onClose,
  onSubmit,
}: HitlModalProps) {
  const copy = REASON_COPY[reason];
  const autoResume = payload.auto_resume === true;
  const [otp, setOtp] = useState("");
  const [captchaSolved, setCaptchaSolved] = useState(false);
  const [majorOptions] = useState<string[]>(() =>
    readStringList(payload, ["options", "major_options", "dropdown_options", "choices"]),
  );
  const [majorOption, setMajorOption] = useState(() =>
    readString(payload, ["selected_major_option", "current_option", "value"]) ?? "",
  );
  const [drafts, setDrafts] = useState<DraftRow[]>(() => readDrafts(payload));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  function updateDraft(index: number, patch: Partial<DraftRow>): void {
    setDrafts((current) =>
      current.map((row, rowIndex) => (rowIndex === index ? { ...row, ...patch } : row)),
    );
  }

  const contextEntries = Object.entries(payload)
    .filter(
      ([, value]) =>
        typeof value === "string" || typeof value === "number" || typeof value === "boolean",
    )
    .slice(0, 8);

  async function submit(decision: "approve" | "edit" | "abort"): Promise<void> {
    setError(null);

    if (decision !== "abort") {
      if (reason === "OTP_HITL_REQUIRED" && !/^\d{4,10}$/.test(otp)) {
        setError(new Error("Enter the 4 to 10 digit OTP."));
        return;
      }
      if (reason === "CAPTCHA_HITL_REQUIRED" && !captchaSolved) {
        setError(new Error("Confirm the CAPTCHA is solved before continuing."));
        return;
      }
      if (reason === "MAJOR_DROPDOWN_HITL_REQUIRED" && majorOption.trim() === "") {
        setError(new Error("Select or type the closest major option."));
        return;
      }
      if (reason === "LOW_CONFIDENCE_REVIEW" && decision === "edit") {
        if (drafts.length === 0 || drafts.some((draft) => draft.answer.trim() === "")) {
          setError(new Error("Edit every low-confidence answer before submitting."));
          return;
        }
      }
    }

    const candidate: Record<string, unknown> = { decision, edited_answers: [] };
    if (decision !== "abort") {
      if (reason === "OTP_HITL_REQUIRED") {
        candidate.otp_code = otp;
      }
      if (reason === "CAPTCHA_HITL_REQUIRED") {
        candidate.captcha_solved = captchaSolved;
      }
      if (reason === "MAJOR_DROPDOWN_HITL_REQUIRED") {
        candidate.selected_major_option = majorOption.trim();
      }
      if (reason === "LOW_CONFIDENCE_REVIEW" && decision === "edit") {
        candidate.edited_answers = drafts.map((draft) => ({
          field_id: draft.field_id,
          ...(draft.field_label.trim() === "" ? {} : { field_label: draft.field_label.trim() }),
          answer: draft.answer.trim(),
          save_to_qa_memory: draft.save_to_qa_memory,
        }));
      }
    }

    const parsed = hitlResumeRequestSchema.safeParse(candidate);
    if (!parsed.success) {
      setError(new Error(parsed.error.issues[0]?.message ?? "Invalid HITL payload."));
      return;
    }

    setBusy(true);
    try {
      await onSubmit(parsed.data);
    } catch (submitError) {
      setError(submitError);
    } finally {
      setBusy(false);
    }
  }

  const primaryDecision: "approve" | "edit" =
    reason === "QUOTA_EXHAUSTED_MANUAL_FINISH" ? "edit" : "approve";
  const primaryLabel =
    reason === "CO_PILOT_SUBMIT_APPROVAL"
      ? "Approve submit"
      : reason === "OTP_HITL_REQUIRED"
        ? "Verify OTP"
        : reason === "CAPTCHA_HITL_REQUIRED"
          ? "Confirm solved"
          : reason === "MAJOR_DROPDOWN_HITL_REQUIRED"
            ? "Confirm major"
            : reason === "LOW_CONFIDENCE_REVIEW"
              ? "Approve draft"
              : "Mark for manual finish";

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4">
      <button
        type="button"
        aria-label="Close HITL dialog"
        className="absolute inset-0 bg-black/70 backdrop-blur-sm"
        onClick={() => {
          if (!busy) {
            onClose();
          }
        }}
      />
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="hitl-title"
        aria-describedby="hitl-description"
        className="relative w-full max-w-xl rounded-2xl border border-fuchsia-400/25 bg-[#080d18] p-5 shadow-[0_30px_120px_rgba(0,0,0,0.6)]"
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-start gap-3">
            <span className="mt-0.5 grid h-9 w-9 place-items-center rounded-lg border border-amber-400/30 bg-amber-400/10 text-amber-300">
              <AlertTriangle className="h-4 w-4" aria-hidden="true" />
            </span>
            <div>
              <p className="text-[10px] font-semibold uppercase tracking-[0.2em] text-fuchsia-300">
                Human-in-the-loop
              </p>
              <h2 id="hitl-title" className="mt-0.5 text-lg font-semibold text-slate-50">
                {copy.title}
              </h2>
              <p className="mt-0.5 text-xs text-slate-400">{company}</p>
            </div>
          </div>
          <button
            type="button"
            aria-label="Close"
            className="rounded-md p-1 text-slate-400 hover:bg-white/10 hover:text-slate-100 disabled:opacity-40"
            onClick={onClose}
            disabled={busy}
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>

        <p id="hitl-description" className="mt-3 text-sm leading-relaxed text-slate-300">
          {autoResume && reason === "QUOTA_EXHAUSTED_MANUAL_FINISH"
            ? "All free providers are at their daily ceiling. The run is parked and will resume automatically after the next quota reset."
            : copy.description}
        </p>

        <div className="mt-3 rounded-lg border border-white/10 bg-white/[0.03] px-3 py-2 text-[11px] text-slate-500">
          Job <span className="font-mono text-slate-400">{jobId}</span> · reason{" "}
          <span className="font-mono text-fuchsia-300">{reason}</span>
        </div>

        {error !== null ? (
          <div className="mt-3">
            <ErrorBanner error={error} onDismiss={() => setError(null)} />
          </div>
        ) : null}

        <div className="mt-4 space-y-3">
          {reason === "OTP_HITL_REQUIRED" ? (
            <Field
              label="One-time code"
              htmlFor="hitl-otp"
              hint="Digits only. The code is never sent to an external LLM."
            >
              <input
                id="hitl-otp"
                className={cn(inputClass, "font-mono tracking-[0.3em]")}
                value={otp}
                inputMode="numeric"
                autoComplete="one-time-code"
                maxLength={10}
                onChange={(event) => setOtp(event.target.value.replace(/\D/g, ""))}
                placeholder="123456"
              />
            </Field>
          ) : null}

          {reason === "CAPTCHA_HITL_REQUIRED" ? (
            <label className="flex items-center gap-2 rounded-lg border border-white/10 bg-[#050912] px-3 py-2.5 text-sm text-slate-200">
              <input
                type="checkbox"
                className="h-4 w-4 accent-emerald-400"
                checked={captchaSolved}
                onChange={(event) => setCaptchaSolved(event.target.checked)}
              />
              I solved the CAPTCHA in the local browser session
            </label>
          ) : null}

          {reason === "MAJOR_DROPDOWN_HITL_REQUIRED" ? (
            <Field
              label="Closest ATS major option"
              htmlFor="hitl-major"
              hint="The legal degree title is unchanged on the resume; this only fills the constrained dropdown."
            >
              {majorOptions.length > 0 ? (
                <select
                  id="hitl-major"
                  className={inputClass}
                  value={majorOption}
                  onChange={(event) => setMajorOption(event.target.value)}
                >
                  <option value="">Select an option</option>
                  {majorOptions.map((option) => (
                    <option key={option} value={option}>
                      {option}
                    </option>
                  ))}
                </select>
              ) : (
                <input
                  id="hitl-major"
                  className={inputClass}
                  value={majorOption}
                  onChange={(event) => setMajorOption(event.target.value)}
                  placeholder="Computer Science and Engineering"
                />
              )}
            </Field>
          ) : null}

          {reason === "LOW_CONFIDENCE_REVIEW" ? (
            <div className="space-y-3">
              {drafts.map((draft, index) => {
                const answerId = `hitl-answer-${index}`;
                const answerLabel = drafts.length > 1 ? `Answer ${index + 1}` : "Answer";
                return (
                  <div
                    key={`${draft.field_id}-${index}`}
                    className="space-y-2 rounded-lg border border-white/10 bg-[#050912] px-3 py-2"
                  >
                    <p className="text-xs text-slate-300">
                      <span className="text-slate-500">Question: </span>
                      {draft.field_label || draft.field_id}
                    </p>
                    <Field label={answerLabel} htmlFor={answerId}>
                      <textarea
                        id={answerId}
                        className={cn(inputClass, "min-h-24 resize-y")}
                        value={draft.answer}
                        onChange={(event) => updateDraft(index, { answer: event.target.value })}
                      />
                    </Field>
                    <label className="flex items-center gap-2 text-xs text-slate-300">
                      <input
                        type="checkbox"
                        className="h-4 w-4 accent-cyan-400"
                        checked={draft.save_to_qa_memory}
                        onChange={(event) =>
                          updateDraft(index, { save_to_qa_memory: event.target.checked })
                        }
                      />
                      Save the edited answer to Q&amp;A memory
                    </label>
                  </div>
                );
              })}
            </div>
          ) : null}

          {reason === "QUOTA_EXHAUSTED_MANUAL_FINISH" ? (
            <div className="rounded-lg border border-amber-400/20 bg-amber-400/[0.06] px-3 py-2 text-xs leading-relaxed text-amber-100/80">
              {autoResume
                ? "No action is needed. The scheduler wakes this job automatically after the earliest provider reset."
                : "No provider has reserve tokens left. Marking for manual finish keeps the audit trail and avoids another network attempt."}
            </div>
          ) : null}

          {contextEntries.length > 0 ? (
            <dl className="grid grid-cols-2 gap-2 rounded-lg border border-white/5 bg-white/[0.02] px-3 py-2 text-[11px]">
              {contextEntries.map(([key, value]) => (
                <div key={key} className="min-w-0">
                  <dt className="truncate text-slate-500">{key}</dt>
                  <dd className="truncate text-slate-300" title={String(value)}>
                    {String(value)}
                  </dd>
                </div>
              ))}
            </dl>
          ) : null}
        </div>

        <div className="mt-5 flex flex-wrap items-center justify-end gap-2">
          {autoResume ? (
            <button
              type="button"
              className={secondaryButtonClass}
              onClick={onClose}
              disabled={busy}
            >
              Close without resuming
            </button>
          ) : (
            <>
              <button
                type="button"
                className={dangerButtonClass}
                onClick={() => void submit("abort")}
                disabled={busy}
              >
                Abort run
              </button>
              {reason === "LOW_CONFIDENCE_REVIEW" ? (
                <button
                  type="button"
                  className={secondaryButtonClass}
                  onClick={() => void submit("edit")}
                  disabled={busy}
                >
                  Submit edit
                </button>
              ) : null}
              <button
                type="button"
                className={primaryButtonClass}
                onClick={() => void submit(primaryDecision)}
                disabled={busy}
              >
                {busy ? "Resuming…" : primaryLabel}
              </button>
            </>
          )}
        </div>

        {error === null ? null : (
          <p className="mt-2 text-right text-[10px] text-slate-500">
            {describeApiError(error)}
          </p>
        )}
      </div>
    </div>
  );
}

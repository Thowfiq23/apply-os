"use client";

import { Lock, Save } from "lucide-react";
import { useEffect, useState } from "react";

import {
  ErrorBanner,
  Field,
  inputClass,
  primaryButtonClass,
} from "@/components/ui";
import { MajorPriorityEditor } from "@/components/vault/MajorPriorityEditor";
import { cn } from "@/lib/cn";
import type {
  ProfileJson,
  ProfileLinks,
  VaultResponse,
  VaultUpdateRequest,
} from "@/lib/schemas";

function numeric(value: string, fallback: number): number {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

export function ProfileEditor({
  vault,
  onSave,
  busy = false,
  creating = false,
}: {
  vault: VaultResponse;
  onSave: (payload: VaultUpdateRequest) => Promise<void>;
  busy?: boolean | undefined;
  creating?: boolean | undefined;
}) {
  const [fullName, setFullName] = useState(vault.full_name);
  const [email, setEmail] = useState(vault.email);
  const [phone, setPhone] = useState(vault.phone);
  const [city, setCity] = useState(vault.location_city);
  const [country, setCountry] = useState(vault.location_country);
  const [profile, setProfile] = useState<ProfileJson>(vault.profile_json);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    setFullName(vault.full_name);
    setEmail(vault.email);
    setPhone(vault.phone);
    setCity(vault.location_city);
    setCountry(vault.location_country);
    setProfile(vault.profile_json);
    setError(null);
  }, [vault]);

  function patchProfile(patch: Partial<ProfileJson>): void {
    setProfile((current) => ({ ...current, ...patch }));
  }

  function patchLinks(patch: Partial<ProfileLinks>): void {
    setProfile((current) => ({ ...current, links: { ...current.links, ...patch } }));
  }

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setError(null);
    setSaving(true);
    try {
      await onSave({
        full_name: fullName,
        email,
        phone,
        location_city: city,
        location_country: country,
        profile_json: profile,
      });
    } catch (saveError) {
      setError(saveError);
    } finally {
      setSaving(false);
    }
  }

  const disabled = busy || saving;
  const submitLabel = creating
    ? saving
      ? "Creating vault…"
      : "Create Knowledge Vault"
    : saving
      ? "Saving vault…"
      : "Save vault";

  return (
    <form onSubmit={(event) => void handleSubmit(event)} className="space-y-6">
      {error !== null ? <ErrorBanner error={error} onDismiss={() => setError(null)} /> : null}

      <section className="space-y-4">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
          Identity & location
        </h3>
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          <Field label="Full name" htmlFor="vault-full-name">
            <input
              id="vault-full-name"
              className={inputClass}
              value={fullName}
              required={creating}
              onChange={(event) => setFullName(event.target.value)}
            />
          </Field>
          <Field label="Email" htmlFor="vault-email">
            <input
              id="vault-email"
              type="email"
              className={inputClass}
              value={email}
              required={creating}
              onChange={(event) => setEmail(event.target.value)}
            />
          </Field>
          <Field label="Phone" htmlFor="vault-phone">
            <input
              id="vault-phone"
              className={inputClass}
              value={phone}
              onChange={(event) => setPhone(event.target.value)}
            />
          </Field>
          <Field label="City" htmlFor="vault-city">
            <input
              id="vault-city"
              className={inputClass}
              value={city}
              onChange={(event) => setCity(event.target.value)}
            />
          </Field>
          <Field label="Country" htmlFor="vault-country">
            <input
              id="vault-country"
              className={inputClass}
              value={country}
              onChange={(event) => setCountry(event.target.value)}
            />
          </Field>
        </div>
      </section>

      <section className="space-y-4 border-t border-white/5 pt-5">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
          Academic facts
        </h3>
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          <Field label="Institution" htmlFor="vault-institution">
            <input
              id="vault-institution"
              className={inputClass}
              value={profile.institution}
              onChange={(event) => patchProfile({ institution: event.target.value })}
            />
          </Field>
          <Field
            label="Legal degree title"
            htmlFor="vault-degree-title"
            hint={
              creating
                ? "Enter the exact legal title; the resume compiler will print it verbatim."
                : "Immutable here: the resume compiler always prints this verbatim."
            }
          >
            <div className="relative">
              <input
                id="vault-degree-title"
                className={cn(
                  inputClass,
                  "text-cyan-100",
                  creating ? "" : "cursor-not-allowed pr-9",
                )}
                value={profile.degree_legal_title}
                readOnly={!creating}
                aria-readonly={!creating}
                required={creating}
                onChange={(event) =>
                  patchProfile({ degree_legal_title: event.target.value })
                }
              />
              {creating ? null : (
                <Lock
                  className="pointer-events-none absolute right-3 top-2.5 h-4 w-4 text-cyan-300/70"
                  aria-hidden="true"
                />
              )}
            </div>
          </Field>
          <Field label="Degree level" htmlFor="vault-degree-level">
            <input
              id="vault-degree-level"
              className={inputClass}
              value={profile.degree_level}
              onChange={(event) => patchProfile({ degree_level: event.target.value })}
            />
          </Field>
          <Field label="CGPA" htmlFor="vault-cgpa">
            <input
              id="vault-cgpa"
              type="number"
              step="0.01"
              className={inputClass}
              value={profile.cgpa}
              onChange={(event) => patchProfile({ cgpa: numeric(event.target.value, profile.cgpa) })}
            />
          </Field>
          <Field label="CGPA scale" htmlFor="vault-cgpa-scale">
            <input
              id="vault-cgpa-scale"
              type="number"
              step="0.01"
              className={inputClass}
              value={profile.cgpa_scale}
              onChange={(event) =>
                patchProfile({ cgpa_scale: numeric(event.target.value, profile.cgpa_scale) })
              }
            />
          </Field>
          <Field label="Expected graduation year" htmlFor="vault-graduation">
            <input
              id="vault-graduation"
              type="number"
              step="1"
              className={inputClass}
              value={profile.expected_graduation_year}
              onChange={(event) =>
                patchProfile({
                  expected_graduation_year: Math.trunc(
                    numeric(event.target.value, profile.expected_graduation_year),
                  ),
                })
              }
            />
          </Field>
          <Field label="Notice period (days)" htmlFor="vault-notice">
            <input
              id="vault-notice"
              type="number"
              step="1"
              className={inputClass}
              value={profile.notice_period_days}
              onChange={(event) =>
                patchProfile({
                  notice_period_days: Math.trunc(
                    numeric(event.target.value, profile.notice_period_days),
                  ),
                })
              }
            />
          </Field>
        </div>

        <div className="grid gap-3 sm:grid-cols-3">
          <label className="flex items-center gap-2 rounded-lg border border-white/10 bg-[#070d19] px-3 py-2 text-sm text-slate-300">
            <input
              type="checkbox"
              className="h-4 w-4 accent-cyan-400"
              checked={profile.is_current_student}
              onChange={(event) => patchProfile({ is_current_student: event.target.checked })}
            />
            Current student
          </label>
          <label className="flex items-center gap-2 rounded-lg border border-white/10 bg-[#070d19] px-3 py-2 text-sm text-slate-300">
            <input
              type="checkbox"
              className="h-4 w-4 accent-cyan-400"
              checked={profile.available_for_full_time_now}
              onChange={(event) =>
                patchProfile({ available_for_full_time_now: event.target.checked })
              }
            />
            Full-time available now
          </label>
          <label className="flex items-center gap-2 rounded-lg border border-white/10 bg-[#070d19] px-3 py-2 text-sm text-slate-300">
            <input
              type="checkbox"
              className="h-4 w-4 accent-cyan-400"
              checked={profile.requires_sponsorship}
              onChange={(event) => patchProfile({ requires_sponsorship: event.target.checked })}
            />
            Requires sponsorship
          </label>
        </div>
      </section>

      <section className="space-y-4 border-t border-white/5 pt-5">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
          Verified links
        </h3>
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="GitHub" htmlFor="vault-github">
            <input
              id="vault-github"
              className={inputClass}
              value={profile.links.github ?? ""}
              onChange={(event) => patchLinks({ github: event.target.value || null })}
            />
          </Field>
          <Field label="LinkedIn" htmlFor="vault-linkedin">
            <input
              id="vault-linkedin"
              className={inputClass}
              value={profile.links.linkedin ?? ""}
              onChange={(event) => patchLinks({ linkedin: event.target.value || null })}
            />
          </Field>
          <Field label="Portfolio" htmlFor="vault-portfolio">
            <input
              id="vault-portfolio"
              className={inputClass}
              value={profile.links.portfolio ?? ""}
              onChange={(event) => patchLinks({ portfolio: event.target.value || null })}
            />
          </Field>
        </div>
      </section>

      <section className="space-y-4 border-t border-white/5 pt-5">
        <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
          Major dropdown priority
        </h3>
        <MajorPriorityEditor
          value={profile.major_dropdown_priority}
          onChange={(next) => patchProfile({ major_dropdown_priority: next })}
          disabled={disabled}
        />
      </section>

      <div className="flex justify-end border-t border-white/5 pt-4">
        <button type="submit" className={primaryButtonClass} disabled={disabled}>
          <Save className="h-4 w-4" aria-hidden="true" />
          {submitLabel}
        </button>
      </div>
    </form>
  );
}

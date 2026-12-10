const HUMAN_LABELS: Record<string, string> = {
  swe_backend: "SWE Backend",
  fullstack: "Full-stack",
  ai_ml_agentic: "AI/ML & Agentic",
  data_engineering: "Data Engineering",
  swe_general: "SWE General",
  oa_received: "OA Received",
  dry_run_passed: "Dry Run Passed",
  needs_hitl: "Needs HITL",
  paused_quota: "Paused (quota)",
  needs_manual_finish: "Needs Manual Finish",
  rejected_filter: "Rejected (filter)",
  rejected_company: "Rejected (company)",
  CO_PILOT_SUBMIT_APPROVAL: "Co-pilot submit approval",
  CAPTCHA_HITL_REQUIRED: "CAPTCHA required",
  OTP_HITL_REQUIRED: "OTP required",
  MAJOR_DROPDOWN_HITL_REQUIRED: "Major dropdown required",
  LOW_CONFIDENCE_REVIEW: "Low-confidence review",
  QUOTA_EXHAUSTED_MANUAL_FINISH: "Quota exhausted",
  DRY_RUN: "Dry run",
  CO_PILOT: "Co-pilot",
  AUTO_SUBMIT: "Auto-submit",
  oracle_hcm: "Oracle HCM",
  successfactors: "SuccessFactors",
  smartrecruiters: "SmartRecruiters",
  icims: "iCIMS",
};

export function humanize(value: string): string {
  const label = HUMAN_LABELS[value];
  if (label !== undefined) {
    return label;
  }
  return value
    .split("_")
    .map((part) => (part.length === 0 ? part : part.charAt(0).toUpperCase() + part.slice(1)))
    .join(" ");
}

export function formatDateTime(value: string | null | undefined): string {
  if (value === null || value === undefined || value.length === 0) {
    return "—";
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }
  return new Intl.DateTimeFormat("en-IN", {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(parsed);
}

export function formatPercent(ratio: number, fractionDigits = 0): string {
  const percent = Number.isFinite(ratio) ? ratio * 100 : 0;
  return `${percent.toFixed(fractionDigits)}%`;
}

export function stageRate(part: number, whole: number): number {
  return whole <= 0 ? 0 : part / whole;
}

export function shortHash(hash: string | null | undefined): string {
  if (hash === null || hash === undefined || hash.length === 0) {
    return "—";
  }
  return hash.length > 16 ? `${hash.slice(0, 16)}…` : hash;
}

export function truncate(value: string, max = 72): string {
  return value.length > max ? `${value.slice(0, max - 1)}…` : value;
}

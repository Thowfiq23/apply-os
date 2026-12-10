import {
  ArrowRight,
  BarChart3,
  Briefcase,
  Database,
  Lock,
  Radio,
  ShieldCheck,
  Sparkles,
} from "lucide-react";
import Link from "next/link";
import type { LucideIcon } from "lucide-react";

const VIEWS: ReadonlyArray<{
  href: string;
  title: string;
  description: string;
  icon: LucideIcon;
  accent: string;
}> = [
  {
    href: "/jobs",
    title: "Applied Jobs CRM",
    description:
      "Filter the pipeline, star priority roles, open the audit drawer for tailored resumes and Q&A transcripts, and record outcomes.",
    icon: Briefcase,
    accent: "border-cyan-400/25 bg-cyan-400/[0.06] text-cyan-200",
  },
  {
    href: "/vault",
    title: "Knowledge Vault",
    description:
      "Maintain the single source of truth: legal degree title, ordered major fallbacks, verified chunks, Q&A memory, and four Typst previews.",
    icon: Database,
    accent: "border-violet-400/25 bg-violet-400/[0.06] text-violet-200",
  },
  {
    href: "/agent",
    title: "Live Agent Console",
    description:
      "Switch DRY_RUN / CO_PILOT / AUTO_SUBMIT, pause the scheduler, run discovery, watch typed SSE events, and resolve every HITL reason.",
    icon: Radio,
    accent: "border-fuchsia-400/25 bg-fuchsia-400/[0.06] text-fuchsia-200",
  },
  {
    href: "/analytics",
    title: "Track Conversion Funnel",
    description:
      "Measure applied → OA → interview → offer by resume track, domain, and ATS provider without inflating a single claim.",
    icon: BarChart3,
    accent: "border-emerald-400/25 bg-emerald-400/[0.06] text-emerald-200",
  },
];

const INVARIANTS: ReadonlyArray<{ title: string; detail: string; icon: LucideIcon }> = [
  {
    title: "Tier-0 before any LLM",
    detail:
      "Identity fields, constraints, OTP extraction, and pre-submit validation are deterministic local code.",
    icon: ShieldCheck,
  },
  {
    title: "Zero fabrication",
    detail:
      "Resumes and answers only cite verified vault facts. The legal degree title is always printed verbatim.",
    icon: Lock,
  },
  {
    title: "Zero paid APIs",
    detail:
      "Supabase Free, local fastembed, Groq / NVIDIA NIM / Gemini Flash / OpenRouter free tiers, Lightpanda and Patchright locally.",
    icon: Sparkles,
  },
];

export default function HomePage() {
  return (
    <div className="space-y-8">
      <section className="rounded-2xl border border-white/10 bg-white/[0.025] px-6 py-8 shadow-[0_18px_60px_rgba(0,0,0,0.25)]">
        <p className="text-[11px] font-semibold uppercase tracking-[0.28em] text-cyan-300">
          Operator surface
        </p>
        <h1 className="mt-2 max-w-3xl text-3xl font-semibold leading-tight text-slate-50">
          One local-first control plane for deterministic, auditable job applications.
        </h1>
        <p className="mt-3 max-w-3xl text-sm leading-relaxed text-slate-400">
          ApplyOS targets B.Tech AI &amp; Data Science students applying across SWE/backend,
          full-stack, AI/ML &amp; agentic systems, and data engineering tracks. Everything below is
          backed by one Supabase Free database, local embeddings and browsers, and free-tier LLM
          providers only.
        </p>
        <div className="mt-5 flex flex-wrap gap-2">
          <Link
            href="/agent"
            className="inline-flex items-center gap-2 rounded-lg border border-cyan-400/30 bg-cyan-400/15 px-4 py-2 text-sm font-medium text-cyan-100 transition hover:bg-cyan-400/25"
          >
            Open live console
            <ArrowRight className="h-4 w-4" aria-hidden="true" />
          </Link>
          <Link
            href="/vault"
            className="inline-flex items-center gap-2 rounded-lg border border-white/10 bg-white/5 px-4 py-2 text-sm font-medium text-slate-200 transition hover:bg-white/10"
          >
            Edit knowledge vault
          </Link>
        </div>
      </section>

      <section aria-label="Focused views" className="grid gap-4 md:grid-cols-2">
        {VIEWS.map((view) => {
          const Icon = view.icon;
          return (
            <Link
              key={view.href}
              href={view.href}
              className="group rounded-2xl border border-white/10 bg-white/[0.02] p-5 transition hover:border-cyan-400/30 hover:bg-white/[0.04]"
            >
              <span
                className={`inline-grid h-10 w-10 place-items-center rounded-xl border ${view.accent}`}
              >
                <Icon className="h-5 w-5" aria-hidden="true" />
              </span>
              <h2 className="mt-3 text-base font-semibold text-slate-100">{view.title}</h2>
              <p className="mt-1 text-xs leading-relaxed text-slate-400">{view.description}</p>
              <span className="mt-3 inline-flex items-center gap-1 text-[11px] font-medium text-cyan-300 group-hover:text-cyan-200">
                Open view
                <ArrowRight className="h-3 w-3" aria-hidden="true" />
              </span>
            </Link>
          );
        })}
      </section>

      <section
        aria-label="Engineering invariants"
        className="grid gap-4 rounded-2xl border border-white/10 bg-white/[0.02] p-5 md:grid-cols-3"
      >
        {INVARIANTS.map((item) => {
          const Icon = item.icon;
          return (
            <div key={item.title} className="rounded-xl border border-white/5 bg-[#050912] p-4">
              <span className="inline-flex items-center gap-2 text-xs font-semibold text-slate-200">
                <Icon className="h-4 w-4 text-cyan-300" aria-hidden="true" />
                {item.title}
              </span>
              <p className="mt-2 text-[11px] leading-relaxed text-slate-500">{item.detail}</p>
            </div>
          );
        })}
      </section>
    </div>
  );
}

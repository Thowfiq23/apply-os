"use client";

import {
  Activity,
  BarChart3,
  Briefcase,
  Database,
  Radio,
  ShieldCheck,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";

import { cn } from "@/lib/cn";

const NAV_ITEMS = [
  { href: "/jobs", label: "Applied Jobs", icon: Briefcase },
  { href: "/vault", label: "Knowledge Vault", icon: Database },
  { href: "/agent", label: "Live Agent", icon: Radio },
  { href: "/analytics", label: "Conversion", icon: BarChart3 },
] as const;

export function AppShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();

  return (
    <div className="mx-auto flex min-h-screen w-full max-w-[1500px] flex-col px-4 pb-10 sm:px-6 lg:px-8">
      <header className="sticky top-0 z-30 -mx-4 border-b border-white/10 bg-[#050912]/85 px-4 py-3 backdrop-blur sm:-mx-6 sm:px-6 lg:-mx-8 lg:px-8">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
          <div className="flex items-center justify-between gap-4">
            <Link href="/" className="group flex items-center gap-3">
              <span className="grid h-10 w-10 place-items-center rounded-xl border border-cyan-400/30 bg-cyan-400/10 text-cyan-300 shadow-[0_0_30px_rgba(34,211,238,0.18)]">
                <ShieldCheck className="h-5 w-5" aria-hidden="true" />
              </span>
              <span>
                <span className="block text-sm font-semibold tracking-[0.24em] text-cyan-300">
                  APPLYOS
                </span>
                <span className="block text-xs text-slate-400">
                  Local-first application operator
                </span>
              </span>
            </Link>
            <span className="hidden items-center gap-2 rounded-full border border-emerald-400/25 bg-emerald-400/10 px-3 py-1 text-[11px] font-medium text-emerald-300 sm:inline-flex">
              <Activity className="h-3.5 w-3.5" aria-hidden="true" />
              $0 runtime
            </span>
          </div>

          <nav aria-label="Primary" className="flex items-center gap-1 overflow-x-auto pb-1 lg:pb-0">
            {NAV_ITEMS.map((item) => {
              const active = pathname === item.href || pathname.startsWith(`${item.href}/`);
              const Icon = item.icon;
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "inline-flex shrink-0 items-center gap-2 rounded-lg px-3 py-2 text-sm font-medium transition",
                    active
                      ? "bg-cyan-400/15 text-cyan-200 shadow-[inset_0_0_0_1px_rgba(34,211,238,0.25)]"
                      : "text-slate-400 hover:bg-white/5 hover:text-slate-100",
                  )}
                >
                  <Icon className="h-4 w-4" aria-hidden="true" />
                  {item.label}
                </Link>
              );
            })}
          </nav>
        </div>
      </header>

      <main className="flex-1 pt-6">{children}</main>

      <footer className="mt-10 flex flex-wrap items-center justify-between gap-2 border-t border-white/5 pt-4 text-[11px] text-slate-500">
        <span>Typed control plane · deterministic Tier-0 first</span>
        <span>Supabase Free · local fastembed · local Lightpanda/Patchright · Typst</span>
      </footer>
    </div>
  );
}

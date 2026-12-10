"use client";

import { FileText, Loader2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { ErrorBanner, primaryButtonClass } from "@/components/ui";
import { cn } from "@/lib/cn";
import { humanize } from "@/lib/format";
import { resumeTrackSchema, type ResumeTrack } from "@/lib/schemas";

const TRACK_COPY: Record<ResumeTrack, string> = {
  swe_backend: "Typed APIs, distributed services, SQL, and systems fundamentals.",
  fullstack: "React/Next.js delivery paired with FastAPI and Postgres.",
  ai_ml_agentic: "LangGraph agents, RAG, local embeddings, and evaluation.",
  data_engineering: "Pipelines, warehouse modelling, analytics, and data quality.",
};

export function ResumePreviewPanel({
  onPreview,
}: {
  onPreview: (track: ResumeTrack) => Promise<Blob>;
}) {
  const [previews, setPreviews] = useState<Partial<Record<ResumeTrack, string>>>({});
  const [loadingTrack, setLoadingTrack] = useState<ResumeTrack | null>(null);
  const [error, setError] = useState<unknown>(null);
  const previewsRef = useRef<Partial<Record<ResumeTrack, string>>>({});

  useEffect(() => {
    previewsRef.current = previews;
  }, [previews]);

  useEffect(() => {
    return () => {
      for (const url of Object.values(previewsRef.current)) {
        if (url !== undefined) {
          URL.revokeObjectURL(url);
        }
      }
    };
  }, []);

  async function compile(track: ResumeTrack): Promise<void> {
    setLoadingTrack(track);
    setError(null);
    try {
      const blob = await onPreview(track);
      if (typeof URL.createObjectURL !== "function") {
        throw new Error("PDF preview is unavailable in this browser.");
      }
      const url = URL.createObjectURL(blob);
      setPreviews((current) => {
        const previous = current[track];
        if (previous !== undefined) {
          URL.revokeObjectURL(previous);
        }
        return { ...current, [track]: url };
      });
    } catch (previewError) {
      setError(previewError);
    } finally {
      setLoadingTrack(null);
    }
  }

  return (
    <div className="space-y-4">
      {error !== null ? <ErrorBanner error={error} onDismiss={() => setError(null)} /> : null}

      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
        {resumeTrackSchema.options.map((track) => {
          const previewUrl = previews[track];
          return (
            <div
              key={track}
              className={cn(
                "flex flex-col rounded-xl border bg-[#050912] p-4",
                previewUrl !== undefined
                  ? "border-cyan-400/30"
                  : "border-white/10",
              )}
            >
              <p className="text-sm font-semibold text-slate-100">{humanize(track)}</p>
              <p className="mt-1 flex-1 text-[11px] leading-relaxed text-slate-500">
                {TRACK_COPY[track]}
              </p>
              <div className="mt-3 flex flex-col gap-2">
                <button
                  type="button"
                  className={primaryButtonClass}
                  onClick={() => void compile(track)}
                  disabled={loadingTrack !== null}
                >
                  {loadingTrack === track ? (
                    <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                  ) : (
                    <FileText className="h-4 w-4" aria-hidden="true" />
                  )}
                  {previewUrl === undefined ? "Compile preview" : "Recompile"}
                </button>
                {previewUrl !== undefined ? (
                  <a
                    href={previewUrl}
                    download={`applyos_${track}.pdf`}
                    className="text-center text-[11px] text-cyan-300 hover:text-cyan-200"
                  >
                    Download PDF
                  </a>
                ) : null}
              </div>
            </div>
          );
        })}
      </div>

      <div className="grid gap-3 md:grid-cols-2">
        {resumeTrackSchema.options.map((track) => {
          const previewUrl = previews[track];
          if (previewUrl === undefined) {
            return null;
          }
          return (
            <div key={track} className="rounded-xl border border-white/10 bg-white p-1">
              <div className="flex items-center justify-between px-2 py-1.5">
                <span className="text-[10px] font-semibold uppercase tracking-wider text-slate-600">
                  {humanize(track)} preview
                </span>
              </div>
              <iframe
                title={`${humanize(track)} Typst PDF preview`}
                src={previewUrl}
                className="h-[420px] w-full rounded-lg border-0"
              />
            </div>
          );
        })}
      </div>
    </div>
  );
}

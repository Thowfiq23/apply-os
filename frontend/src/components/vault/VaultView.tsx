"use client";

import { Loader2, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import {
  EmptyState,
  ErrorBanner,
  Notice,
  Panel,
  secondaryButtonClass,
} from "@/components/ui";
import { ChunksPanel, type ChunkFilters } from "@/components/vault/ChunksPanel";
import { ProfileEditor } from "@/components/vault/ProfileEditor";
import { QaMemoryPanel } from "@/components/vault/QaMemoryPanel";
import { ResumePreviewPanel } from "@/components/vault/ResumePreviewPanel";
import { api, isApiClientError } from "@/lib/api";
import { EMPTY_VAULT } from "@/lib/vaultDefaults";
import type {
  ChunkCreateRequest,
  ChunkUpdateRequest,
  ExperienceChunk,
  QaMemory,
  QaMemoryUpdateRequest,
  ResumeTrack,
  VaultResponse,
  VaultUpdateRequest,
} from "@/lib/schemas";

const INITIAL_CHUNK_FILTERS: ChunkFilters = { category: "", track: "" };

export function VaultView() {
  const [vault, setVault] = useState<VaultResponse | null>(null);
  const [vaultMissing, setVaultMissing] = useState(false);
  const [chunks, setChunks] = useState<ExperienceChunk[]>([]);
  const [memories, setMemories] = useState<QaMemory[]>([]);
  const [chunkFilters, setChunkFilters] = useState<ChunkFilters>(INITIAL_CHUNK_FILTERS);
  const [loading, setLoading] = useState(true);
  const [chunksLoading, setChunksLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [chunkError, setChunkError] = useState<unknown>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadVault = useCallback(async () => {
    try {
      const result = await api.getVault();
      setVault(result);
      setVaultMissing(false);
      setError(null);
    } catch (loadError) {
      if (isApiClientError(loadError) && loadError.status === 404) {
        setVault(null);
        setVaultMissing(true);
        setError(null);
      } else {
        setError(loadError);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  const loadMemories = useCallback(async () => {
    try {
      const result = await api.listQaMemory();
      setMemories(result);
    } catch (loadError) {
      setError(loadError);
    }
  }, []);

  const loadChunks = useCallback(async () => {
    setChunksLoading(true);
    setChunkError(null);
    try {
      const result = await api.listChunks({
        category: chunkFilters.category === "" ? undefined : chunkFilters.category,
        track_tag: chunkFilters.track === "" ? undefined : chunkFilters.track,
      });
      setChunks(result);
    } catch (loadError) {
      setChunkError(loadError);
    } finally {
      setChunksLoading(false);
    }
  }, [chunkFilters]);

  useEffect(() => {
    void loadVault();
    void loadMemories();
  }, [loadVault, loadMemories]);

  useEffect(() => {
    void loadChunks();
  }, [loadChunks]);

  async function handleSaveVault(payload: VaultUpdateRequest): Promise<void> {
    const updated = await api.updateVault(payload);
    setVault(updated);
    setVaultMissing(false);
    setNotice("Knowledge vault saved.");
  }

  async function handleCreateVault(payload: VaultUpdateRequest): Promise<void> {
    const created = await api.updateVault(payload);
    setVault(created);
    setVaultMissing(false);
    setError(null);
    setNotice("Knowledge vault created.");
    await Promise.all([loadChunks(), loadMemories()]);
  }

  async function handleCreateChunk(payload: ChunkCreateRequest): Promise<void> {
    await api.createChunk(payload);
    await Promise.all([loadChunks(), loadVault()]);
    setNotice("Experience chunk created and embedded.");
  }

  async function handleUpdateChunk(id: string, payload: ChunkUpdateRequest): Promise<void> {
    await api.updateChunk(id, payload);
    await Promise.all([loadChunks(), loadVault()]);
    setNotice("Experience chunk updated and re-embedded.");
  }

  async function handleDeleteChunk(id: string): Promise<void> {
    await api.deleteChunk(id);
    await Promise.all([loadChunks(), loadVault()]);
    setNotice("Experience chunk soft-deleted.");
  }

  async function handleUpdateMemory(
    id: string,
    payload: QaMemoryUpdateRequest,
  ): Promise<void> {
    const updated = await api.updateQaMemory(id, payload);
    setMemories((current) => current.map((memory) => (memory.id === id ? updated : memory)));
    setNotice("Q&A memory updated.");
  }

  async function handleDeleteMemory(id: string): Promise<void> {
    await api.deleteQaMemory(id);
    setMemories((current) => current.filter((memory) => memory.id !== id));
    setNotice("Q&A memory deleted.");
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-[11px] font-semibold uppercase tracking-[0.24em] text-cyan-300">
            Knowledge Vault
          </p>
          <h1 className="mt-1 text-2xl font-semibold text-slate-50">
            Verified facts, four resume tracks
          </h1>
          <p className="mt-1 max-w-2xl text-sm text-slate-400">
            Only stored facts can reach a resume or answer. The legal degree title stays verbatim;
            track presets reorder verified material without inventing anything.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <a href="#profile" className={secondaryButtonClass}>
            Profile
          </a>
          <a href="#chunks" className={secondaryButtonClass}>
            Chunks
          </a>
          <a href="#qa-memory" className={secondaryButtonClass}>
            Q&amp;A memory
          </a>
          <a href="#resume-preview" className={secondaryButtonClass}>
            PDF previews
          </a>
          <button
            type="button"
            className={secondaryButtonClass}
            onClick={() => {
              void loadVault();
              void loadChunks();
              void loadMemories();
            }}
            aria-label="Refresh vault"
          >
            <RefreshCw className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
      </div>

      {error !== null ? <ErrorBanner error={error} onDismiss={() => setError(null)} /> : null}
      {notice !== null ? (
        <Notice tone="success">
          <div className="flex items-center justify-between gap-3">
            <span>{notice}</span>
            <button
              type="button"
              className="text-xs text-emerald-200/80 hover:text-emerald-100"
              onClick={() => setNotice(null)}
            >
              Dismiss
            </button>
          </div>
        </Notice>
      ) : null}

      {loading && vault === null ? (
        <div className="flex items-center justify-center gap-2 rounded-2xl border border-white/10 bg-white/[0.02] px-6 py-20 text-sm text-slate-400">
          <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
          Loading vault…
        </div>
      ) : vault === null && vaultMissing ? (
        <Panel
          title="Create your Knowledge Vault"
          description="No vault exists yet. Enter your verified facts once; every resume and answer is built only from this record."
        >
          <ProfileEditor vault={EMPTY_VAULT} onSave={handleCreateVault} creating />
        </Panel>
      ) : vault === null ? (
        <Panel title="Vault not configured">
          <EmptyState
            title="Vault unavailable"
            description="The vault could not be loaded. Check the backend connection and refresh this page."
          />
        </Panel>
      ) : (
        <>
          <section id="profile" className="scroll-mt-24">
            <Panel
              title="Profile & degree integrity"
              description="Identity, academic facts, verified links, and the ordered ATS major fallbacks."
            >
              <ProfileEditor vault={vault} onSave={handleSaveVault} />
            </Panel>
          </section>

          <section id="chunks" className="scroll-mt-24">
            <Panel
              title="Experience chunks"
              description={`${vault.active_chunk_count} active chunk${
                vault.active_chunk_count === 1 ? "" : "s"
              }. Editing recomputes the local 384-dim embedding.`}
            >
              {chunkError !== null ? (
                <div className="mb-4">
                  <ErrorBanner error={chunkError} onDismiss={() => setChunkError(null)} />
                </div>
              ) : null}
              {chunksLoading ? (
                <div className="flex items-center justify-center gap-2 py-10 text-sm text-slate-400">
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                  Loading chunks…
                </div>
              ) : (
                <ChunksPanel
                  chunks={chunks}
                  filters={chunkFilters}
                  busy={false}
                  onFilterChange={setChunkFilters}
                  onCreate={handleCreateChunk}
                  onUpdate={handleUpdateChunk}
                  onDelete={handleDeleteChunk}
                />
              )}
            </Panel>
          </section>

          <section id="qa-memory" className="scroll-mt-24">
            <Panel
              title="Q&A memory"
              description="Approved answers are cached verbatim and reused for similar ATS questions."
            >
              <QaMemoryPanel
                memories={memories}
                busy={false}
                onUpdate={handleUpdateMemory}
                onDelete={handleDeleteMemory}
              />
            </Panel>
          </section>

          <section id="resume-preview" className="scroll-mt-24">
            <Panel
              title="4-track Typst PDF preview"
              description="Compile any preset locally before launching a run. The legal degree title is always printed verbatim."
            >
              <ResumePreviewPanel
                onPreview={(track: ResumeTrack) => api.previewResume({ resume_track: track })}
              />
            </Panel>
          </section>
        </>
      )}
    </div>
  );
}

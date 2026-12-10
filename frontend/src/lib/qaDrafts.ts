import { z } from "zod";

import { trackScopeSchema, type TrackScope } from "./schemas";

const STORAGE_KEY = "applyos.qa-memory-drafts";

const qaMemoryDraftSchema = z
  .object({
    question: z.string().min(1),
    answer: z.string().min(1),
    track_scope: trackScopeSchema.nullable(),
    saved_at: z.string(),
  })
  .strict();

const qaMemoryDraftListSchema = z.array(qaMemoryDraftSchema);

export type QaMemoryDraft = z.infer<typeof qaMemoryDraftSchema>;

export interface NewQaMemoryDraft {
  question: string;
  answer: string;
  track_scope: TrackScope | null;
}

function storage(): Storage | null {
  if (typeof window === "undefined") {
    return null;
  }
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

export function readQaMemoryDrafts(): QaMemoryDraft[] {
  const store = storage();
  if (store === null) {
    return [];
  }
  const raw = store.getItem(STORAGE_KEY);
  if (raw === null) {
    return [];
  }
  try {
    const parsed = qaMemoryDraftListSchema.safeParse(JSON.parse(raw));
    return parsed.success ? parsed.data : [];
  } catch {
    return [];
  }
}

export function queueQaMemoryDraft(draft: NewQaMemoryDraft): QaMemoryDraft[] {
  const nextDraft: QaMemoryDraft = {
    question: draft.question,
    answer: draft.answer,
    track_scope: draft.track_scope,
    saved_at: new Date().toISOString(),
  };
  const drafts = [...readQaMemoryDrafts(), nextDraft];
  const store = storage();
  if (store !== null) {
    try {
      store.setItem(STORAGE_KEY, JSON.stringify(drafts));
    } catch {
      // Storage can be unavailable (private mode/quota); the draft still returns.
    }
  }
  return drafts;
}

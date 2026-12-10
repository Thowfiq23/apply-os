---
name: nextjs-dashboard-frontend
description: Next.js 15 App Router, React 19, Tailwind v4, strict TypeScript API client, and real-time SSE CRM dashboard.
---

# Next.js Dashboard Frontend

Use this skill for the ApplyOS CRM and control-plane UI.

## TypeScript Strictness

- `frontend/tsconfig.json` must enable:

```json
{
  "compilerOptions": {
    "strict": true,
    "noUncheckedIndexedAccess": true,
    "exactOptionalPropertyTypes": true
  }
}
```

- Validate every API response with `zod` schemas matching `docs/API_CONTRACTS.md`.
- Never use `any`; use discriminated unions for SSE events and job states.

## Module Boundaries

- Keep `frontend/src/lib/api.ts` (typed REST client) and `frontend/src/lib/useAgentStream.ts` (SSE hook) separate from UI components.
- Components consume hooks and typed data only; no raw `fetch` calls inside components.

## Required Views

1. **Applied Jobs CRM** — multi-filter table plus Audit Drawer with Q&A transcript, PDF link, WebP screenshot, and "Save to Q&A Memory" action.
2. **Knowledge Vault** — profile editor, experience chunks, major dropdown priority ordering, and 4-track Typst PDF preview.
3. **Live Agent Console** — `DRY_RUN` / `CO_PILOT` / `AUTO_SUBMIT` switch, quota bars, and HITL resolution modal.
4. **Track Conversion Funnel** — applications, OAs, interviews, offers, and rejections by resume track.

## Styling

- Use Tailwind v4 utilities and a consistent design system.
- Keep the UI usable on a laptop viewport; prioritize tables, status chips, and clear action buttons.
- Reflect real-time SSE updates without full-page reloads.

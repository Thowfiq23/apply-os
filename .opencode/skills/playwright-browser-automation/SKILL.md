---
name: playwright-browser-automation
description: Lightpanda CDP, Patchright stealth automation, AXTree pruning, React combobox handling, and offline ATS replay testing.
---

# Playwright & Browser Automation

Use this skill for the 3-tier execution ladder, ATS adapters, DOM pruning, and replay testing.

## Tier Routing

- Route `workday`, `icims`, `successfactors`, `smartrecruiters`, `oracle_hcm`, and `linkedin` directly to Tier-2 (`PatchrightClient`).
- Attempt Tier-1 (`LightpandaClient` via `chromium.connect_over_cdp`) on standard portals.
- Auto-escalate Tier 1 -> Tier 2 on:
  - `IframeBlocked`
  - `ShadowDomUnsupported`
  - `AntiBotChallenge`

## AXTree Pruning

- Prune to the AXTree plus visible interactive controls: `input`, `textarea`, `select`, `[role="combobox"]`, `[role="radio"]`, `[role="checkbox"]`, `input[type="file"]`.
- Keep the pruned payload under 4 KB.
- For dropdowns with more than 50 options, fuzzy pre-filter locally before calling the Tier-1 LLM.

## React Combobox Handling

- Use the deterministic sequence:

```text
click -> type -> wait for [role="option"] -> click -> verify value
```

- After selection, wait 400 ms and re-hash the DOM to detect conditional fields.

## Safety

- Never click a final submit button without `DeterministicSafetyCritic.validate()` passing and the `run_mode` check succeeding.
- Detect CAPTCHA and OTP challenges and raise the corresponding HITL interrupt.
- Use human-like pacing with per-ATS randomized cooldown jitter.

## Offline Verification

- Verify every ATS interaction against local HTML fixtures in `backend/tests/fixtures/ats/` before any live run.
- Replay tests must not open network connections or use real credentials.
